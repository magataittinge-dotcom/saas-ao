"""Une avancée par lot.

L'appel d'offres n'avait qu'une étape pour tous ses lots. Le lot 1 rédigé, le lot 2 s'ouvrait sur « Déposer », décision et pièces
cochées, sans mémoire. Et le lot 2 décidé, le lot 1 revenait à l'étape du lot 2."""
import importlib.util
import json
import threading
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from models.project import Project
from routers.analysis import _finalize_analysis
from tests.test_api_jamais_figee import PID, base  # noqa: F401 — PostgreSQL : de vrais verrous
from tests.test_pieces_par_lot import AO, LOTS, _ouvrir, ao  # noqa: F401 — deux lots analysés sur trois, le premier ouvert
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401 — une vraie base

SERVEUR = Path(__file__).resolve().parents[1]
NOMS = {l["id"]: l["nom"] for l in LOTS}
TOUT = {"1": True, "2": True, "3": True, "4": True, "5": True}
DEPOSE, CHOISI = {"1": True}, {"1": True, "2": True}


@pytest.fixture
def lot1_fini(ao):  # noqa: F811
    """Le lot 1 est rédigé, prêt à déposer ; le lot 2 n'a que son analyse ; le lot 3 n'a rien."""
    ao.query(Project).update({"current_step": 6, "completed_steps": TOUT, "status": "en_cours"})
    ao.commit()
    return ao


def _lire(client) -> dict:
    return client.get(f"/api/projects/{AO}").json()


def _ou(client) -> tuple:
    p = _lire(client)
    return p["selected_lot"], p["current_step"], p["completed_steps"], p["status"]


# ─── Passer d'un lot à l'autre ───────────────────────────────────────────────

def test_chaque_lot_reprend_ou_il_en_etait(client, lot1_fini):
    _ouvrir(client, "lot2")
    assert _ou(client) == ("lot2", 3, CHOISI, "analyzed"), "le lot 2 attend sa décision"
    assert client.post(f"/api/projects/{AO}/complete-step/3").status_code == 200
    _ouvrir(client, "lot1")
    assert _ou(client) == ("lot1", 6, TOUT, "en_cours")
    _ouvrir(client, "lot2")
    assert _ou(client) == ("lot2", 4, {**CHOISI, "3": True}, "analyzed")


def test_un_lot_jamais_analyse_s_ouvre_sur_le_choix_des_lots(client, lot1_fini):
    _ouvrir(client, "lot3")
    assert _ou(client) == ("lot3", 2, DEPOSE, "en_cours")
    _ouvrir(client, "lot2")
    assert _ou(client) == ("lot2", 3, CHOISI, "analyzed")
    _ouvrir(client, "lot1")
    assert _ou(client) == ("lot1", 6, TOUT, "en_cours")


def test_tout_le_dossier_a_aussi_son_avancee(client, lot1_fini):
    lot1_fini.query(Project).update({"critical_fields": {"lot1": {}, "_all": {}}})
    lot1_fini.commit()
    assert client.post(f"/api/projects/{AO}/lots/select", json={"lot_id": "all"}).status_code == 200
    assert _ou(client) == (None, 3, CHOISI, "analyzed")
    client.post(f"/api/projects/{AO}/complete-step/3")
    _ouvrir(client, "lot1")
    assert _ou(client)[:2] == ("lot1", 6)
    assert client.post(f"/api/projects/{AO}/lots/select", json={}).status_code == 200
    assert _ou(client)[:2] == (None, 4)


@pytest.mark.parametrize("etape,faites", [(1, {}), (2, {"1": True})])
def test_changer_d_avis_avant_l_analyse_ne_range_rien(client, ao, etape, faites):  # noqa: F811
    ao.query(Project).update({"current_step": etape, "completed_steps": faites, "status": "brouillon", "critical_fields": None})
    ao.commit()
    _ouvrir(client, "lot3")
    assert _ou(client) == ("lot3", etape, faites, "brouillon")
    assert ao.scalar(sa.select(Project.lots_suivis).execution_options(populate_existing=True)) is None


