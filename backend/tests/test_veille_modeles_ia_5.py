"""Étape 5 du plan coûts IA — veille des modèles : ce que l'API propose de plus récent que les modèles configurés.

Ici, le constat : sans appel payant (`GET /v1/models` et `GET /v1/models/{id}` : aucun jeton), et sans changer aucun modèle, ni
variable, ni fichier, ni base. Le passage du lundi écrit à l'exploitant seulement s'il y a du nouveau, et retient ce qu'il a
déjà signalé. L'adoption d'une version (éteinte ici, conftest.py) : test_adoption_modeles.py.

Les réponses de l'API sont inventées ici, à la forme de la référence officielle lue le 20/12/2026
(https://platform.claude.com/docs/en/api/models/list) : `id`, `display_name`, `created_at`, `line`, `lifecycle`,
`retires_at`, pagination par `after_id` / `has_more`. Aucun appel réel.
"""
import importlib.util
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import anthropic
import httpx
import pytest

from celery.schedules import crontab

from config import get_settings, modeles_ia
from services import alertes_exploitant, notifications
from services.ai import veille_modeles

_DOSSIER_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
MAINTENANT = datetime(2026, 11, 20, 9, 0)


def _m(ident, nom, sorti, famille, etat="active", retrait=None):
    return {"type": "model", "id": ident, "display_name": nom, "created_at": sorti, "line": famille,
            "lifecycle": etat, "retires_at": retrait, "deprecated_at": None, "capabilities": None,
            "max_input_tokens": 1_000_000, "max_tokens": 128_000}


def _catalogue():
    """Du plus récent au plus ancien, comme l'API (« More recently released models are listed first »)."""
    return [
        _m("claude-fable-5-2", "Claude Fable 5.2", "2026-11-10T00:00:00Z", "fable"),
        _m("claude-haiku-5-5", "Claude Haiku 5.5", "2026-10-20T00:00:00Z", "haiku"),
        _m("claude-sonnet-5-5", "Claude Sonnet 5.5", "2026-10-05T00:00:00Z", "sonnet"),
        _m("claude-opus-5-5", "Claude Opus 5.5", "2026-09-21T00:00:00Z", "opus"),
        _m("claude-sonnet-5", "Claude Sonnet 5", "2026-06-01T00:00:00Z", "sonnet"),
        _m("claude-sonnet-4-6", "Claude Sonnet 4.6", "2026-02-17T00:00:00Z", "sonnet"),
        _m("claude-opus-4-5-20251101", "Claude Opus 4.5", "2025-11-01T00:00:00Z", "opus", "deprecated",
           "2027-01-22T00:00:00Z"),
        _m("claude-haiku-4-5-20251001", "Claude Haiku 4.5", "2025-10-01T00:00:00Z", "haiku"),
    ]


class FauxClient:
    """La seule méthode que la veille a le droit d'appeler : `get`. Tout autre appel lèverait AttributeError."""

    def __init__(self, liste, hors_liste=(), par_page=1000):
        self.liste = list(liste)
        self.hors_liste = {m["id"]: m for m in hors_liste}      # retirés, alias : connus par /v1/models/{id} seulement
        self.par_page = par_page
        self.appels = []

    def get(self, path, *, cast_to, options=None):
        params = dict((options or {}).get("params") or {})
        self.appels.append((path, params))
        if path == "/v1/models":
            debut = 0
            if params.get("after_id"):
                debut = [m["id"] for m in self.liste].index(params["after_id"]) + 1
            taille = min(int(params.get("limit", 20)), self.par_page)
            page = self.liste[debut:debut + taille]
            return {"data": page, "has_more": debut + taille < len(self.liste),
                    "first_id": page[0]["id"] if page else None, "last_id": page[-1]["id"] if page else None}
        ident = path.rsplit("/", 1)[1]
        for m in self.liste:
            if m["id"] == ident:
                return m
        if ident in self.hors_liste:
            return self.hors_liste[ident]
        requete = httpx.Request("GET", f"https://api.anthropic.com{path}")
        raise anthropic.NotFoundError("introuvable", response=httpx.Response(404, request=requete), body=None)


CONFIGURES = {"MODELE_ANALYSE_FIN": "claude-sonnet-4-6", "MODELE_ANALYSE_RAPIDE": "claude-sonnet-4-6",
              "MODELE_LECTURE_COURTE": "claude-sonnet-4-6", "MODELE_REDACTION": "claude-sonnet-5-5",
              "MODELE_PETIT": "claude-haiku-4-5-20251001"}


@pytest.fixture(autouse=True)
def _roles_configures(monkeypatch):
    """Des versions fixées ici, pas celles qui servent aujourd'hui : le catalogue inventé date de novembre."""
    for role, modele in CONFIGURES.items():
        monkeypatch.setenv(role, modele)


