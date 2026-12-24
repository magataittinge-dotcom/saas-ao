"""La liste des pièces demandées n'est écrite qu'une fois (vu sur le banc de bout en bout, 24/12/2026).

L'analyse annonçait sa fin, PUIS écrivait la liste. L'écran ouvert entre les deux la trouvait vide et en écrivait une aussi :
chaque pièce était demandée deux fois (« 6 pièces demandées » pour 3), jusqu'au clic sur « Actualiser la liste ».
"""
import threading
from collections import Counter

import pytest
from sqlalchemy.orm import sessionmaker

from models.checklist_item import ChecklistItem
from models.compliance_item import ComplianceItem
from models.organization import Organization
from models.project import Project
from services import checklist_builder
from tests.test_checklist_builder import _seed
from tests.test_purge_ao_audit_9 import moteur  # noqa: F401 — SQLite, puis PostgreSQL si SYNORIX_TEST_PG_URL est posée


def _pieces(db, pid):
    return [(i.document_type_required, i.lot) for i in db.query(ChecklistItem).filter(ChecklistItem.project_id == pid)]


def test_la_liste_est_ecrite_avant_l_annonce_de_la_fin(db_session, test_org, monkeypatch):
    from routers import analysis
    _seed(db_session, test_org.id, "p-fin")
    db_session.query(Project).filter(Project.id == "p-fin").update({"processing_status": "analyzing"})
    db_session.commit()
    vus, vraie = [], checklist_builder.generate_checklist_from_db

    def temoin(db, project_id, org_id, **options):
        vus.append(db.query(Project.processing_status).filter(Project.id == project_id).scalar())
        return vraie(db, project_id, org_id, **options)

    monkeypatch.setattr(checklist_builder, "generate_checklist_from_db", temoin)
    criteres = [{"nom": "Prix", "poids": 40}]
    analyse = {"requirements": [{"exigence": "DC1"}], "criteres_jugement": criteres, "infos_marche": {}}
    assert analysis._finalize_analysis(db_session, "p-fin", test_org.id, analyse, 1, 1)
    projet = db_session.query(Project).filter(Project.id == "p-fin").one()
    assert vus == ["analyzing"]
    assert (projet.processing_status, projet.status, projet.criteres_jugement) == ("ready", "analyzed", criteres)
    assert len(_pieces(db_session, "p-fin")) == 5


@pytest.mark.filterwarnings("error::sqlalchemy.exc.SAWarning")   # deux objets de même identifiant dans la session
def test_une_piece_encore_demandee_garde_son_identifiant(client, db_session, test_org):
    """Vu sur le parcours joué par GitHub (24/12/2026) : la liste lue pendant l'analyse était refaite à sa fin, avec d'autres
    identifiants, et déposer un formulaire répondait « Cette pièce n'est plus dans la liste »."""
    _seed(db_session, test_org.id, "p-id")
    avant = client.get("/api/projects/p-id/checklist").json()          # l'écran ouvert pendant l'analyse
    kbis = next(i["id"] for i in avant if i["document_type_required"] == "kbis")
    # La suite de l'analyse : une pièce de plus, une de moins.
    db_session.query(ComplianceItem).filter(ComplianceItem.exigence_text.contains("Kbis")).delete(synchronize_session=False)
    db_session.add(ComplianceItem(project_id="p-id", exigence_text="Fournir un relevé d'identité bancaire (RIB)",
                                  category="candidature", priority="obligatoire", status="non_couvert", lot="_commun"))
    db_session.commit()
    assert checklist_builder.generate_checklist_from_db(db_session, "p-id", test_org.id) == 5
    apres = {(i.document_type_required, i.lot): i.id for i in db_session.query(ChecklistItem).filter(ChecklistItem.project_id == "p-id")}
    gardees = {(i["document_type_required"], i["lot"]): i["id"] for i in avant if i["id"] != kbis}
    assert {cle: apres.get(cle) for cle in gardees} == gardees and len(gardees) == 4
    assert kbis not in apres.values() and ("rib", None) in apres
    # L'écran d'avant agit toujours sur la bonne pièce.
    dc1 = gardees[("dc1_template", None)]
    r = client.post(f"/api/projects/p-id/checklist/{dc1}/non-concerne", json={"non_concerne": True})
    assert r.status_code == 200, r.text


