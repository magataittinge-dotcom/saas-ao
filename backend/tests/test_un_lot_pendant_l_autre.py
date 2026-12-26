"""Répondre à un lot pendant que Synorix analyse ou rédige l'autre.

L'écran des lots ouvrait le lot choisi avant même de demander le prix de l'analyse : refusée ou annulée, elle laissait toute
l'entreprise sur un lot vide. Et ce que Synorix faisait d'un lot se montrait sur tous : le lot 1 rouvert pendant l'analyse du lot 2
semblait repartir en analyse, et l'échec du lot 2 s'y disait."""
import threading

import pytest

from models.compliance_item import ComplianceItem
from models.notification import Notification
from models.project import Project, ProjectDocument
from models.quota_consumption import QuotaConsumption
from models.reference import Reference  # noqa: F401 — table lue par la rédaction
from routers import analysis
from services.ai import api_preflight
from tests.test_avancee_par_lot import CHOISI, NOMS, TOUT, lot1_fini  # noqa: F401
from tests.test_memoire_par_lot import _joindre as _joindre_la_redaction, ia as redaction  # noqa: F401
from tests.test_pieces_par_lot import AO, _liste, _ouvrir, ao  # noqa: F401 — deux lots analysés sur trois, le premier ouvert


@pytest.fixture
def ia(lot1_fini, test_org, monkeypatch):  # noqa: F811
    """Analyse sans IA : une exigence par lot. `attente` la retient en route, `pannes` fait échouer ces lots, `vus` garde ce qui est
    dit à l'IA de chaque lot."""
    class _IA:
        attente, pannes, vus = threading.Event(), set(), {}

        def _run_pass_chunked(self, texte, systeme, etiquette, competences, projet, entete, *a, **kw):
            _IA.attente.wait(20)
            lot = etiquette.removeprefix("passe2-").removesuffix("-commun")
            if lot in _IA.pannes:
                raise RuntimeError("panne simulée")
            _IA.vus[lot] = entete
            return {"requirements": [{"exigence": f"Planning du {lot}", "category": "technique", "priority": "obligatoire"}]}
    _IA.attente.set()
    monkeypatch.setattr(analysis, "DCEAnalyzer", _IA)
    test_org.plan = "pro"
    lot1_fini.add(ProjectDocument(project_id=AO, type="cctp", file_name="CCTP.pdf", file_url="/uploads/CCTP.pdf", related_lots=["all"],
                                  extracted_text="Prescriptions communes à tous les lots. " * 20))
    lot1_fini.commit()
    return _IA


def _joindre():
    for fil in threading.enumerate():
        if fil.name.startswith("synorix-analysis-"):
            fil.join(timeout=30)


def _lancer(client, *lots, joindre=True, **corps):
    reponse = client.post(f"/api/projects/{AO}/analyze", json={**({"lots": list(lots)} if lots else {}), **corps})
    if joindre:
        _joindre()
    return reponse


def _lire(client) -> dict:
    return client.get(f"/api/projects/{AO}").json()


def _ou(client) -> tuple:
    p = _lire(client)
    return p["selected_lot"], p["current_step"], p["completed_steps"], p["status"]


def _faire(client) -> dict:
    """Ce que Synorix fait de chaque lot."""
    return {l["id"]: l["activite"] for l in _lire(client)["mes_lots"]}


# ─── Le lot s'ouvre au lancement ─────────────────────────────────────────────

def test_lancer_un_autre_lot_l_ouvre(client, ia, lot1_fini):  # noqa: F811
    ia.attente.clear()
    assert _lancer(client, "lot3", joindre=False).status_code == 200
    assert _ou(client) == ("lot3", 3, CHOISI, "en_cours")
    assert (_lire(client)["selected_lot_name"], _lire(client)["processing_status"]) == (NOMS["lot3"], "analyzing")
    ia.attente.set(), _joindre()
    assert _ou(client) == ("lot3", 3, CHOISI, "analyzed")
    assert {l["lot"] for l in _liste(client)} == {None, "lot3"}, "les pièces sont celles du lot ouvert"
    _ouvrir(client, "lot1")
    assert _ou(client) == ("lot1", 6, TOUT, "en_cours")