def _constat(client=None, **kw):
    return veille_modeles.constater(client or FauxClient(_catalogue()), maintenant=MAINTENANT, **kw)


# ── Lecture de l'API ──────────────────────────────────────────────────────────────────────────────────────────────

def test_la_liste_est_lue_page_par_page_et_chaque_champ_est_tolerant():
    liste = _catalogue() + [
        {"type": "model", "id": "claude-sans-date", "display_name": "Sans date", "created_at": "1970-01-01T00:00:00Z"},
        {"type": "model", "id": "claude-minimal", "champ_inconnu_demain": {"x": 1}},
    ]
    client = FauxClient(liste, par_page=3)
    lus = veille_modeles.lister_modeles(client)
    assert [m.id for m in lus] == [m["id"] for m in liste]
    assert [p for p, _ in client.appels] == ["/v1/models"] * 4                    # 10 modèles, 3 par page
    assert [params.get("after_id") for _, params in client.appels] == [None, "claude-sonnet-5-5", "claude-sonnet-4-6",
                                                                       "claude-sans-date"]
    par_id = {m.id: m for m in lus}
    fable = par_id["claude-fable-5-2"]
    assert (fable.nom, fable.famille, fable.etat, fable.sorti_le) == ("Claude Fable 5.2", "fable", "active",
                                                                      datetime(2026, 11, 10))
    opus = par_id["claude-opus-4-5-20251101"]
    assert (opus.etat, opus.retrait_le) == ("deprecated", datetime(2027, 1, 22))
    # Date « époque » = date de sortie inconnue (référence de l'API) ; champs absents : valeurs neutres.
    assert par_id["claude-sans-date"].sorti_le is None
    minimal = par_id["claude-minimal"]
    assert (minimal.nom, minimal.famille, minimal.etat, minimal.sorti_le, minimal.retrait_le) == (
        "claude-minimal", None, "active", None, None)


def test_une_liste_sans_fin_s_arrete():
    class Boucle(FauxClient):
        def get(self, path, *, cast_to, options=None):
            self.appels.append((path, {}))
            return {"data": [_m("claude-x", "X", "2026-01-01T00:00:00Z", None)], "has_more": True, "last_id": "claude-x"}
    client = Boucle([])
    with pytest.raises(veille_modeles.VeilleErreur):
        veille_modeles.lister_modeles(client)
    assert len(client.appels) <= 50


# ── Le constat ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_constat_avec_les_modeles_configures():
    constat = _constat()
    assert {r.role: r.modele for r in constat.roles} == CONFIGURES                # les rôles Voyage ne sont pas surveillés
    assert constat.alertes == []
    # Plus récents qu'au moins un modèle configuré, actifs, non configurés ; du plus récent au plus ancien. Pas Sonnet 5 : un
    # Sonnet plus récent sert déjà.
    assert [c.modele.id for c in constat.candidats] == ["claude-fable-5-2", "claude-haiku-5-5", "claude-opus-5-5"]
    par_id = {c.modele.id: c for c in constat.candidats}
    # Opus 4.5 est plus récent que Haiku 4.5 mais déprécié : jamais proposé.
    assert "claude-opus-4-5-20251101" not in par_id
    # Même famille : seulement les rôles dont le modèle, de la même famille, est plus ancien.
    assert par_id["claude-haiku-5-5"].roles_meme_famille == ("MODELE_PETIT",)
    assert par_id["claude-fable-5-2"].roles_meme_famille == ()
    assert set(par_id["claude-opus-5-5"].roles_plus_anciens) == {"MODELE_ANALYSE_FIN", "MODELE_ANALYSE_RAPIDE",
                                                                 "MODELE_LECTURE_COURTE", "MODELE_PETIT"}
    # Tarif : seulement si Synorix a sa fiche.
    assert par_id["claude-haiku-5-5"].tarif.entree == 0.10 and par_id["claude-haiku-5-5"].tarif.sortie == 0.50
    assert par_id["claude-opus-5-5"].tarif is None and par_id["claude-fable-5-2"].tarif is None


def test_une_version_plus_recente_que_toutes_celles_de_sa_famille_est_proposee_a_chacun_de_ses_roles():
    liste = [_m("claude-sonnet-6", "Claude Sonnet 6", "2026-11-15T00:00:00Z", "sonnet")] + _catalogue()
    candidat = _constat(FauxClient(liste)).candidats[0]
    assert candidat.modele.id == "claude-sonnet-6"
    assert candidat.roles_meme_famille == ("MODELE_ANALYSE_FIN", "MODELE_ANALYSE_RAPIDE", "MODELE_LECTURE_COURTE", "MODELE_REDACTION")