def test_deux_pieces_de_meme_nom_restent_deux_lignes(db_session, test_org):
    """Une pièce que Synorix ne reconnaît pas n'est jamais fusionnée : l'identifiant d'avant sert à une seule ligne."""
    _seed(db_session, test_org.id, "p-jumelles")
    db_session.add_all([ComplianceItem(project_id="p-jumelles", exigence_text="Fournir la liste des sous-traitants pressentis",
                                       category="candidature", priority="obligatoire", status="non_couvert", lot="_commun")
                        for _ in range(2)])
    db_session.commit()

    def lignes():
        assert checklist_builder.generate_checklist_from_db(db_session, "p-jumelles", test_org.id) == 7
        return [i for (i,) in db_session.query(ChecklistItem.id).filter(ChecklistItem.project_id == "p-jumelles")]

    avant, apres = lignes(), lignes()
    assert len(set(apres)) == 7 and len(set(avant) & set(apres)) == 6


def test_une_liste_impossible_n_empeche_pas_la_fin_de_l_analyse(db_session, test_org, monkeypatch):
    from routers import analysis
    _seed(db_session, test_org.id, "p-ko")

    def panne(db, *_, **__):
        db.query(ChecklistItem).delete()
        raise RuntimeError("base occupée")

    monkeypatch.setattr(checklist_builder, "generate_checklist_from_db", panne)
    criteres = [{"nom": "Prix", "poids": 40}]
    analyse = {"requirements": [{"exigence": "DC1"}], "criteres_jugement": criteres, "infos_marche": {}}
    assert analysis._finalize_analysis(db_session, "p-ko", test_org.id, analyse, 1, 1)
    projet = db_session.query(Project).filter(Project.id == "p-ko").one()
    assert (projet.processing_status, projet.criteres_jugement) == ("ready", criteres)


def test_deux_ecrans_ouverts_en_meme_temps(moteur, monkeypatch):  # noqa: F811
    """Les deux générations lisent avant que l'une écrive : le rendez-vous n'a lieu que si rien ne les met en file."""
    Session = sessionmaker(bind=moteur)
    with Session() as db:
        db.add(Organization(id="org-liste", name="Entreprise d'essai"))
        db.commit()
        _seed(db, "org-liste", "p-duo")
    if moteur.dialect.name != "postgresql":
        with Session() as db:   # une seule écriture à la fois sur SQLite : la seconde ouverture garde la première liste
            assert checklist_builder.generate_checklist_from_db(db, "p-duo", "org-liste", si_absente=True) == 5
            avant = {i for (i,) in db.query(ChecklistItem.id)}
            assert checklist_builder.generate_checklist_from_db(db, "p-duo", "org-liste", si_absente=True) == 5
            assert {i for (i,) in db.query(ChecklistItem.id)} == avant
        return
    rendez_vous, planifier = threading.Barrier(2), checklist_builder.plan_checklist

    def planifier_ensemble(lignes):
        try:
            rendez_vous.wait(timeout=1)
        except threading.BrokenBarrierError:
            pass
        return planifier(lignes)

    monkeypatch.setattr(checklist_builder, "plan_checklist", planifier_ensemble)
    for si_absente in (True, False):
        rendez_vous.reset()
        rendus = []

        def ouvrir():
            with Session() as db:
                rendus.append(checklist_builder.generate_checklist_from_db(db, "p-duo", "org-liste", si_absente=si_absente))

        fils = [threading.Thread(target=ouvrir) for _ in range(2)]
        [f.start() for f in fils]
        [f.join(20) for f in fils]
        with Session() as db:
            assert rendus == [5, 5] and max(Counter(_pieces(db, "p-duo")).values()) == 1