def test_ouvrir_de_nouveau_le_meme_lot_ne_change_rien(client, lot1_fini):
    for corps in ({"lot_id": "lot1"}, {"lot_id": "lot1", "lot_name": "Un onglet resté ouvert"}):
        assert client.post(f"/api/projects/{AO}/lots/select", json=corps).json()["selected_lot_name"] == NOMS["lot1"]
        assert _ou(client) == ("lot1", 6, TOUT, "en_cours")


@pytest.mark.parametrize("statut", ["sans_suite", "soumis", "gagné", "perdu"])
def test_un_appel_d_offres_clos_garde_son_statut(client, lot1_fini, statut):
    lot1_fini.query(Project).update({"status": statut})
    lot1_fini.commit()
    _ouvrir(client, "lot2")
    assert _ou(client)[3] == statut
    _ouvrir(client, "lot1")
    assert _ou(client) == ("lot1", 6, TOUT, statut)


def test_un_dossier_illisible_reste_dit_quand_on_change_d_avis(client, ao):  # noqa: F811
    """L'échec de la lecture des pièces est celui du dossier, pas d'un lot."""
    ao.query(Project).update({"current_step": 2, "critical_fields": None, "processing_status": "error", "processing_detail": "Illisible."})
    ao.commit()
    _ouvrir(client, "lot2")
    assert _lire(client)["processing_detail"] == "Illisible."


# ─── Le nom d'un lot ─────────────────────────────────────────────────────────

def test_un_lot_rouvert_garde_son_nom(client, lot1_fini):
    """Un lot ajouté à la main n'est pas dans la liste lue dans le dossier : son nom n'était gardé que tant qu'il était ouvert."""
    client.post(f"/api/projects/{AO}/lots/select", json={"lot_id": "lot9", "lot_name": "Lot 9 — Espaces verts"})
    lot1_fini.query(Project).update({"current_step": 3, "critical_fields": {"lot1": {}, "lot9": {}}})
    lot1_fini.commit()
    _ouvrir(client, "lot1")
    rouvrir = lambda: client.post(f"/api/projects/{AO}/lots/select", json={"lot_id": "lot9"}).json()["selected_lot_name"]  # noqa: E731
    assert rouvrir() == "Lot 9 — Espaces verts"
    _ouvrir(client, "lot1")
    renomme = client.patch(f"/api/projects/{AO}/lots/lot9/rename", json={"user_label": "Plantations"})
    assert renomme.status_code == 200, renomme.text
    assert rouvrir() == "Plantations"
    assert client.patch(f"/api/projects/{AO}/lots/lot9/rename", json={"user_label": "Lot 9 : jardins"}).json()["selected_lot_name"] == "Lot 9 : jardins"
    assert client.patch(f"/api/projects/{AO}/lots/lot8/rename", json={"user_label": "x"}).status_code == 404


def test_un_lot_renomme_garde_le_nom_du_client(client, lot1_fini):
    _ouvrir(client, "lot2")
    client.patch(f"/api/projects/{AO}/lots/lot1/rename", json={"user_label": "Maçonnerie"})
    assert client.post(f"/api/projects/{AO}/lots/select", json={"lot_id": "lot1"}).json()["selected_lot_name"] == "Maçonnerie"


# ─── Les lots de cet appel d'offres, et où chacun en est ─────────────────────

def test_l_appel_d_offres_dit_ou_en_est_chaque_lot(client, lot1_fini):
    assert _lire(client)["mes_lots"] == [{"id": "lot1", "nom": NOMS["lot1"], "etape": 6, "activite": None},
                                         {"id": "lot2", "nom": NOMS["lot2"], "etape": 3, "activite": None}]
    _ouvrir(client, "lot2")
    client.post(f"/api/projects/{AO}/complete-step/3")
    assert [(l["id"], l["etape"]) for l in _lire(client)["mes_lots"]] == [("lot1", 6), ("lot2", 4)]
    assert client.get("/api/projects").json()[0]["mes_lots"] == _lire(client)["mes_lots"]