def _quota_epuise(db, org, monkeypatch):
    db.add_all(QuotaConsumption(organization_id=org.id, kind="analysis") for _ in range(30))
    db.commit()


def _ia_en_panne(db, org, monkeypatch):
    def tomber():
        raise RuntimeError("credit balance is too low")
    monkeypatch.setattr(api_preflight, "_ping", tomber)
    api_preflight._cache.update(ts=0.0, ok=False)


def _rien(db, org, monkeypatch):
    pass


@pytest.mark.parametrize("code,corps,gene", [
    (402, {"lots": ["lot3"]}, _quota_epuise), (503, {"lots": ["lot3"]}, _ia_en_panne),
    (412, {"lots": ["lot2", "lot3"], "cout_confirme": 5}, _rien), (422, {"lots": ["lot99"]}, _rien)])
def test_un_lancement_refuse_laisse_le_lot_ouvert(client, ia, lot1_fini, test_org, monkeypatch, code, corps, gene):  # noqa: F811
    gene(lot1_fini, test_org, monkeypatch)
    refus = client.post(f"/api/projects/{AO}/analyze", json=corps)
    assert refus.status_code == code, refus.text
    assert _ou(client) == ("lot1", 6, TOUT, "en_cours")
    assert _lire(client)["processing_status"] == "ready" and _faire(client) == {"lot1": None, "lot2": None}


def test_relire_ses_lots_garde_celui_qui_est_ouvert(client, ia):
    assert _lancer(client, "lot2", "lot1").status_code == 200
    assert _ou(client) == ("lot1", 6, TOUT, "analyzed")


def test_tout_le_dossier_se_lance_par_son_nom(client, ia):
    """« Tout le dossier » n'était lançable qu'une fois ouvert ; avec un lot, il est refusé."""
    assert _lancer(client, "all", "lot2").status_code == 422
    assert _lancer(client, "all").status_code == 200
    assert _ou(client) == (None, 3, CHOISI, "analyzed")
    assert {"id": "all", "nom": None, "etape": 3, "activite": None} in _lire(client)["mes_lots"]


def test_chaque_lot_lance_garde_son_nom(client, ia):
    """De plusieurs lots ajoutés à la main, seul le premier gardait son nom ; l'IA lisait « Lot 9 » pour l'autre."""
    noms = {"lot8": "Lot 8 — Clôtures", "lot9": "Lot 9 — Espaces verts", "lot1": "Un onglet resté ouvert"}
    assert _lancer(client, "lot8", "lot9", noms=noms).status_code == 200
    assert "Lot 8 — Clôtures" in ia.vus["lot8"] and "Lot 9 — Espaces verts" in ia.vus["lot9"]
    assert {l["id"]: l["nom"] for l in _lire(client)["mes_lots"]} == {
        "lot1": NOMS["lot1"], "lot2": NOMS["lot2"], "lot8": "Lot 8 — Clôtures", "lot9": "Lot 9 — Espaces verts"}
    assert _lancer(client, "lot9", noms={"lot9": "x" * 256}).status_code == 422


# ─── Pendant une analyse ─────────────────────────────────────────────────────

def test_un_lot_s_ouvre_pendant_l_analyse_d_un_autre(client, ia):
    ia.attente.clear()
    _lancer(client, "lot3", joindre=False)
    _ouvrir(client, "lot1")
    assert _ou(client) == ("lot1", 6, TOUT, "en_cours")
    assert (_lire(client)["processing_status"], _faire(client)) == ("ready", {"lot1": None, "lot2": None, "lot3": "analyzing"})
    _ouvrir(client, "lot3")
    assert _ou(client) == ("lot3", 3, CHOISI, "en_cours"), "sa première analyse court : il n'en est plus au choix des lots"
    assert _lire(client)["processing_status"] == "analyzing"
    _ouvrir(client, "lot1")
    ia.attente.set(), _joindre()
    assert _ou(client) == ("lot1", 6, TOUT, "en_cours")
    assert _faire(client) == {"lot1": None, "lot2": None, "lot3": None}
    _ouvrir(client, "lot3")
    assert _ou(client) == ("lot3", 3, CHOISI, "analyzed")