def test_une_variable_de_role_est_prise_en_compte(monkeypatch):
    monkeypatch.setenv("MODELE_ANALYSE_RAPIDE", "claude-haiku-5-5")
    constat = _constat()
    assert {r.role: r.modele for r in constat.roles}["MODELE_ANALYSE_RAPIDE"] == "claude-haiku-5-5"
    assert "claude-haiku-5-5" not in [c.modele.id for c in constat.candidats]     # configuré : plus un candidat


def test_un_modele_configure_deprecie_est_signale_avec_sa_date_de_retrait():
    liste = _catalogue()
    liste[-1] = _m("claude-haiku-4-5-20251001", "Claude Haiku 4.5", "2025-10-01T00:00:00Z", "haiku", "deprecated",
                   "2027-03-01T00:00:00Z")
    constat = _constat(FauxClient(liste))
    assert len(constat.alertes) == 1
    alerte = constat.alertes[0]
    assert "MODELE_PETIT" in alerte.texte and "claude-haiku-4-5-20251001" in alerte.texte
    assert "01/03/2027" in alerte.texte and "dans 100 jours" in alerte.texte
    assert alerte.urgente is False                                               # retrait à plus de 30 jours
    assert alerte.cle == "MODELE_PETIT|claude-haiku-4-5-20251001|deprecie|2027-03-01"
    # À moins de 30 jours du retrait, le même point devient urgent, sous la même clé.
    proche = veille_modeles.constater(FauxClient(liste), maintenant=datetime(2027, 2, 10, 9, 0)).alertes[0]
    assert proche.urgente is True and proche.cle == alerte.cle and "dans 18 jours" in proche.texte
    # Déprécié sans date annoncée : signalé, pas urgent ; la clé change le jour où la date est connue.
    liste[-1] = _m("claude-haiku-4-5-20251001", "Claude Haiku 4.5", "2025-10-01T00:00:00Z", "haiku", "deprecated")
    sans_date = _constat(FauxClient(liste)).alertes[0]
    assert sans_date.urgente is False and sans_date.cle != alerte.cle and "non annoncée" in sans_date.texte


def test_un_modele_configure_retire_ou_inconnu_est_signale():
    liste = [m for m in _catalogue() if m["id"] != "claude-haiku-4-5-20251001"]
    retire = _m("claude-haiku-4-5-20251001", "Claude Haiku 4.5", "2025-10-01T00:00:00Z", "haiku", "retired",
                "2027-03-01T00:00:00Z")
    client = FauxClient(liste, hors_liste=[retire])
    constat = _constat(client)
    assert ("/v1/models/claude-haiku-4-5-20251001", {}) in client.appels          # absent de la liste : lu à l'unité
    assert len(constat.alertes) == 1 and constat.alertes[0].urgente
    assert "retiré" in constat.alertes[0].texte and "MODELE_PETIT" in constat.alertes[0].texte
    # Inconnu de l'API (404) : retiré du catalogue ou mal nommé.
    constat = _constat(FauxClient(liste))
    assert len(constat.alertes) == 1 and "inconnu de l'API" in constat.alertes[0].texte and constat.alertes[0].urgente
    assert {r.role: r.fiche for r in constat.roles}["MODELE_PETIT"] is None
    # Les autres rôles restent comparés : la veille ne s'arrête pas sur un modèle perdu.
    assert "claude-fable-5-2" in [c.modele.id for c in constat.candidats]


def test_un_alias_est_resolu_par_l_api(monkeypatch):
    """Une variable peut désigner un alias (`claude-haiku-4-5`) : l'API le résout (« Model identifier or alias »)."""
    monkeypatch.setitem(modeles_ia.MODELES, "claude-haiku-4-5", dict(modeles_ia.MODELES["claude-haiku-4-5-20251001"]))
    monkeypatch.setenv("MODELE_PETIT", "claude-haiku-4-5")

    class AvecAlias(FauxClient):
        def get(self, path, *, cast_to, options=None):
            if path == "/v1/models/claude-haiku-4-5":
                self.appels.append((path, {}))
                return self.liste[-1]                                             # la fiche de l'identifiant daté
            return super().get(path, cast_to=cast_to, options=options)
    constat = _constat(AvecAlias(_catalogue()))
    assert constat.alertes == []
    role = {r.role: r for r in constat.roles}["MODELE_PETIT"]
    assert role.modele == "claude-haiku-4-5" and role.fiche.id == "claude-haiku-4-5-20251001"
    assert "claude-haiku-4-5-20251001" not in [c.modele.id for c in constat.candidats]