def test_les_lots_sont_dans_l_ordre_de_leur_numero(client, lot1_fini):
    lot1_fini.query(Project).update({"critical_fields": {c: {} for c in ("lot10", "lot2", "_all", "lot1")}})
    lot1_fini.commit()
    assert [l["id"] for l in _lire(client)["mes_lots"]] == ["all", "lot1", "lot2", "lot10"]


# ─── Une étape se coche sur son lot ──────────────────────────────────────────

def test_une_decision_va_au_lot_de_l_ecran(client, lot1_fini):
    """« On y va » cliqué sur le lot 2 pendant qu'un collègue rouvre le lot 1."""
    reponse = client.post(f"/api/projects/{AO}/complete-step/3?lot=lot2")
    assert reponse.status_code == 200
    assert _ou(client) == ("lot1", 6, TOUT, "en_cours")
    assert [(l["id"], l["etape"]) for l in reponse.json()["mes_lots"]] == [("lot1", 6), ("lot2", 4)]
    assert client.post(f"/api/projects/{AO}/complete-step/3?lot=lot3").status_code == 404
    _ouvrir(client, "lot2")
    assert _ou(client) == ("lot2", 4, {**CHOISI, "3": True}, "analyzed")


@pytest.mark.parametrize("statut,etape,faites", [("en_cours", 6, TOUT), ("sans_suite", 3, CHOISI)])
def test_une_analyse_finie_ne_touche_pas_au_lot_qu_elle_ne_lit_pas(client, ao, test_org, statut, etape, faites):  # noqa: F811
    ao.query(Project).update({"current_step": etape, "completed_steps": faites, "status": statut, "processing_status": "analyzing"})
    ao.commit()
    analyse = {"requirements": [{"exigence": "Fournir un planning"}]}
    assert _finalize_analysis(ao, AO, test_org.id, analyse, 1, 1, lot_specs=[{"lot_id": "lot3"}], lots_livres={"lot3"})
    assert _ou(client) == ("lot1", etape, faites, statut)
    assert ("lot3", 3) in [(l["id"], l["etape"]) for l in _lire(client)["mes_lots"]]


def test_une_analyse_finie_rend_son_lot_a_decider(client, ao, test_org):  # noqa: F811
    ao.query(Project).update({"current_step": 3, "completed_steps": CHOISI, "status": "en_cours", "processing_status": "analyzing"})
    ao.commit()
    analyse = {"requirements": [{"exigence": "Fournir un planning"}]}
    assert _finalize_analysis(ao, AO, test_org.id, analyse, 1, 1, lot_specs=[{"lot_id": "lot2"}, {"lot_id": "lot1"}], lots_livres={"lot2", "lot1"})
    assert _ou(client) == ("lot1", 3, CHOISI, "analyzed")


# ─── Deux personnes en même temps ────────────────────────────────────────────

def test_deux_gestes_au_meme_moment_ne_melangent_pas_deux_lots(client, base):  # noqa: F811
    """« On y va » sur le lot 2 pendant que l'on rouvre le lot 1 : l'étape du lot 2 s'écrivait sur le lot 1."""
    for _ in range(6):
        with base() as db:
            db.query(Project).filter(Project.id == PID).update({
                "selected_lot": "lot2", "selected_lot_name": "Lot 2", "current_step": 3, "completed_steps": CHOISI, "status": "analyzed",
                "critical_fields": {"lot1": {}, "lot2": {}}, "lots_suivis": {"lot1": {"nom": "Lot 1", "etape": 6, "faites": ["3", "4", "5"]}}})
            db.commit()
        depart = threading.Barrier(2)

        def jouer(chemin, corps):
            depart.wait(5)
            reponse = client.post(f"/api/projects/{PID}/{chemin}", json=corps)
            assert reponse.status_code == 200, reponse.text
        gestes = [threading.Thread(target=jouer, args=a) for a in (("lots/select", {"lot_id": "lot1"}), ("complete-step/3?lot=lot2", None))]
        [g.start() for g in gestes], [g.join(20) for g in gestes]
        ligne = client.get(f"/api/projects/{PID}").json()
        assert (ligne["selected_lot"], ligne["current_step"], ligne["completed_steps"]) == ("lot1", 6, TOUT)
        assert [(l["id"], l["nom"], l["etape"]) for l in ligne["mes_lots"]] == [("lot1", "Lot 1", 6), ("lot2", "Lot 2", 4)]


