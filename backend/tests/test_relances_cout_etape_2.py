"""Étape 2 — une tentative coupée en plein flux est payée : ses jetons sont relevés, inscrits et vus par la garde 1c.

Un flux qui a commencé (le message a démarré : jetons d'entrée et de cache déjà facturés) puis se coupe (réseau,
délai, surcharge en cours de flux) avant la fin laisse aujourd'hui sa dépense hors de la collecte : la tentative
suivante repart, et `couts_ia` comme la garde de coût ne voient que la tentative réussie.

Prouvé ici, sans aucun appel réel (faux flux du SDK) :
1. `jetons.usage_flux_interrompu` : entrée et cache du message démarré ; sortie = le plus grand entre le compte du SDK
   et une estimation prudente du texte reçu (3 caractères par jeton) ; rien quand le flux n'a pas démarré.
2. Analyse (`dce_analyzer._sync_call`) : la tentative coupée laisse une ligne « <étape>_interrompu » dans la collecte,
   puis la tentative réussie la sienne ; une erreur rendue AVANT le démarrage (429 à l'ouverture) ne laisse rien.
3. La garde de coût 1c voit la tentative coupée : plafond dépassé par elle seule, la tentative suivante ne part pas.
4. Mémoire (`memoire_generator._sync_call_segment`) : même relevé sur une partie coupée puis réussie.
5. Import d'un ancien mémoire : flux coupé, `importer.usage` porte la dépense (la route l'inscrit dans `couts_ia`).
"""
import json
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from services import garde_cout, jetons
from services.ai import dce_analyzer, memoire_generator, memoire_importer, modeles

_REQUETE = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
REPONSE_ANALYSE = json.dumps({"requirements": [], "criteres_jugement": [], "infos_marche": {}})
USAGE_DEMARRE = {"input_tokens": 1_000, "output_tokens": 1, "cache_read_input_tokens": 20_000,
                 "cache_creation_input_tokens": 3_000}
USAGE_FINAL = {"input_tokens": 1_000, "output_tokens": 500, "cache_read_input_tokens": 20_000,
               "cache_creation_input_tokens": 0}


def _coupure():
    return anthropic.APIConnectionError(message="Connexion coupée (test).", request=_REQUETE)


def _surcharge_a_l_ouverture():
    reponse = httpx.Response(429, request=_REQUETE)
    return anthropic.RateLimitError("Trop de requêtes (test).", response=reponse, body=None)


class _FluxCoupe:
    """Un flux démarré (instantané du message disponible) qui rend `morceaux` puis se coupe."""

    def __init__(self, morceaux, usage=USAGE_DEMARRE):
        self._morceaux = list(morceaux)
        self._usage = usage

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @property
    def text_stream(self):
        def _gen():
            yield from self._morceaux
            raise _coupure()
        return _gen()

    @property
    def current_message_snapshot(self):
        return SimpleNamespace(usage=SimpleNamespace(**self._usage))

    def get_final_message(self):  # jamais atteint : le flux se coupe avant
        raise AssertionError("flux coupé")


class _FluxNonDemarre:
    """Comme le SDK avant `message_start` : l'instantané n'existe pas encore (assertion du SDK)."""

    @property
    def current_message_snapshot(self):
        raise AssertionError


class _FluxComplet:
    def __init__(self, texte, usage=USAGE_FINAL):
        self.text_stream = iter([texte])
        self._usage = usage

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return SimpleNamespace(stop_reason="end_turn", usage=SimpleNamespace(**self._usage))


class _Ouverture429:
    """Le gestionnaire de flux du SDK lève l'erreur de statut dès l'ouverture (`__enter__`)."""

    def __enter__(self):
        raise _surcharge_a_l_ouverture()

    def __exit__(self, *exc):
        return False


class _ClientScenarise:
    def __init__(self, flux):
        self._flux = list(flux)
        self.appels = 0
        self.messages = SimpleNamespace(stream=self._stream)

    def _stream(self, **params):
        self.appels += 1
        return self._flux.pop(0)


@pytest.fixture(autouse=True)
def _sans_attente(monkeypatch):
    monkeypatch.setattr(dce_analyzer.time, "sleep", lambda s: None)
    monkeypatch.setattr(memoire_generator.time, "sleep", lambda s: None)
    monkeypatch.setenv("COUT_USD_EUR", "1")


def _analyseur(monkeypatch, flux):
    client = _ClientScenarise(flux)
    monkeypatch.setattr(dce_analyzer.anthropic, "Anthropic", lambda **kw: client)
    monkeypatch.setattr(dce_analyzer.settings, "SYNORIX_ANALYSE_DEMO", False, raising=False)
    return dce_analyzer.DCEAnalyzer(), client


# ── 1. Le relevé d'un flux coupé ───────────────────────────────────────────────────────────────────────────────

def test_usage_flux_interrompu_entree_cache_et_sortie_estimee():
    flux = _FluxCoupe([])
    usage = jetons.usage_flux_interrompu(flux, "x" * 3_001)      # 3 001 caractères reçus : 1 001 jetons au moins
    assert usage == {"input_tokens": 1_000, "cache_read_input_tokens": 20_000, "cache_creation_input_tokens": 3_000,
                     "output_tokens": 1_001}


def test_usage_flux_interrompu_garde_le_compte_du_sdk_s_il_est_plus_grand():
    flux = _FluxCoupe([], usage={**USAGE_DEMARRE, "output_tokens": 5_000})
    assert jetons.usage_flux_interrompu(flux, "court")["output_tokens"] == 5_000


@pytest.mark.parametrize("flux", [None, _FluxNonDemarre(), SimpleNamespace()])
def test_usage_flux_interrompu_rien_quand_le_flux_n_a_pas_demarre(flux):
    assert jetons.usage_flux_interrompu(flux, "") is None
    assert jetons.ligne_jetons_interrompu("passe", "m", flux, "") is None


