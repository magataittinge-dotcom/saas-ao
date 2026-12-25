"""Étape 3, banc d'essai — le lanceur (`scripts/banc_lancer.py`) : rejouer un dossier de référence, sans aucun appel
réel (faux client du SDK). Prouvé : mêmes appels que l'analyse (consignes, en-tête de lot, rôles), confirmation
avant tout appel payant, plafond dur, refus d'un modèle sans tarif et d'une sortie dans le dépôt, reprise de la
passe 1, fichiers écrits et verdict du comparateur."""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from services.ai import modeles

_DOSSIER_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _charger(nom):
    spec = importlib.util.spec_from_file_location(nom, _DOSSIER_SCRIPTS / f"{nom}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[nom] = module
    spec.loader.exec_module(module)
    return module


bl = _charger("banc_lancer")

CCAP = ("Article 4. Le titulaire fournit l'attestation d'assurance décennale en cours de validité. "
        "Article 9. La pénalité de retard est fixée à 300 € HT par jour calendaire.")
CCTP = "Article 2.1. Les travaux d'étanchéité respectent le DTU 43.1 pour les toitures-terrasses."
ASSURANCE = {"exigence": "Fournir l'attestation d'assurance décennale en cours de validité", "category": "candidature",
             "priority": "obligatoire", "source_document": "CCAP", "source_page": 1,
             "source_excerpt": "fournit l'attestation d'assurance décennale en cours de validité"}
PENALITE = {"exigence": "Respecter la pénalité de retard de 300 € HT par jour calendaire", "category": "planning",
            "priority": "obligatoire", "source_document": "CCAP", "source_page": 2,
            "source_excerpt": "La pénalité de retard est fixée à 300 € HT par jour calendaire"}
DTU = {"exigence": "Réaliser l'étanchéité des toitures-terrasses selon le DTU 43.1", "category": "technique",
       "priority": "obligatoire", "source_document": "CCTP", "source_page": 1,
       "source_excerpt": "Les travaux d'étanchéité respectent le DTU 43.1 pour les toitures-terrasses"}
CRITERES = [{"nom": "Prix", "poids": 40, "sous_criteres": []}, {"nom": "Valeur technique", "poids": 60}]
FAITS = {"objet": "Restructuration de l'école", "retenue_garantie_pct": 5}
LOT = "Lot 02 - Étanchéité - Couverture"


@pytest.fixture(autouse=True)
def _roles_propres(monkeypatch):
    for role in (bl.ROLE_PASSE_1, bl.ROLE_PASSE_2):
        # main() pose ces variables dans le processus : setenv (et non delenv, qui ne note pas une variable absente)
        # les fait remettre en état à la fin du test. Vide = le défaut du rôle.
        monkeypatch.setenv(role, "")
    monkeypatch.setenv("COUT_USD_EUR", "1")


@pytest.fixture
def dossier(tmp_path):
    d = tmp_path / "dossier"
    d.mkdir()
    (d / "ccap.txt").write_text(CCAP, encoding="utf-8")
    (d / "cctp.txt").write_text(CCTP, encoding="utf-8")
    (d / "reference.json").write_text(json.dumps({
        "requirements": [ASSURANCE, PENALITE, DTU], "criteres_jugement": CRITERES, "infos_marche": FAITS,
        "_meta": {"model": "reference"}}), encoding="utf-8")
    (d / "dossier.json").write_text(json.dumps({
        "nom": "Dossier inventé", "lot": LOT, "passe1": [{"type": "CCAP", "fichier": "ccap.txt"}],
        "passe2": [{"type": "CCTP", "fichier": "cctp.txt"}], "reference": "reference.json"}), encoding="utf-8")
    return d


class FauxClient:
    """Rend l'analyse attendue selon la consigne (passe 1 ou 2) ; `sortie` règle l'usage facturé de chaque appel."""

    def __init__(self, sortie=100, passe2=None):
        self.appels: list[dict] = []
        self._sortie = sortie
        self._passe2 = passe2 if passe2 is not None else [DTU]
        self.messages = SimpleNamespace(stream=self._stream)

    def _stream(self, **params):
        from services.ai.prompts import DCE_PASS1_SYSTEM
        self.appels.append(params)
        passe1 = params["system"][0]["text"] == DCE_PASS1_SYSTEM
        corps = ({"requirements": [ASSURANCE, PENALITE], "criteres_jugement": CRITERES, "infos_marche": FAITS}
                 if passe1 else {"requirements": self._passe2, "criteres_jugement": [], "infos_marche": {}})
        sortie = self._sortie

        class _Flux:
            text_stream = iter([json.dumps(corps, ensure_ascii=False)])

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def get_final_message(self):
                return SimpleNamespace(stop_reason="end_turn", usage=SimpleNamespace(
                    input_tokens=100, output_tokens=sortie, cache_read_input_tokens=0,
                    cache_creation_input_tokens=0))
        return _Flux()


def _jetons_pour(euros: float) -> int:
    """Les jetons de sortie qui coûtent `euros` au modèle de la passe 1, quel que soit son tarif (COUT_USD_EUR=1)."""
    return round(euros * 1_000_000 / modeles.tarif(modeles.modele_pour(bl.ROLE_PASSE_1)).sortie)


def _main(dossier, sortie, *args, client=None, reponse="OUI"):
    client = client or FauxClient()
    demandes = []

    def demander(question):
        demandes.append(question)
        return reponse
    code = bl.main([str(dossier), "--sortie", str(sortie), *args], demander=demander, fabrique_client=lambda: client)
    return code, client, demandes


# ── Mêmes appels que l'analyse ──────────────────────────────────────────────────────────────────────────────────

def test_entete_de_lot_identique_a_celui_de_l_analyse():
    from routers import analysis
    spec = analysis._build_lot_spec([], "02", {"02": LOT})
    assert bl.entete_lot(LOT) == spec["lot_header"]
    assert bl.entete_lot(None) == ""


def test_essai_complet_memes_consignes_roles_et_fichiers(dossier, tmp_path, monkeypatch):
    from services.ai.prompts import DCE_PASS1_SYSTEM, DCE_PASS2_SYSTEM
    code, client, demandes = _main(dossier, tmp_path / "essais", "--nom", "e1",
                                   "--modele-passe2", "claude-haiku-5-5")
    assert code == 0 and len(demandes) == 1                       # confirmé, puis accepté par le comparateur
    assert [a["system"][0]["text"] for a in client.appels] == [DCE_PASS1_SYSTEM, DCE_PASS2_SYSTEM]
    assert [a["model"] for a in client.appels] == [modeles.modele_pour(bl.ROLE_PASSE_1), "claude-haiku-5-5"]
    texte_p1 = json.dumps(client.appels[0]["messages"], ensure_ascii=False)
    texte_p2 = json.dumps(client.appels[1]["messages"], ensure_ascii=False)
    assert "=== CCAP — ccap.txt ===" in texte_p1 and "IMPORTANT : Cette analyse concerne spécifiquement" not in texte_p1
    assert "=== CCTP — cctp.txt ===" in texte_p2 and f"spécifiquement le {LOT}" in texte_p2
    sortie = tmp_path / "essais" / "e1"
    assert {p.name for p in sortie.iterdir()} == {"passe1.json", "passe2.json", "analyse.json", "jetons.log",
                                                  "resume.json", "comparaison.json"}
    resume = json.loads((sortie / "resume.json").read_text(encoding="utf-8"))
    assert resume["issue"] == "termine" and resume["appels"] == 2 and resume["exigences"] == 3
    assert len((sortie / "jetons.log").read_text(encoding="utf-8").splitlines()) == 2
    assert json.loads((sortie / "comparaison.json").read_text(encoding="utf-8"))["accepte"] is True


def test_essai_refuse_quand_une_exigence_manque(dossier, tmp_path):
    code, _, _ = _main(dossier, tmp_path / "essais", "--nom", "e1", client=FauxClient(passe2=[]))
    assert code == 1


# ── Confirmation, plafond, refus ────────────────────────────────────────────────────────────────────────────────

def test_sans_confirmation_aucun_appel(dossier, tmp_path):
    code, client, demandes = _main(dossier, tmp_path / "essais", "--nom", "e1", reponse="non")
    assert code == 2 and client.appels == [] and len(demandes) == 1
    assert not (tmp_path / "essais" / "e1").exists()


def test_oui_ne_demande_rien(dossier, tmp_path):
    code, client, demandes = _main(dossier, tmp_path / "essais", "--nom", "e1", "--oui")
    assert code == 0 and demandes == [] and len(client.appels) == 2


def test_plafond_dur_arrete_avant_l_appel_suivant(dossier, tmp_path):
    """15 € > plafond 6 € dès le 1er appel."""
    code, client, _ = _main(dossier, tmp_path / "essais", "--nom", "e1", client=FauxClient(sortie=_jetons_pour(15)))
    assert code == 2 and len(client.appels) == 1
    resume = json.loads((tmp_path / "essais" / "e1" / "resume.json").read_text(encoding="utf-8"))
    assert resume["issue"] == "arret_plafond" and resume["cout_eur"] == pytest.approx(15.0, abs=0.01)


def test_le_plafond_vaut_pour_toutes_les_repetitions(dossier, tmp_path):
    """3 € par appel, 2 appels par essai, plafond 7 € : le 1er essai coûte 6 €, le 2e s'arrête au 2e appel."""
    code, client, _ = _main(dossier, tmp_path / "essais", "--nom", "e1", "--repetitions", "2",
                            "--modele-passe2", modeles.modele_pour(bl.ROLE_PASSE_1),            # un seul tarif
                            "--plafond-eur", "7", client=FauxClient(sortie=_jetons_pour(3)))
    assert code == 2 and len(client.appels) == 3
    assert json.loads((tmp_path / "essais/e1/repetition-2/resume.json").read_text())["issue"] == "arret_plafond"


def test_modele_sans_tarif_refuse_avant_tout_appel(dossier, tmp_path):
    code, client, demandes = _main(dossier, tmp_path / "essais", "--nom", "e1", "--modele-passe2", "claude-inconnu-9")
    assert code == 2 and client.appels == [] and demandes == []


def test_sortie_dans_le_depot_refusee(dossier, tmp_path):
    code, client, _ = _main(dossier, bl.DEPOT / "essais-banc", "--nom", "e1")
    assert code == 2 and client.appels == [] and not (bl.DEPOT / "essais-banc").exists()


def test_sortie_deja_remplie_refusee(dossier, tmp_path):
    (tmp_path / "essais" / "e1").mkdir(parents=True)
    (tmp_path / "essais" / "e1" / "x").write_text("x")
    assert _main(dossier, tmp_path / "essais", "--nom", "e1")[0] == 2


def test_dossier_invalide(tmp_path):
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "dossier.json").write_text(json.dumps({"passe1": [{"type": "CCAP", "fichier": "absent.txt"}]}))
    assert _main(tmp_path / "d", tmp_path / "essais", "--nom", "e1")[0] == 2