# ─── La migration ────────────────────────────────────────────────────────────

def test_la_migration_0046_rend_son_avancee_au_lot_redige(moteur):  # noqa: F811
    spec = importlib.util.spec_from_file_location("m0046", SERVEUR / "alembic/versions/0046_une_avancee_par_lot.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)

    def jouer(fonction):
        with moteur.begin() as c, Operations.context(MigrationContext.configure(c)):
            fonction()
    jouer(m.downgrade), jouer(m.downgrade)                      # idempotent
    colonnes = lambda: {c["name"] for c in sa.inspect(moteur).get_columns("projects")} & {"lots_suivis", "activite_lots"}  # noqa: E731
    assert colonnes() == set()
    #      AO           ouvert   lot du mémoire   étape  statut       lots analysés
    cas = {"meme":     ("lot1", "lot1",           6,     "en_cours",  ["lot1"]),
           "autre":    ("lot2", "lot1",           6,     "en_cours",  ["lot1", "lot2"]),        # le lot 2 lancé depuis « Déposer »
           "entier":   ("lot2", "",               6,     "soumis",    ["_all"]),
           "inverse":  (None,   "lot1",           5,     "analyzed",  ["lot1"]),
           "ancien":   ("all",  "",               6,     "en_cours",  ["all"]),
           "sans":     ("lot1", None,             4,     "analyzed",  ["lot1", "lot2"])}
    with moteur.begin() as c:
        c.execute(sa.text("INSERT INTO organizations (id, name, plan, billing_provider, billing_country, siret_verified, "
                          "trial_granted) VALUES ('o', 'O', 'free', 'stripe', 'FR', false, true)"))
        for ao_, (ouvert, lot, etape, statut, analyses) in cas.items():
            c.execute(sa.text("INSERT INTO projects (id, organization_id, name, status, selected_lot, current_step, completed_steps, "
                              "critical_fields, lots_detectes) VALUES (:i, 'o', 'AO', :s, :l, :e, :f, :c, :d)"),
                      {"i": ao_, "s": statut, "l": ouvert, "e": etape, "f": json.dumps({**TOUT, "4": False}),
                       "c": json.dumps({a: {} for a in analyses}), "d": json.dumps(LOTS)})
            if lot is not None:
                c.execute(sa.text("INSERT INTO memoires_techniques (id, project_id, content_json, version, lot) VALUES (:i, :i, '{}', 1, :l)"),
                          {"i": ao_, "l": lot})
    jouer(m.upgrade), jouer(m.upgrade)
    assert colonnes() == {"lots_suivis", "activite_lots"}
    range_ = {"etape": 6, "faites": ["3", "5"]}
    with moteur.connect() as c:
        lues = {l.id: l for l in c.execute(sa.select(Project.__table__))}
    for ao_ in ("meme", "ancien", "sans"):                      # rien à ranger : l'avancée est bien celle du lot ouvert
        assert (lues[ao_].lots_suivis, lues[ao_].current_step, lues[ao_].status) == (None, cas[ao_][2], cas[ao_][3])
    assert (lues["autre"].lots_suivis, lues["autre"].current_step, lues["autre"].completed_steps, lues["autre"].status) == (
        {"lot1": {"nom": NOMS["lot1"], **range_}}, 3, CHOISI, "analyzed")
    assert (lues["entier"].lots_suivis, lues["entier"].current_step, lues["entier"].completed_steps, lues["entier"].status) == (
        {"": {"nom": None, **range_}}, 2, DEPOSE, "soumis")
    assert (lues["inverse"].lots_suivis, lues["inverse"].current_step, lues["inverse"].completed_steps, lues["inverse"].status) == (
        {"lot1": {"nom": NOMS["lot1"], **range_, "etape": 5}}, 2, DEPOSE, "en_cours")