def test_un_role_sans_tarif_est_signale_sans_arreter_la_veille(monkeypatch):
    monkeypatch.setenv("MODELE_ANALYSE_FIN", "claude-opus-5-5")                   # connu de l'API, absent de la table
    constat = _constat()
    assert {r.role: r.modele for r in constat.roles}["MODELE_ANALYSE_FIN"] == "claude-opus-5-5"
    assert any("MODELE_ANALYSE_FIN" in a.texte and "tarif" in a.texte and a.urgente for a in constat.alertes)
    assert "claude-opus-5-5" not in [c.modele.id for c in constat.candidats]


def test_un_modele_sans_date_de_sortie_n_est_jamais_dit_plus_recent():
    liste = _catalogue() + [_m("claude-mystere", "Mystère", "1970-01-01T00:00:00Z", "sonnet")]
    constat = _constat(FauxClient(liste))
    assert "claude-mystere" not in [c.modele.id for c in constat.candidats]
    assert [m.id for m in constat.sans_date] == ["claude-mystere"]


# ── Le texte rendu ────────────────────────────────────────────────────────────────────────────────────────────────

def test_le_texte_dit_tout_et_rien_de_plus():
    liste = _catalogue()
    liste[-1] = _m("claude-haiku-4-5-20251001", "Claude Haiku 4.5", "2025-10-01T00:00:00Z", "haiku", "deprecated",
                   "2027-03-01T00:00:00Z")
    texte = veille_modeles.en_texte(_constat(FauxClient(liste)))
    assert "20/11/2026" in texte
    assert "MODELE_PETIT : claude-haiku-4-5-20251001" in texte and "01/03/2027" in texte
    # Un candidat avec tarif : prix d'entrée et de sortie, palier de longueur, et le prix du rôle de la même famille.
    ligne_haiku = next(l for l in texte.splitlines() if l.startswith("- claude-haiku-5-5"))
    assert "0,10 $" in ligne_haiku and "0,50 $" in ligne_haiku and "100 000" in ligne_haiku
    assert "MODELE_PETIT" in ligne_haiku and "1,00 $" in ligne_haiku and "5,00 $" in ligne_haiku
    # Un candidat sans tarif : dit clairement, avec la page officielle.
    ligne_fable = next(l for l in texte.splitlines() if l.startswith("- claude-fable-5-2"))
    assert "tarif à lire sur la page officielle" in ligne_fable
    assert "https://platform.claude.com/docs/en/about-claude/pricing" in texte
    assert "Examiner, adopter ou écarter une version : docs/changer-de-modele.md." in texte
    assert "- MODELE_REDACTION : claude-sonnet-5-5 (Claude Sonnet 5.5, sorti le 05/10/2026), actif ; épinglé par MODELE_REDACTION, il ne " \
           "suivra pas une nouvelle version" in texte.splitlines()
    assert "!" not in texte


def test_le_texte_sans_rien_a_signaler():
    liste = [m for m in _catalogue() if m["id"] in ("claude-sonnet-5-5", "claude-sonnet-4-6",
                                                    "claude-haiku-4-5-20251001")]
    texte = veille_modeles.en_texte(_constat(FauxClient(liste)))
    assert "Aucun modèle plus récent" in texte and "À traiter" not in texte


# ── Aucun appel payant, rien de changé ────────────────────────────────────────────────────────────────────────────

def test_avec_le_vrai_sdk_seules_des_lectures_de_la_liste_des_modeles_partent(monkeypatch):
    """Le SDK épinglé (0.31) n'a pas `client.models` : la veille passe par `client.get`, qui porte la clé, la version
    d'API, les relances et le délai du SDK. Preuve sur un transport simulé : que des GET sur /v1/models."""
    vus = []
    liste = [m for m in _catalogue() if m["id"] != "claude-haiku-4-5-20251001"]

    def transport(request: httpx.Request) -> httpx.Response:
        vus.append((request.method, request.url.path, dict(request.url.params), request.headers.get("x-api-key")))
        if request.url.path == "/v1/models":
            apres = request.url.params.get("after_id")
            debut = [m["id"] for m in liste].index(apres) + 1 if apres else 0
            page = liste[debut:debut + 4]
            return httpx.Response(200, json={"data": page, "has_more": debut + 4 < len(liste),
                                             "first_id": page[0]["id"], "last_id": page[-1]["id"]})
        return httpx.Response(404, json={"type": "error", "error": {"type": "not_found_error", "message": "x"}})
    client = anthropic.Anthropic(api_key="cle-de-test", max_retries=0,
                                 http_client=httpx.Client(transport=httpx.MockTransport(transport)))
    env_avant = dict(os.environ)
    constat = veille_modeles.constater(client, MAINTENANT, veille_modeles.lister_modeles(client, taille_page=4))
    assert dict(os.environ) == env_avant
    assert {methode for methode, *_ in vus} == {"GET"}
    assert {chemin for _, chemin, *_ in vus} == {"/v1/models", "/v1/models/claude-haiku-4-5-20251001"}
    assert all(cle == "cle-de-test" for *_, cle in vus)
    assert [params.get("limit") for _, chemin, params, _ in vus if chemin == "/v1/models"] == ["4", "4"]
    assert any("inconnu de l'API" in a.texte for a in constat.alertes)           # le 404 du SDK est compris
    assert "claude-fable-5-2" in [c.modele.id for c in constat.candidats]


