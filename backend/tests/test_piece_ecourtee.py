"""Un cahier publié coupé : deux pages, son sommaire en annonce soixante-deux (`services/piece_ecourtee.py`). Textes inventés."""
from types import SimpleNamespace as N

import pytest

import routers.projects as projects_mod
from services import piece_ecourtee, points_eclaircir
from services.titre_de_piece import PAGE
from tests.pdf_fabrique import pdf_texte
from tests.test_depot_pieces_separees import PID, _ao, _attendre, _piece, disque  # noqa: F401

TITRES = ["Conditions météorologiques", "Compactage des enrobés", "Mise en œuvre du béton", "Joints de dilatation", "Nettoyage des ouvrages", "Plans de récolement"]


def _sommaire(pages=(51, 52, 54, 56, 58, 62), points=" ..............................", titres=TITRES):
    return "\n".join(f"  {40 + n}.1. {titre}{points} {page} " for n, (titre, page) in enumerate(zip(titres, pages)))


def test_deux_pages_d_un_sommaire_qui_en_annonce_soixante_deux():
    lue = piece_ecourtee.lire("CCTP.pdf", 2, _sommaire() + PAGE + "TRAVAUX DE VOIRIE\n8")
    assert lue == (2, 62, "45.1. Plans de récolement .............................. 62")
    assert piece_ecourtee.lire("CCTP.pdf", 2, _sommaire(points=" . . . . . . . ."))[:2] == (2, 62)


@pytest.mark.parametrize("nom, pages, texte", [
    ("CCTP.pdf", 62, _sommaire()),                                                           # il est entier
    ("CCTP.pdf", 45, _sommaire()),                                                           # quelques pages de moins : un décalage suffit
    ("CCTP.docx", 2, _sommaire()), ("CCTP.pdf", None, _sommaire()), ("CCTP.pdf", 2, ""),       # un Word n'a pas de pages
    ("CCTP - sommaire.pdf", 2, _sommaire()), ("Table des matières.pdf", 2, _sommaire()),      # le reste est dans d'autres fichiers
    ("CCTP.pdf", 2, _sommaire(pages=(1, 1, 2, 2, 2, 62))),                                     # une seule ligne au-delà
    ("CCTP.pdf", 12, _sommaire() + PAGE + "43.1. JOINTS DE  DILATATION\nIls sont garnis."),    # numéroté à la suite d'une autre pièce
    ("DPGF.pdf", 2, _sommaire(titres=["……", "--", "m2", "1", "2", "3"])),                     # des pointillés à remplir, sans intitulé
    ("CCTP.pdf", 2, "\n".join(f"Le délai est de {n} jours ouvrés, soit {n}" for n in range(50, 60))),
])
def test_au_moindre_doute_rien(nom, pages, texte):
    assert piece_ecourtee.lire(nom, pages, texte) is None


def test_un_fichier_hostile_ne_fige_rien():
    import time
    debut = time.monotonic()
    piece_ecourtee.lire("CCTP.pdf", 2, "\n".join([". " * 100_000 + "9", "." * 200_000, *["." * 390 + "99"] * 3000]))
    assert time.monotonic() - debut < 2


def test_la_question_se_pose_en_premier_et_passe_les_filtres():
    """Une question sur un texte « coupé » est écartée quand elle vient de l'IA, qui ne reçoit que des extraits : celle-ci se constate."""
    cahier = N(type="cctp", file_name="CCTP voirie.pdf", page_count=2, extracted_text=_sommaire())
    plan = N(type="plan", file_name="Plan.pdf", page_count=2, extracted_text=_sommaire())
    du_modele = [{"question": "Pourriez-vous préciser le délai d'intervention en cas d'urgence ?", "pourquoi": "Deux délais.", "source_document": "CCAP.pdf",
                  "source_page": 3, "extrait": "sous 24 heures"}]
    points = points_eclaircir.fusionner(piece_ecourtee.questions([plan, cahier]), du_modele)
    assert [p["question"] for p in points] == [
        "Le fichier « CCTP voirie » compte 2 pages, alors que son sommaire en annonce 62 : pourriez-vous publier le fichier entier ?", du_modele[0]["question"]]
    assert points[0]["source_document"] == "CCTP voirie.pdf" and points[0]["source_page"] == 2 and points[0]["extrait"].endswith(" 62")
    assert points_eclaircir.lire_points({points_eclaircir.CLE_INFOS: points}) == points


def test_l_ecran_du_depot_le_dit(client, db_session, test_org, disque):  # noqa: F811
    """Noté à la lecture, sur les deux chemins ; un plan, que l'analyse ne lit pas, n'en parle pas."""
    _ao(db_session, test_org.id)
    for nom in ("CCTP.pdf", "Plan de masse.pdf"):
        reponse = client.post(f"/api/projects/{PID}/documents", files={"file": (nom, pdf_texte([_sommaire()] * 2), "application/pdf")})
        assert reponse.status_code == 200, reponse.text
    _attendre()
    _piece(db_session, "gros", None, type_="ccap", nom="CCAP.pdf")
    (disque / PID).mkdir(exist_ok=True)
    (disque / PID / "CCAP.pdf").write_bytes(pdf_texte([_sommaire()] * 2))
    projects_mod._extraire_phase_2(PID, [("gros", "CCAP.pdf")])
    etat = client.get(f"/api/projects/{PID}/extraction-status").json()
    assert etat["ecourtees"] == [{"file_name": nom, "detail": "2 pages, son sommaire en annonce 62"} for nom in ("CCAP.pdf", "CCTP.pdf")]
    assert (etat["warnings"], etat["numerisees"]) == ([], [])


def test_deposee_entiere_elle_ne_se_dit_plus():
    piece = N(file_name="CCTP.pdf", page_count=2, extracted_text=_sommaire(), controle=None)
    piece_ecourtee.noter(piece)
    assert piece_ecourtee.detail("cctp", 2, piece.controle) == "2 pages, son sommaire en annonce 62"
    piece.page_count = 62
    piece_ecourtee.noter(piece)
    assert piece.controle is None and piece_ecourtee.detail("cctp", 62, None) is None