def test_l_echec_d_un_lot_ne_se_dit_que_sur_lui(client, ia):
    ia.pannes.add("lot3")
    _lancer(client, "lot3")
    assert (_lire(client)["processing_status"], _ou(client)) == ("error", ("lot3", 3, CHOISI, "en_cours"))
    phrase = _lire(client)["processing_detail"]
    _ouvrir(client, "lot1")
    assert (_lire(client)["processing_status"], _lire(client)["processing_detail"]) == ("ready", "")
    assert _faire(client) == {"lot1": None, "lot2": None, "lot3": "error"}
    _ouvrir(client, "lot3")
    assert (_lire(client)["processing_status"], _lire(client)["processing_detail"]) == ("error", phrase) and phrase
    assert _ou(client) == ("lot3", 3, CHOISI, "en_cours")
    ia.pannes.clear()
    assert _lancer(client).status_code == 200                   # « Relancer » : le lot ouvert
    assert (_ou(client), _faire(client)["lot3"]) == (("lot3", 3, CHOISI, "analyzed"), None)


# ─── Plusieurs lots, un seul échoue ──────────────────────────────────────────

def test_le_lot_en_echec_reste_a_relancer_et_l_autre_s_ouvre(client, ia, lot1_fini):  # noqa: F811
    """L'écran restait sur le lot en échec, coché « analysé », et rien ne disait lequel relancer."""
    ia.pannes.add("lot3")
    _lancer(client, "lot3", "lot9", noms={"lot9": "Lot 9 — Espaces verts"})
    assert _ou(client) == ("lot9", 3, CHOISI, "analyzed")
    assert (_lire(client)["processing_status"], _faire(client)) == ("ready", {"lot1": None, "lot2": None, "lot3": "error", "lot9": None})
    corps = lot1_fini.query(Notification).filter(Notification.type == "analysis_ready").one().corps
    assert "« AO » (Lot 9 — Espaces verts) est terminée" in corps and "1 lot à relancer depuis l'écran des lots." in corps
    _ouvrir(client, "lot3")
    assert (_lire(client)["processing_status"], _ou(client)) == ("error", ("lot3", 3, CHOISI, "en_cours"))


def test_un_lot_deja_analyse_garde_son_analyse_quand_la_nouvelle_echoue(client, ia):
    ia.pannes.add("lot1")
    _lancer(client, "lot1", "lot3")
    assert _ou(client)[:3] == ("lot1", 6, TOUT)
    assert (_lire(client)["processing_status"], _faire(client)) == ("error", {"lot1": "error", "lot2": None, "lot3": None})


def test_une_archive_illisible_se_dit_sur_tous_les_lots(client, ia):
    ia.pannes.add("lot3")
    _lancer(client, "lot3")
    _ouvrir(client, "lot1")
    assert client.post(f"/api/projects/{AO}/documents", files={"file": ("dce.zip", b"PK\x03\x04" + b"\0" * 64, "application/zip")}).status_code >= 400
    assert _lire(client)["processing_status"] == "error", "ce n'est plus l'échec du lot 3 : le dépôt n'a pas abouti"
    assert _faire(client) == {"lot1": None, "lot2": None}


# ─── Pendant une rédaction, et un seul travail à la fois ─────────────────────

def test_un_lot_s_ouvre_pendant_la_redaction_d_un_autre(client, ao, redaction):  # noqa: F811
    """L'écran « Rédiger » du lot 2 montrait la rédaction du lot 1, puis aucun mémoire. Le lot 1 se rédige sans que « On y va » ait été
    cliqué : son mémoire écrit, la décision est prise (Pièces disait encore « La décision n'est pas encore prise »)."""
    ao.query(Project).update({"current_step": 5, "completed_steps": {**CHOISI, "4": True}, "status": "analyzed"})
    ao.commit()
    redaction.attente.clear()
    assert client.post(f"/api/projects/{AO}/memoire/generate", json={}).status_code == 200
    _ouvrir(client, "lot2")
    assert (_lire(client)["processing_status"], _faire(client)) == ("ready", {"lot1": "generating", "lot2": None})
    redaction.attente.set(), _joindre_la_redaction()
    assert _ou(client) == ("lot2", 3, CHOISI, "analyzed"), "le lot 2 est coché « rédigé »"
    assert _faire(client) == {"lot1": None, "lot2": None}
    _ouvrir(client, "lot1")
    assert _ou(client) == ("lot1", 6, TOUT, "en_cours")