def test_une_panne_de_l_api_devient_une_erreur_lisible_sans_la_cle():
    def transport(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"type": "error", "error": {"type": "authentication_error",
                                                                    "message": "invalid x-api-key"}})
    client = anthropic.Anthropic(api_key="sk-ant-secret-de-test", max_retries=0,
                                 http_client=httpx.Client(transport=httpx.MockTransport(transport)))
    with pytest.raises(veille_modeles.VeilleErreur) as e:
        veille_modeles.constater(client, maintenant=MAINTENANT)
    assert "sk-ant-secret-de-test" not in str(e.value) and "401" in str(e.value)


def test_sans_cle_la_veille_refuse_avant_tout_appel(monkeypatch):
    monkeypatch.setattr(get_settings(), "ANTHROPIC_API_KEY", "", raising=False)
    with pytest.raises(veille_modeles.VeilleErreur) as e:
        veille_modeles.constater(maintenant=MAINTENANT)
    assert "ANTHROPIC_API_KEY" in str(e.value)


# ── La commande manuelle ──────────────────────────────────────────────────────────────────────────────────────────

def _script():
    spec = importlib.util.spec_from_file_location("veille_modeles_ia_script", _DOSSIER_SCRIPTS / "veille_modeles_ia.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_la_commande_affiche_le_constat(monkeypatch, capsys):
    script = _script()
    constat = _constat()
    monkeypatch.setattr(veille_modeles, "constater", lambda *a, **k: constat)
    assert script.main([]) == 0
    sortie = capsys.readouterr().out
    assert "claude-fable-5-2" in sortie and "Cette commande n'a rien changé." in sortie


def test_la_commande_rend_1_quand_un_modele_configure_est_a_traiter(monkeypatch, capsys):
    script = _script()
    constat = _constat(FauxClient([m for m in _catalogue() if m["id"] != "claude-haiku-4-5-20251001"]))
    monkeypatch.setattr(veille_modeles, "constater", lambda *a, **k: constat)
    assert script.main([]) == 1
    assert "À traiter" in capsys.readouterr().out


def test_la_commande_rend_2_sur_une_panne_sans_trace_ni_cle(monkeypatch, capsys):
    script = _script()

    def panne(*a, **k):
        raise veille_modeles.VeilleErreur("L'API a répondu 401.")
    monkeypatch.setattr(veille_modeles, "constater", panne)
    assert script.main([]) == 2
    sorties = capsys.readouterr()
    assert "L'API a répondu 401." in sorties.err and "Traceback" not in sorties.err + sorties.out


# ── Le passage hebdomadaire : un e-mail seulement s'il y a du nouveau ─────────────────────────────────────────────

class FausseMemoire:
    """Les deux seules opérations de la veille sur Redis : lire et compléter un ensemble."""

    def __init__(self):
        self.cles = set()

    def smembers(self, nom):
        assert nom == veille_modeles.CLE_MEMOIRE
        return set(self.cles)

    def sadd(self, nom, *valeurs):
        assert nom == veille_modeles.CLE_MEMOIRE and valeurs
        self.cles.update(valeurs)
        return len(valeurs)


@pytest.fixture
def boite(monkeypatch):
    """SMTP et adresse de l'exploitant configurés ; les e-mails sont retenus ici au lieu de partir."""
    recus = []
    reglages = get_settings()
    monkeypatch.setattr(reglages, "SMTP_HOST", "smtp.exemple.test", raising=False)
    monkeypatch.setattr(reglages, "SMTP_FROM", "synorix@exemple.test", raising=False)
    monkeypatch.setattr(reglages, "ALERTES_EMAIL", "exploitant@exemple.test", raising=False)
    monkeypatch.setattr(notifications, "_send_email", lambda to, sujet, corps: recus.append((to, sujet, corps)))
    return recus


def _passage(liste=None, memoire=None, maintenant=MAINTENANT):
    return veille_modeles.passage_hebdomadaire(FauxClient(liste if liste is not None else _catalogue()),
                                               maintenant=maintenant, memoire=memoire)


def test_premier_passage_tout_est_dit_une_fois_puis_plus_rien(boite):
    memoire = FausseMemoire()
    bilan = _passage(memoire=memoire)
    assert bilan == {"decisions": [], "en_attente": [], "candidats": 3, "nouveaux": ["claude-fable-5-2", "claude-haiku-5-5",
                                                                                     "claude-opus-5-5"], "a_traiter": [], "email": True}
    (destinataires, sujet, corps), = boite
    assert destinataires == ["exploitant@exemple.test"]
    assert sujet == "Synorix, modèles d'IA : 3 nouveaux modèles"
    assert corps.startswith("Jamais signalés jusqu'ici : claude-fable-5-2, claude-haiku-5-5, claude-opus-5-5.\n")
    assert "Modèles configurés" in corps and "!" not in sujet + corps
    assert memoire.cles == {"claude-fable-5-2", "claude-haiku-5-5", "claude-opus-5-5"}
    # La semaine suivante, même catalogue : aucun e-mail.
    bilan = _passage(memoire=memoire, maintenant=datetime(2026, 11, 27, 9, 0))
    assert bilan["email"] is False and bilan["nouveaux"] == [] and bilan["candidats"] == 3 and len(boite) == 1


def test_un_modele_jamais_signale_declenche_un_e_mail_qui_le_nomme(boite):
    memoire = FausseMemoire()
    _passage(memoire=memoire)
    # Sorti il y a longtemps selon l'API mais jamais vu ici (ouverture tardive à ce compte) : signalé quand même.
    liste = [_m("claude-sonnet-6", "Claude Sonnet 6", "2026-11-25T00:00:00Z", "sonnet"),
             _m("claude-tardif", "Tardif", "2026-03-01T00:00:00Z", "opus")] + _catalogue()
    bilan = _passage(liste, memoire, datetime(2026, 11, 27, 9, 0))
    assert bilan["nouveaux"] == ["claude-sonnet-6", "claude-tardif"] and bilan["email"] is True
    _, sujet, corps = boite[-1]
    assert sujet == "Synorix, modèles d'IA : 2 nouveaux modèles"
    assert corps.startswith("Jamais signalés jusqu'ici : claude-sonnet-6, claude-tardif.")
    assert "claude-haiku-5-5" in corps                                           # le constat complet suit toujours
    assert _passage(liste, memoire, datetime(2026, 12, 4, 9, 0))["email"] is False and len(boite) == 2


def test_un_modele_sans_date_de_sortie_est_signale_une_fois(boite):
    memoire = FausseMemoire()
    _passage(memoire=memoire)
    liste = _catalogue() + [_m("claude-mystere", "Mystère", "1970-01-01T00:00:00Z", "sonnet")]
    assert _passage(liste, memoire)["nouveaux"] == ["claude-mystere"]
    assert "à regarder à la main : claude-mystere" in boite[-1][2]
    assert _passage(liste, memoire)["email"] is False


def _haiku_configure(etat, retrait=None):
    liste = _catalogue()
    liste[-1] = _m("claude-haiku-4-5-20251001", "Claude Haiku 4.5", "2025-10-01T00:00:00Z", "haiku", etat, retrait)
    return liste


def test_un_modele_configure_deprecie_est_dit_une_fois_puis_chaque_semaine_a_30_jours_du_retrait(boite):
    memoire = FausseMemoire()
    _passage(memoire=memoire)
    liste = _haiku_configure("deprecated", "2027-03-01T00:00:00Z")
    bilan = _passage(liste, memoire, datetime(2026, 11, 27, 9, 0))
    assert bilan["email"] is True and bilan["nouveaux"] == [] and len(bilan["a_traiter"]) == 1
    _, sujet, corps = boite[-1]
    assert sujet == "Synorix, modèles d'IA : 1 point à traiter"
    assert "À traiter" in corps and "MODELE_PETIT" in corps and "01/03/2027" in corps
    assert not corps.startswith("Jamais signalés")
    # Loin du retrait : pas de rappel hebdomadaire, mais le point reste dans le bilan et au journal.
    bilan = _passage(liste, memoire, datetime(2026, 12, 4, 9, 0))
    assert bilan["email"] is False and len(bilan["a_traiter"]) == 1 and len(boite) == 2
    # La date de retrait change : redit une fois.
    avance = _haiku_configure("deprecated", "2027-02-15T00:00:00Z")
    assert _passage(avance, memoire, datetime(2026, 12, 11, 9, 0))["email"] is True
    assert _passage(avance, memoire, datetime(2026, 12, 18, 9, 0))["email"] is False
    # À moins de 30 jours : chaque semaine, jusqu'à la bascule.
    assert _passage(avance, memoire, datetime(2027, 1, 25, 9, 0))["email"] is True
    assert _passage(avance, memoire, datetime(2027, 2, 1, 9, 0))["email"] is True
    assert len(boite) == 5


def test_un_modele_configure_retire_ou_inconnu_est_redit_chaque_semaine(boite):
    memoire = FausseMemoire()
    sans_haiku = [m for m in _catalogue() if m["id"] != "claude-haiku-4-5-20251001"]
    for semaine in (20, 27):
        bilan = _passage(sans_haiku, memoire, datetime(2026, 11, semaine, 9, 0))
        assert bilan["email"] is True and "inconnu de l'API" in bilan["a_traiter"][0]
    assert boite[-1][1] == "Synorix, modèles d'IA : 1 point à traiter"
    assert boite[0][1] == "Synorix, modèles d'IA : 3 nouveaux modèles, 1 point à traiter"


@pytest.mark.parametrize("reglage", ["ALERTES_EMAIL", "SMTP_HOST"])
def test_sans_adresse_ou_sans_smtp_rien_ne_part_et_rien_n_est_retenu(boite, monkeypatch, caplog, reglage):
    memoire = FausseMemoire()
    monkeypatch.setattr(get_settings(), reglage, "", raising=False)
    with caplog.at_level(logging.WARNING, logger="services.ai.veille_modeles"):
        bilan = _passage(memoire=memoire)
    assert bilan["email"] is False and len(bilan["nouveaux"]) == 3 and boite == [] and memoire.cles == set()
    assert "e-mail non parti" in caplog.text and "ALERTES_EMAIL" in caplog.text
    # Le jour où l'e-mail est configuré, le premier message dit tout.
    monkeypatch.setattr(get_settings(), reglage, "exploitant@exemple.test" if reglage == "ALERTES_EMAIL"
                        else "smtp.exemple.test", raising=False)
    assert _passage(memoire=memoire)["email"] is True and len(memoire.cles) == 3


def test_un_envoi_en_echec_ne_leve_pas_et_sera_refait(boite, monkeypatch, caplog):
    memoire = FausseMemoire()

    def panne(to, sujet, corps):
        raise OSError("connexion refusée vers exploitant@exemple.test")
    monkeypatch.setattr(notifications, "_send_email", panne)
    with caplog.at_level(logging.WARNING):
        bilan = _passage(memoire=memoire)
    assert bilan["email"] is False and memoire.cles == set()
    assert "exploitant@exemple.test" not in caplog.text                          # jamais l'adresse au journal
    monkeypatch.setattr(notifications, "_send_email", lambda to, sujet, corps: boite.append((to, sujet, corps)))
    assert _passage(memoire=memoire)["email"] is True and len(boite) == 1


def test_une_memoire_en_panne_ne_fait_jamais_taire_la_veille(boite):
    class Illisible(FausseMemoire):
        def smembers(self, nom):
            raise ConnectionError("redis injoignable")

    class NonInscriptible(FausseMemoire):
        def sadd(self, nom, *valeurs):
            raise ConnectionError("redis injoignable")
    memoire = Illisible()
    memoire.cles = {"claude-fable-5-2", "claude-haiku-5-5", "claude-opus-5-5"}
    assert _passage(memoire=memoire)["nouveaux"] == ["claude-fable-5-2", "claude-haiku-5-5", "claude-opus-5-5"]     # tout est redit
    assert _passage(memoire=NonInscriptible())["email"] is True and len(boite) == 2


def test_un_reglage_redis_illisible_ne_fait_pas_taire_la_veille(boite, monkeypatch, caplog):
    monkeypatch.setattr(get_settings(), "REDIS_URL", "pas-une-adresse-redis", raising=False)
    with caplog.at_level(logging.WARNING, logger="services.ai.veille_modeles"):
        bilan = veille_modeles.passage_hebdomadaire(FauxClient(_catalogue()), maintenant=MAINTENANT)
    assert bilan["email"] is True and len(bilan["nouveaux"]) == 3 and len(boite) == 1
    assert "mémoire indisponible" in caplog.text


def test_une_panne_de_l_api_ne_leve_pas_et_previent_l_exploitant(boite, caplog):
    class EnPanne(FauxClient):
        def get(self, path, *, cast_to, options=None):
            requete = httpx.Request("GET", f"https://api.anthropic.com{path}")
            raise anthropic.APIStatusError("x", response=httpx.Response(529, request=requete), body=None)
    memoire = FausseMemoire()
    with caplog.at_level(logging.ERROR, logger="services.ai.veille_modeles"):
        bilan = veille_modeles.passage_hebdomadaire(EnPanne([]), maintenant=MAINTENANT, memoire=memoire)
    assert bilan == {"erreur": "L'API a répondu 529 à la lecture des modèles."}
    assert "529" in caplog.text and memoire.cles == set()
    (_, sujet, corps), = boite
    assert "n'a pas pu lire la liste des modèles" in sujet and "529" in corps and "!" not in sujet + corps


def test_le_passage_ne_change_ni_variable_ni_modele(boite, monkeypatch):
    monkeypatch.setenv("MODELE_ANALYSE_RAPIDE", "claude-haiku-5-5")
    env_avant, table_avant = dict(os.environ), repr(modeles_ia.MODELES) + repr(modeles_ia.ROLES)
    client = FauxClient(_catalogue())
    veille_modeles.passage_hebdomadaire(client, maintenant=MAINTENANT, memoire=FausseMemoire())
    assert dict(os.environ) == env_avant and repr(modeles_ia.MODELES) + repr(modeles_ia.ROLES) == table_avant
    assert {chemin for chemin, _ in client.appels} == {"/v1/models"}              # que la lecture du catalogue


@pytest.mark.skipif(not os.environ.get("SYNORIX_TEST_REDIS_URL"), reason="Redis jetable requis (SYNORIX_TEST_REDIS_URL)")
def test_la_memoire_sur_un_vrai_redis(boite, monkeypatch):
    import redis
    url = os.environ["SYNORIX_TEST_REDIS_URL"]
    monkeypatch.setattr(get_settings(), "REDIS_URL", url, raising=False)
    serveur = redis.Redis.from_url(url, decode_responses=True)
    serveur.delete(veille_modeles.CLE_MEMOIRE)
    try:
        client = FauxClient(_catalogue())
        assert veille_modeles.passage_hebdomadaire(client, maintenant=MAINTENANT)["email"] is True
        assert serveur.smembers(veille_modeles.CLE_MEMOIRE) == {"claude-fable-5-2", "claude-haiku-5-5", "claude-opus-5-5"}
        assert serveur.ttl(veille_modeles.CLE_MEMOIRE) == -1                      # jamais d'expiration
        assert veille_modeles.passage_hebdomadaire(client, maintenant=MAINTENANT)["email"] is False
        assert len(boite) == 1
    finally:
        serveur.delete(veille_modeles.CLE_MEMOIRE)


# ── Les messages à l'exploitant ───────────────────────────────────────────────────────────────────────────────────

def test_plusieurs_adresses_et_valeurs_sans_arobase(boite, monkeypatch):
    monkeypatch.setattr(get_settings(), "ALERTES_EMAIL", " a@exemple.test, , pas-une-adresse ,b@exemple.test ",
                        raising=False)
    assert alertes_exploitant.envoyer("Sujet", "Corps") is True
    assert boite == [(["a@exemple.test", "b@exemple.test"], "Sujet", "Corps")]
    monkeypatch.setattr(get_settings(), "ALERTES_EMAIL", "pas-une-adresse", raising=False)
    assert alertes_exploitant.envoyer("Sujet", "Corps") is False and len(boite) == 1


def test_le_reglage_existe_et_reste_vide_par_defaut():
    from config import Settings
    assert Settings.model_fields["ALERTES_EMAIL"].default == ""
    exemple = (Path(__file__).resolve().parent.parent / ".env.example").read_text(encoding="utf-8")
    assert "\nALERTES_EMAIL=\n" in exemple                                        # documenté, sans valeur


# ── La tâche du lundi ─────────────────────────────────────────────────────────────────────────────────────────────

def test_le_beat_planifie_la_veille_chaque_lundi_sur_une_tache_enregistree():
    from tasks import celery_app
    entree = celery_app.conf.beat_schedule["veille-modeles-ia-lundi"]
    assert entree["task"] == "tasks.veille_modeles_ia.verifier_modeles"
    assert entree["task"] in celery_app.tasks
    assert entree["schedule"] == crontab(minute=0, hour=6, day_of_week=1)        # lundi, 6 h UTC
    # Une fois par semaine : après le passage d'un lundi, le suivant est le lundi d'après ; un beat redémarré en
    # milieu de semaine ne repousse pas le passage (ce que ferait un intervalle de 7 jours).
    for depart, attendu in ((datetime(2026, 12, 21, 6, 0), timedelta(days=7)),
                            (datetime(2026, 12, 23, 14, 30), timedelta(days=4, hours=15, minutes=30))):
        debut, delta, _ = entree["schedule"].remaining_delta(depart.replace(tzinfo=timezone.utc))
        assert (debut + delta) - debut == attendu and (debut + delta).weekday() == 0


def test_la_tache_rend_le_bilan_du_passage(monkeypatch):
    from tasks.veille_modeles_ia import verifier_modeles_tache
    monkeypatch.setattr(veille_modeles, "passage_hebdomadaire", lambda: {"candidats": 4, "nouveaux": [],
                                                                         "a_traiter": [], "email": False})
    resultat = verifier_modeles_tache.apply()
    assert resultat.successful() and resultat.result["candidats"] == 4