def test_ligne_jetons_interrompu_journal_et_collecte():
    with jetons.collecter() as collecte:
        ligne = jetons.ligne_jetons_interrompu("passe 2 [lot 05]", "modele-x", _FluxCoupe([]), "abc")
    assert ligne == ("jetons etape=passe_2_lot_05_interrompu modele=modele-x entree=1000 cache_lecture=20000 "
                     "cache_ecriture=3000 sortie=1")
    assert collecte == [("modele-x", {"input_tokens": 1_000, "output_tokens": 1, "cache_read_input_tokens": 20_000,
                                      "cache_creation_input_tokens": 3_000})]


# ── 2. Analyse : la tentative coupée est relevée, une erreur à l'ouverture ne l'est pas ───────────────────────

def test_analyse_tentative_coupee_puis_reussie_deux_lignes(monkeypatch):
    analyseur, client = _analyseur(monkeypatch, [_FluxCoupe(['{"requirements": [', "x" * 2_999]),
                                                 _FluxComplet(REPONSE_ANALYSE)])
    with jetons.collecter() as collecte:
        analyseur._sync_call("Texte inventé.", "Système inventé.", "essai")
    assert client.appels == 2
    modele = modeles.modele_pour("MODELE_ANALYSE_FIN")
    assert [m for m, _ in collecte] == [modele, modele]
    coupee, reussie = (u for _, u in collecte)
    assert coupee["input_tokens"] == 1_000 and coupee["cache_creation_input_tokens"] == 3_000
    assert coupee["output_tokens"] == 1_006                       # (16 + 2 999) caractères / 3, arrondi au-dessus
    assert reussie == USAGE_FINAL


def test_analyse_erreur_a_l_ouverture_ne_laisse_aucune_ligne(monkeypatch):
    analyseur, client = _analyseur(monkeypatch, [_Ouverture429(), _FluxComplet(REPONSE_ANALYSE)])
    with jetons.collecter() as collecte:
        analyseur._sync_call("Texte inventé.", "Système inventé.", "essai")
    assert client.appels == 2
    assert [u for _, u in collecte] == [USAGE_FINAL]


def test_analyse_trois_coupures_trois_lignes_puis_echec(monkeypatch):
    analyseur, client = _analyseur(monkeypatch, [_FluxCoupe(["a"]), _FluxCoupe(["b"]), _FluxCoupe(["c"])])
    with jetons.collecter() as collecte:
        with pytest.raises(Exception, match="Échec après 3 tentatives"):
            analyseur._sync_call("Texte inventé.", "Système inventé.", "essai")
    assert client.appels == 3 and len(collecte) == 3


# ── 3. La garde de coût voit la tentative coupée ───────────────────────────────────────────────────────────────

def test_garde_arrete_avant_la_tentative_suivante(monkeypatch):
    """Sonnet 4.6 à 3 $ le million en entrée, COUT_USD_EUR=1 : 3 millions de jetons d'entrée = 9 € > plafond 8 €."""
    monkeypatch.setenv("MODELE_ANALYSE_FIN", "claude-sonnet-4-6")
    cher = {**USAGE_DEMARRE, "input_tokens": 3_000_000, "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0}
    analyseur, client = _analyseur(monkeypatch, [_FluxCoupe(["a"], usage=cher), _FluxComplet(REPONSE_ANALYSE)])
    with jetons.collecter() as collecte, garde_cout.plafonner(8.0):
        with pytest.raises(garde_cout.CoutMaxDepasse) as exc:
            analyseur._sync_call("Texte inventé.", "Système inventé.", "essai")
    assert client.appels == 1 and len(collecte) == 1
    assert exc.value.cout_eur == pytest.approx(9.0, abs=1e-3)


# ── 4. Mémoire ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_memoire_partie_coupee_puis_reussie(monkeypatch):
    client = _ClientScenarise([_FluxCoupe(["x" * 300]), _FluxComplet('{"preambule": "Texte."}')])
    monkeypatch.setattr(memoire_generator.anthropic, "Anthropic", lambda **kw: client)
    generateur = memoire_generator.MemoireGenerator()
    with jetons.collecter() as collecte:
        generateur._sync_call_segment("Compétences.", "Entreprise.", "DCE.", "preambule", None)
    assert client.appels == 2
    modele = modeles.modele_pour("MODELE_REDACTION")
    assert [m for m, _ in collecte] == [modele, modele]
    assert collecte[0][1]["output_tokens"] == 100 and collecte[0][1]["cache_creation_input_tokens"] == 3_000
    assert collecte[1][1] == USAGE_FINAL


# ── 5. Import d'un ancien mémoire ──────────────────────────────────────────────────────────────────────────────

def test_import_flux_coupe_porte_sa_depense(monkeypatch):
    client = _ClientScenarise([_FluxCoupe(["x" * 30])])
    monkeypatch.setattr(memoire_importer.anthropic, "Anthropic", lambda **kw: client)
    importeur = memoire_importer.MemoireImporter()
    with jetons.collecter() as collecte:
        with pytest.raises(anthropic.APIConnectionError):
            importeur._sync_call("Ancien mémoire inventé.")
    assert importeur.usage == {"input_tokens": 1_000, "output_tokens": 10, "cache_read_input_tokens": 20_000,
                               "cache_creation_input_tokens": 3_000}
    assert len(collecte) == 1


def test_l_etiquette_longue_garde_son_suffixe():
    ligne = jetons.ligne_jetons_interrompu("passe 2 " + "très long nom de lot " * 10, "m", _FluxCoupe([]), "")
    assert ligne.split()[1].endswith("_interrompu")