@pytest.mark.parametrize("statut", ["soumis", "sans_suite"])
@pytest.mark.parametrize("chemin", ["analyze", "memoire/generate"])
def test_declare_clos_pendant_le_travail_il_le_reste(client, ao, ia, redaction, chemin, statut):  # noqa: F811
    """La rédaction finie remettait « En cours » le dossier que le client venait de déclarer déposé."""
    ia.attente.clear(), redaction.attente.clear()
    assert client.post(f"/api/projects/{AO}/{chemin}", json={}).status_code == 200
    assert client.patch(f"/api/projects/{AO}", json={"status": statut}).status_code == 200
    ia.attente.set(), redaction.attente.set(), _joindre(), _joindre_la_redaction()
    assert (_lire(client)["status"], _lire(client)["processing_status"]) == (statut, "ready")


@pytest.mark.parametrize("en_cours,chemin,phrase", [
    ("analyzing", "analyze", "Une analyse est déjà en cours pour cet appel d’offres."),
    ("analyzing", "points-a-eclaircir", "Une analyse est en cours pour cet appel d’offres. Vous pourrez préparer les questions dès qu’elle sera finie."),
    ("generating", "analyze", "Une rédaction est en cours pour cet appel d’offres. Vous pourrez lancer l’analyse dès qu’elle sera finie."),
    ("analyzing", "memoire/generate", "Une analyse est en cours pour cet appel d’offres. Vous pourrez lancer la rédaction dès qu’elle sera finie."),
    ("generating", "memoire/generate", "Une rédaction est déjà en cours pour cet appel d’offres.")])
def test_un_seul_travail_a_la_fois(client, ia, lot1_fini, en_cours, chemin, phrase):  # noqa: F811
    """Rédiger pendant une analyse prenait sa place : la première finie disait tout fini, et une seconde pouvait partir."""
    lot1_fini.query(Project).update({"processing_status": en_cours, "activite_lots": ["lot2"]})
    lot1_fini.commit()
    refus = client.post(f"/api/projects/{AO}/{chemin}", json={})
    assert (refus.status_code, refus.json()["detail"]) == (409, phrase)
    assert lot1_fini.query(QuotaConsumption).count() == 0
    lot1_fini.expire_all()
    ligne = lot1_fini.get(Project, AO)
    assert (ligne.processing_status, ligne.activite_lots, ligne.selected_lot) == (en_cours, ["lot2"], "lot1")


@pytest.mark.parametrize("chemin", ["analyze", "memoire/generate"])
def test_un_appel_d_offres_clos_pendant_la_demande_ne_se_rouvre_pas(client, ia, lot1_fini, monkeypatch, chemin):  # noqa: F811
    """Un collègue le dit gagné pendant que Synorix vérifie que l'IA répond : il repassait « en cours »."""
    def gagner():
        lot1_fini.query(Project).update({"status": "gagné"})
        lot1_fini.commit()
    monkeypatch.setattr(api_preflight, "_ping", gagner)
    api_preflight._cache.update(ts=0.0, ok=False)
    refus = client.post(f"/api/projects/{AO}/{chemin}", json={})
    assert refus.status_code == 409 and refus.json()["detail"].startswith("Cet appel d’offres est terminé"), refus.text
    lot1_fini.expire_all()
    ligne = lot1_fini.get(Project, AO)
    assert (ligne.status, ligne.processing_status, ligne.activite_lots) == ("gagné", "ready", None)
    assert lot1_fini.query(QuotaConsumption).count() == 0


# ─── Le score d'un lot ───────────────────────────────────────────────────────

def test_le_score_d_un_lot_ne_lit_que_ses_exigences(client, ao):  # noqa: F811
    """La qualification exigée pour le lot 2 comptait dans le score du lot 1."""
    ao.add(ComplianceItem(project_id=AO, lot="lot2", category="candidature", priority="obligatoire", status="non_couvert",
                          exigence_text="Le candidat justifie de la qualification Qualibat 2112."))
    ao.commit()

    def qualifications():
        reponse = client.get(f"/api/projects/{AO}/synorix-score")
        assert reponse.status_code == 200, reponse.text
        return "Qualibat" in reponse.text
    assert not qualifications()
    _ouvrir(client, "lot2")
    assert qualifications()