# ── Passe 2 seule, en reprenant la passe 1 d'un essai précédent ────────────────────────────────────────────────

def test_passe2_seule_reprend_la_passe1(dossier, tmp_path):
    assert _main(dossier, tmp_path / "essais", "--nom", "ref", "--oui")[0] == 0
    code, client, _ = _main(dossier, tmp_path / "essais", "--nom", "p2", "--oui", "--etape", "passe2",
                            "--passe1-de", str(tmp_path / "essais" / "ref"), "--modele-passe2", "claude-haiku-5-5")
    assert code == 0 and [a["model"] for a in client.appels] == ["claude-haiku-5-5"]
    analyse = json.loads((tmp_path / "essais" / "p2" / "analyse.json").read_text(encoding="utf-8"))
    assert len(analyse["requirements"]) == 3 and analyse["infos_marche"] == FAITS


def test_estimation_sans_appel(dossier):
    d = bl.lire_dossier(dossier)
    e = bl.estimer(d, "tout")
    assert e["appels"] == 2 and e["eur"] > 0
    assert set(e["par_role"]) == {bl.ROLE_PASSE_1, bl.ROLE_PASSE_2}
    assert bl.estimer(d, "passe2")["appels"] == 1


def test_simulation_sans_aucun_client_reel(dossier, tmp_path, capsys):
    code = bl.main([str(dossier), "--sortie", str(tmp_path / "essais"), "--nom", "sim", "--simuler"],
                   demander=lambda q: pytest.fail("aucune question en simulation"))
    assert code == 1                                   # analyse vide : refusée par le comparateur, sans dépense
    assert "Simulation : aucun appel au modèle." in capsys.readouterr().out
