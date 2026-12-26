"""Une pièce scannée se dit à l'IA (services/piece_scannee.py) : ce que la reconnaissance a pu mal lire n'est ni une erreur de l'acheteur
ni une question à lui poser. Un dossier sans scan part comme avant. Textes inventés."""
from types import SimpleNamespace

import pytest

from models.project import ProjectDocument
from routers import analysis
from services import points_eclaircir as pe
from services.additifs import entete, lire_entete
from services.ai.dce_analyzer import _contenu_utilisateur
from services.piece_scannee import avis, marque, numerisee
from tests.test_memoire_dossier import _lire, _piece
from tests.test_points_eclaircir import PID, _projet, modele  # noqa: F401
from tests.test_sources import dossier  # noqa: F401

RECONNU = "Document numérisé : son texte est reconnu automatiquement, vérifiez-y les dates et les chiffres"
EN_PARTIE = "Document numérisé en partie : pas de texte à lire page 4"


@pytest.mark.parametrize("avertissement,scannee", [(RECONNU, True), (EN_PARTIE, False), (None, False), ("", False), ("Fichier illisible", False)])
def test_seul_un_texte_reconnu_sur_l_image_porte_la_marque(avertissement, scannee):
    piece = ProjectDocument(type="ccap", file_name="CCAP.pdf", extraction_warning=avertissement)
    assert numerisee(avertissement) is scannee and bool(marque(piece)) is scannee
    assert analysis._entete(piece) == f"=== CCAP{' SCANNÉ' if scannee else ''} — CCAP.pdf ===\n"


@pytest.mark.parametrize("texte,dit", [
    ("=== CCAP SCANNÉ — CCAP.pdf ===\nDélai", True), ("=== CCAP — CCAP.pdf ===\nDélai", False),
    ("=== RC — RC.pdf ===\nLe plan\n\n=== CCTP SCANNÉ — c.pdf ===\nBéton", True), ("Le plan est SCANNÉ — voir l'annexe", False),
    ("=== PIÈCE SCANNÉ : RC.pdf ===\nVisite", True), ("", False)])
def test_l_avis_n_est_dit_que_si_une_piece_est_scannee(texte, dit):
    assert bool(avis(texte)) is dit


def test_l_analyse_lit_l_avis_avant_la_piece_scannee_et_rien_de_plus_pour_une_autre():
    [scan] = _contenu_utilisateur("=== CCAP SCANNÉ — CCAP.pdf ===\nPréparation : 1 2 mois")
    assert scan["text"].startswith("Un document marqué SCANNÉ") and scan["text"].endswith("Préparation : 1 2 mois")
    [natif] = _contenu_utilisateur("=== CCAP — CCAP.pdf ===\nPréparation : 1 mois")
    assert natif["text"] == "Voici les documents DCE à analyser :\n\n=== CCAP — CCAP.pdf ===\nPréparation : 1 mois"


@pytest.mark.parametrize("nom", ["Additif n°1.pdf", "Additif SCANNÉ.pdf"])
def test_l_en_tete_d_un_additif_scanne_se_relit(nom):
    additif = SimpleNamespace(file_name=nom, type="additif", extraction_warning=RECONNU, uploaded_at=None)
    ligne = entete(additif, [])
    assert avis(ligne) and lire_entete(ligne + "Le texte.") == (nom, frozenset())


def test_la_redaction_sait_quelle_piece_est_scannee():
    texte = _lire([_piece("CCAP.pdf", "ccap", "Période de préparation : 1 2 mois.", extraction_warning=RECONNU), _piece("RC.pdf", "rc", "Critères.")])
    assert texte.startswith("Un document marqué SCANNÉ") and "=== CCAP SCANNÉ — CCAP.pdf ===" in texte
    assert "=== RÈGLEMENT DE LA CONSULTATION — RC.pdf ===" in texte
    assert "SCANNÉ" not in _lire([_piece("CCAP.pdf", "ccap", "Période de préparation : 1 mois.")])


def test_les_questions_a_l_acheteur_savent_quelle_piece_est_scannee(client, db_session, test_org, modele):  # noqa: F811
    _projet(db_session, test_org.id)
    db_session.query(ProjectDocument).filter_by(file_name="CCAP-demo.pdf").update({"extraction_warning": RECONNU})
    db_session.commit()
    assert client.post(f"/api/projects/{PID}/points-a-eclaircir").status_code == 200
    message = modele["appels"][0]
    assert message.startswith("Un document marqué SCANNÉ")
    assert "=== PIÈCE SCANNÉ : CCAP-demo.pdf ===" in message and "=== PIÈCE : RC-demo.pdf ===" in message


def test_sans_scan_le_message_des_questions_ne_change_pas():
    assert pe.construire_message([("RC.pdf", "Visite")]) == "=== PIÈCE : RC.pdf ===\nVisite"


@pytest.mark.parametrize("avertissement,scannee", [(RECONNU, True), (None, False)])
def test_la_source_dit_que_son_texte_est_reconnu(client, db_session, dossier, avertissement, scannee):  # noqa: F811
    db_session.query(ProjectDocument).filter_by(id="d-src").update({"extraction_warning": avertissement})
    db_session.commit()
    assert client.get("/api/sources/e1").json()["document"]["scannee"] is scannee
