"""T3a — intégrité d'accès & d'états.

- R11 : un projet SOFT-SUPPRIMÉ est inaccessible partout (analyse, mémoire,
        compliance…) — fini les 5 routers qui l'ignoraient et laissaient
        consommer quota + API sur un projet supprimé.
- R12 : pas de relance (analyse/mémoire) sur un appel d'offres que le client
        a déclaré clos (déposé, sans suite, gagné, perdu).
"""
from datetime import date, datetime

import pytest

from models.project import Project, ProjectDocument


def _project(db, org_id, pid, **kw):
    db.add(Project(id=pid, organization_id=org_id, name="X", deadline=date.today(), **kw))
    db.add(ProjectDocument(project_id=pid, type="rc", file_url="x", file_name="rc.pdf",
                           extracted_text="Règlement de consultation. " * 60))
    db.commit()


# ── R11 : projet soft-supprimé inaccessible ───────────────────────────────
def test_soft_deleted_project_blocks_analysis(client, db_session, test_org):
    db_session.get(type(test_org), test_org.id).plan = "pro"
    _project(db_session, test_org.id, "p-del1", deleted_at=datetime.utcnow())
    assert client.post("/api/projects/p-del1/analyze").status_code == 404


def test_soft_deleted_project_blocks_memoire(client, db_session, test_org):
    _project(db_session, test_org.id, "p-del2", selected_lot="all",
             deleted_at=datetime.utcnow())
    assert client.post("/api/projects/p-del2/memoire/generate", json={}).status_code == 404


def test_soft_deleted_project_blocks_compliance(client, db_session, test_org):
    _project(db_session, test_org.id, "p-del3", deleted_at=datetime.utcnow())
    assert client.get("/api/projects/p-del3/compliance").status_code == 404


# ── Ce que le client a déclaré clos, aucun travail de l'IA ne le rouvre ─────
@pytest.mark.parametrize("statut, geste", [("soumis", "« Indiquer le résultat »"), ("sans_suite", "« Décider »"), ("gagné", "« Corriger le résultat »"),
                                           ("perdu", "« Corriger le résultat »")])
@pytest.mark.parametrize("chemin", ["analyze", "memoire/generate"])
def test_un_appel_d_offres_declare_clos_ne_se_rouvre_pas_tout_seul(client, db_session, test_org, statut, geste, chemin):
    """Une analyse relancée remettait un dossier déposé « En cours », sans le dire."""
    db_session.get(type(test_org), test_org.id).plan = "pro"
    _project(db_session, test_org.id, "p-clos", status=statut, selected_lot="all")
    refus = client.post(f"/api/projects/p-clos/{chemin}", json={})
    assert refus.status_code == 409 and geste in refus.json()["detail"], refus.text
    db_session.expire_all()
    assert db_session.get(Project, "p-clos").status == statut
