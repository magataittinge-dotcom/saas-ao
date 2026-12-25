"""Exports du mémoire : la connexion à la base est rendue AVANT la carte de l'IGN et la conversion LibreOffice.
Un service lent, ou une file d'attente, ne tient plus une connexion du pool. IGN et LibreOffice simulés."""
import io
import zipfile

import pytest

import routers.export as ex
import routers.memoire as mm
import services.pdf_export as pe
from database import engine
from models.memoire import MemoireTechnique
from models.project import Project


@pytest.fixture
def tenues(db_session, test_org, monkeypatch):
    """Les connexions tenues à chaque appel lent, dans l'ordre : la carte, puis LibreOffice."""
    db_session.expire_on_commit = False
    db_session.add(Project(id="p-pdf", organization_id=test_org.id, name="AO PDF"))
    db_session.add(MemoireTechnique(project_id="p-pdf", content_json={"partie_a": {"implantation": "Notre siège."}}))
    db_session.commit()
    comptes = []

    def lent(nom, reponse):
        return lambda *a, **k: comptes.append((nom, engine.pool.checkedout())) or reponse

    monkeypatch.setattr(mm, "generate_location_map", lent("carte", (None, None)))
    for module in (pe, ex):
        monkeypatch.setattr(module, "soffice_available", lambda: True)
        monkeypatch.setattr(module, "docx_to_pdf", lent("LibreOffice", b"%PDF-1.4 invente"))
    monkeypatch.setattr(pe, "docx_numerote", lent("LibreOffice", b"PK docx invente"))
    return comptes


@pytest.mark.parametrize("adresse, attendues", [
    ("12 rue des Tilleuls, 49000 Clairval", [("carte", 0), ("LibreOffice", 0)]), (None, [("LibreOffice", 0)])])        # sans adresse, pas de carte
@pytest.mark.parametrize("chemin", ["memoire/export-docx", "memoire/export-pdf", "export/docx", "export/zip"])
def test_la_connexion_est_rendue_avant_la_carte_et_la_conversion(client, db_session, test_org, tenues, chemin, adresse, attendues):
    test_org.address = adresse
    db_session.commit()
    db_session.close()
    r = client.get(f"/api/projects/p-pdf/{chemin}")
    assert r.status_code == 200, r.text
    octets = r.content
    if chemin == "export/zip":
        with zipfile.ZipFile(io.BytesIO(octets)) as archive:
            octets = archive.read(archive.namelist()[0])
    assert octets.endswith(b"invente")
    assert tenues == attendues
