"""Recette finale, point 1 : sur un AO à plusieurs lots, l'Export du lot 05 proposait le tableau
des prix (DPGF) du lot 01a — la première DPGF du projet, quel que soit son lot.

La DPGF proposée est celle du lot exporté (rattachée au lot d'abord, puis une DPGF commune),
jamais celle d'un autre lot. Sans lot choisi : comme avant, la DPGF du dossier. Noms inventés.
Depuis le 24/12/2026, c'est la ligne DPGF de la liste des pièces, la même qu'à l'étape Pièces.
"""
from models.project import Project, ProjectDocument
from services.checklist_builder import generate_checklist_from_db

LOTS = [{"id": "lot1", "nom": "Lot 01 — Gros œuvre"}, {"id": "lot5", "nom": "Lot 05 — Façade"}]


def _projet(db, org_id, pid, selected_lot, dpgf):
    db.add(Project(id=pid, organization_id=org_id, name="AO inventé", selected_lot=selected_lot,
                   lots_detectes=LOTS))
    for i, (nom, lots) in enumerate(dpgf):
        db.add(ProjectDocument(id=f"{pid}-d{i}", project_id=pid, type="dpgf_template", file_name=nom,
                               file_url=f"/uploads/projects/{pid}/{nom}", related_lots=lots))
    db.commit()
    generate_checklist_from_db(db, pid, org_id)


def _trames(client, pid):
    """Les tableaux de l'acheteur que l'étape Déposer propose de remplir."""
    r = client.get(f"/api/projects/{pid}/export/detail")
    assert r.status_code == 200, r.text
    noms = {d["id"]: d["file_name"] for d in r.json()["project_documents"]}
    return [noms[l["template_project_doc_id"]] for l in r.json()["checklist_items"]]


def test_export_du_lot_05_propose_la_dpgf_du_lot_05(client, db_session, test_org):
    _projet(db_session, test_org.id, "p-dpgf-a", "lot5",
            [("DPGF Lot 01a GO.xlsx", ["1a"]), ("DPGF Lot 05 Facade.xlsx", ["5"])])
    assert _trames(client, "p-dpgf-a") == ["DPGF Lot 05 Facade.xlsx"]


def test_export_d_un_lot_sans_dpgf_ne_propose_pas_celle_d_un_autre_lot(client, db_session, test_org):
    _projet(db_session, test_org.id, "p-dpgf-b", "lot5",
            [("DPGF Lot 01b STB.xlsx", ["1b"]), ("DPGF Lot 01a GO.xlsx", ["1a"])])
    assert _trames(client, "p-dpgf-b") == []


def test_dpgf_commune_retenue_et_sans_lot_choisi_comme_avant(client, db_session, test_org):
    _projet(db_session, test_org.id, "p-dpgf-c", "lot5",
            [("DPGF Lot 01a GO.xlsx", ["1a"]), ("DPGF commune.xlsx", ["all"])])
    assert _trames(client, "p-dpgf-c") == ["DPGF commune.xlsx"]
    _projet(db_session, test_org.id, "p-dpgf-d", None, [("DPGF unique.xlsx", None)])
    assert _trames(client, "p-dpgf-d") == ["DPGF unique.xlsx"]
