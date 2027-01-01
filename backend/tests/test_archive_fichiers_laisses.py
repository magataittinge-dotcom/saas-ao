"""Ce qu'une archive contient et qui n'entre pas au dossier se dit : les plans DWG, les photos et un règlement de zéro octet étaient
sautés sans un mot, et le client croyait tout son dossier lu. Noms et contenus inventés, aucun appel extérieur."""
import pytest

from models.project import Project
from services import archive_convertie
from tests.test_depot_memes_noms import CCTP, PID, RC, _archive, _pieces, _zip, ao  # noqa: F401


def _ecartes(reponse):
    return [(e["nom"], e["raison"]) for e in reponse["ecartes"]]


def _etape_faite(db):
    db.expire_all()
    projet = db.get(Project, PID)
    return bool((projet.completed_steps or {}).get("1")), projet.current_step, projet.processing_status


def test_chaque_fichier_laisse_dehors_est_nomme_avec_sa_raison(client, db_session, ao, monkeypatch):  # noqa: F811
    monkeypatch.setattr(archive_convertie, "disponible", lambda: False)        # un serveur sans libarchive
    r = _archive(client, ("DCE/RC.pdf", RC), ("DCE/Plans/Façade.DWG", b"AC1032"), ("DCE/Photos/Vue 1.jpg", b"\xff\xd8"), ("DCE/LISEZ-MOI", b"x"),
                 ("DCE/Annexes.rar", b"Rar!"), ("DCE/CCAP.pdf", b""), ("DCE/Vide.dwg", b""), ("DCE/Lots.zip", b""),
                 ("DCE/Lot 1.zip", _zip(("CCTP.pdf", CCTP), ("Coupe.dwg", b"AC1032"))))
    assert _ecartes(r) == [("Façade.DWG", "format"), ("Vue 1.jpg", "format"), ("LISEZ-MOI", "format"), ("Annexes.rar", "format"),
                           ("CCAP.pdf", "vide"), ("Vide.dwg", "format"), ("Lots.zip", "vide"), ("Coupe.dwg", "format")]
    assert sorted(_pieces(db_session)) == ["CCTP - Lot 1.pdf", "RC.pdf"] and _etape_faite(db_session)[:2] == (True, 2)


def test_ce_que_le_systeme_pose_dans_un_dossier_ne_se_dit_pas(client, db_session, ao):  # noqa: F811
    poses = [("DCE/Thumbs.db", b"x"), ("DCE/Plans/desktop.ini", b"x"), ("ehthumbs.db", b"x"), ("DCE/Icon\r", b""), ("DCE/.DS_Store", b"x"),
             ("DCE/~$RC.docx", b"x"), ("__MACOSX/DCE/._RC.pdf", b"x")]
    r = _archive(client, ("DCE/RC.pdf", RC), *poses)
    assert r["ecartes"] == [] and list(_pieces(db_session)) == ["RC.pdf"]
    # seuls dans l'archive, ils n'en font pas un dossier
    seuls = _archive(client, *poses, nom="Lot 2.zip")
    assert _ecartes(seuls) == [("Lot 2.zip", "vide")] and seuls["extracted_count"] == 0


def test_une_archive_dans_l_archive_qui_ne_s_ouvre_pas(client, db_session, ao):  # noqa: F811
    trop_loin = _zip(("Lot.zip", _zip(("Plans.zip", _zip(("Coupe.zip", _zip(("Coupe.pdf", CCTP))), ("CCTP.pdf", CCTP))))))
    r = _archive(client, ("Annexes.zip", b"PK pas une archive"), ("RC.pdf", RC), ("Lots.zip", trop_loin))
    assert _ecartes(r) == [("Annexes.zip", "illisible"), ("Plans.zip", "illisible")]
    assert list(_pieces(db_session)) == ["RC.pdf"]


@pytest.mark.parametrize("membres, attendu", [([], ("DCE.zip", "vide")), ([("Façade.dwg", b"AC1032")], ("Façade.dwg", "format"))])
def test_une_archive_sans_piece_a_lire_n_avance_pas_l_ao(client, db_session, ao, membres, attendu):  # noqa: F811
    r = _archive(client, *membres, nom="DCE.zip")
    assert _ecartes(r) == [attendu] and r["documents"] == []
    assert _etape_faite(db_session) == (False, 1, "ready")


def test_un_dossier_redepose_a_l_identique_garde_son_etape(client, db_session, ao):  # noqa: F811
    _archive(client, ("RC.pdf", RC))
    projet = db_session.get(Project, PID)
    projet.completed_steps, projet.current_step = {}, 1
    db_session.commit()
    r = _archive(client, ("RC.pdf", RC))
    assert r["deja_presentes"] == ["RC.pdf"] and r["ecartes"] == [] and _etape_faite(db_session)[:2] == (True, 2)
