"""Le texte d'une erreur technique ne va pas à l'écran : il citait un chemin du serveur ou une phrase anglaise du
décompresseur. L'écran reçoit une phrase du produit ; le journal, le motif de l'erreur et l'identifiant du projet."""
import io
import logging
import zipfile

import pytest

from models.project import Project
from services import pipeline_tracker

CHEMIN = "/srv/synorix/backend/uploads/projects/x/DPGF.xlsx"


def test_les_lots_non_reperes_donnent_une_phrase_du_produit(db_session, test_org, monkeypatch, caplog):
    from routers import projects
    db_session.add(Project(id="p-lots", organization_id=test_org.id, name="AO", processing_status="detecting_lots"))
    db_session.commit()

    def _panne(*a, **k):
        raise OSError(5, "Input/output error", CHEMIN)
    monkeypatch.setattr(projects.lot_detector, "detect", _panne)
    with caplog.at_level(logging.ERROR):
        projects._run_lot_detection_background("p-lots", [], "/uploads", sans_ia=True)
    db_session.expire_all()
    projet = db_session.get(Project, "p-lots")
    assert projet.processing_status == "error"
    flux = pipeline_tracker.get_status("p-lots")
    assert projet.processing_detail == flux["current_step"] == "Les lots du dossier n’ont pas pu être repérés. Réessayez dans un instant."
    assert "Input/output error" in caplog.text and "p-lots" in caplog.text and CHEMIN not in caplog.text


@pytest.mark.parametrize("imbriquee", [False, True])
def test_un_membre_de_zip_illisible_se_dit_en_francais(client, db_session, test_org, monkeypatch, caplog, imbriquee):
    from routers import projects
    db_session.add(Project(id="p-zip", organization_id=test_org.id, name="AO"))
    db_session.commit()

    def _panne(*a, **k):
        raise RuntimeError(f"File {CHEMIN!r} is encrypted, password required for extraction")
    monkeypatch.setattr(projects, "_copy_zip_member_bounded", _panne)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Lots.zip" if imbriquee else "RC.pdf", b"x")
    avertissements = []
    with caplog.at_level(logging.WARNING):
        crees = projects._extract_zip_members(archive, "p-zip", None, db_session, projects.Dossier(), avertissements, projects._ZipBudget())
    assert crees == [] and avertissements == ["Lots.zip : archive imbriquée non extractible — déposez-la à part" if imbriquee
                                             else "RC.pdf : fichier illisible dans l’archive — déposez-le à part"]
    assert "RuntimeError ; " in caplog.text and "p-zip" in caplog.text and "password" not in caplog.text


def test_une_dpgf_illisible_dit_quoi_faire_sans_citer_le_serveur(tmp_path):
    from services.dpgf_checker import check_dpgf
    casse = tmp_path / "DPGF.xlsx"
    casse.write_bytes(b"PK\x03\x04 pas un classeur")
    for chemin in (casse, tmp_path / "disparue.xlsx"):
        rapport = check_dpgf(chemin)
        assert rapport["valid"] is False and rapport["warnings"] == [
            "Tableur non lisible en l’état : ouvrez-le dans votre tableur, enregistrez-le au format .xlsx, puis redéposez-le"]
