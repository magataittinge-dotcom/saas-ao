"""Un PDF réimprimé dont les polices ne disent plus leurs lettres (services/lettres_perdues.py) : « !"#$ » ne part ni à l'analyse ni à la rédaction, et
ses pages se reconnaissent sur l'image. 48e dossier joué : 47 pages d'un rapport d'expertise. Textes inventés."""
import time

import pytest

from models.project import ProjectDocument
from services.ai.memoire_dossier import texte_du_dossier
from services.lettres_perdues import accents_remis, sans_lettres
from services.pdf_lecture import lire_document, pages_numerisees
from services.piece_scannee import en_partie
from tests.pdf_fabrique import pdf_texte
from tests.test_depot_pieces_separees import PID, _ao, disque  # noqa: F401
from tests.test_pieces_numerisees import LONGUE, REGLEMENT, _deposer, _dit, _lue, tesseract  # noqa: F401


def _reimprime(texte: str) -> str:
    """Comme Ghostscript numérote les dessins d'une police : dans l'ordre où le texte les demande, à partir de « ! »."""
    rangs: dict[str, str] = {}
    return "".join(c if c.isspace() else rangs.setdefault(c, chr(33 + len(rangs))) for c in texte)


PERDU = _reimprime(LONGUE)
TABLEAU = "1.1 Dépose de la clôture ml 120,00 12,50 1 500,00\n" + "\n".join(f"{i},{i} {i * 7} 12,5 % 0,{i:03d} {i * 3},00 -{i},2" for i in range(1, 40))
MESURES = "\n".join(f"{i / 10:.2f} {i * 1.7:.3f} < {i} {i * 3}" for i in range(10, 90))


@pytest.mark.parametrize("page, perdue", [
    (PERDU, True),
    ("DEPARTEMENT\n" + PERDU, True),                                                    # l'en-tête, dans une autre police, se lit encore
    (PERDU + "\nSignature numérique de Camille Fictif\nDate : 2026.02.13 15:49:49 +01'00'", True),
    (PERDU[:420] + "\nSignature numérique de Camille Fictif\nDirecteur du service des routes\nDate : 2026.02.13 15:49:49 +01'00'", True),       # une page courte
    ("\x01\x02\x03 \x04\x05\x06\x07 \x08\x10\x11 " * 12, True),
    (LONGUE, False), (TABLEAU, False), (MESURES, False),
    ("ACTE D'ENGAGEMENT\nMARCHE PUBLIC DE TRAVAUX\nCONSTRUCTION D'UN MUR DE SOUTENEMENT", False),
    ("1. OBJET ........................ 3\n2. DUREE ________________________ 4\n" * 12, False),
    ("Nom : ______________________ ! # $ & < > ? @\n", False),                         # trop peu de signes pour en dire quelque chose
    ("\uf0b7 \uf0a7 \uf0fc " * 60, False),                                              # les puces d'une police de symboles
    ("Lot <1> & <2> : voir [A], [B] et [C] ! #1 @ mairie ; tarif $ ? oui ! les travaux commencent après la visite des lieux", False),
    ("", False),
])
def test_une_page_qui_ne_dit_plus_ses_lettres(page, perdue):
    assert sans_lettres(page) is perdue


@pytest.mark.parametrize("page, lue", [
    ("Rapport dÈlivrÈ ‡ titre informatif, prËs du rÈseau : líÈtanchÈitÈ, le cÙtÈ, díÍtre", "Rapport délivré à titre informatif, près du réseau : l’étanchéité, le côté, d’être"),
    ("Ècole Paul-Bert, rÈalisÈ, aprËs, fa\u00c1ade, photovolta\u00d4que", "école Paul-Bert, réalisé, après, façade, photovoltaïque"),
    ("prËs du rÈseau", "prËs du rÈseau"),                                                 # deux mots : un nom d'ailleurs, peut-être
    ("LYCÈE, COLLÈGE, GÈRE, ÈVE. La tranchée est remblayée, compactée, contrôlée. Í Ù", "LYCÈE, COLLÈGE, GÈRE, ÈVE. La tranchée est remblayée, compactée, contrôlée. Í Ù"),
])
def test_les_accents_d_un_pdf_fait_sur_mac(page, lue):
    assert accents_remis(page) == lue


def test_une_page_immense_se_regarde_vite():
    debut = time.monotonic()
    for page in ("!" * 300_000, "." * 300_000, "a" * 300_000, "a! " * 100_000, PERDU * 300):
        sans_lettres(page)
        accents_remis(page + "rÈalisÈ prËs " * 20_000)
    assert time.monotonic() - debut < 3


def test_ses_pages_sortent_vides_et_se_reconnaissent_sur_l_image():
    octets = pdf_texte([LONGUE, PERDU, LONGUE])
    lu = lire_document(octets)
    assert (lu.sans_lettres, lu.illisibles, [bool(p) for p in lu.pages]) == ((2,), (), [True, False, True])
    assert pages_numerisees(octets) == [2]


def test_un_reglement_reimprime_se_lit_dans_sa_copie(client, db_session, test_org, disque, tesseract):
    _ao(db_session, test_org.id)
    _deposer(client, "RC.pdf", pdf_texte([PERDU, PERDU]))
    assert tesseract.demandes[0][1] == [1, 2] and _lue(db_session).extracted_text.count("REGLEMENT DE LA CONSULTATION") == 2
    assert _dit(client) == ([], [{"file_name": "RC.pdf", "detail": None}])


@pytest.mark.parametrize("pages, dit", [
    ([LONGUE, PERDU, PERDU], "pages 2 à 3"), ([LONGUE, LONGUE, LONGUE, PERDU], "page 4"), ([LONGUE] * 4 + [PERDU], None)])
def test_un_rapport_dit_les_pages_qui_ne_se_lisent_pas(client, db_session, test_org, disque, tesseract, pages, dit):
    """Un rapport ne passe pas à la reconnaissance ; la rédaction sait qu'elle n'en a pas ces pages."""
    _ao(db_session, test_org.id)
    _deposer(client, "Rapport diagnostic.pdf", pdf_texte(pages))
    piece = _lue(db_session, "Rapport diagnostic.pdf")
    assert (tesseract.demandes, piece.type, "!\"" in piece.extracted_text) == ([], "diagnostic", False)
    assert [p["detail"] for p in _dit(client)[0]] == ([f"pas de texte à lire {dit}"] if dit else [])
    recu = texte_du_dossier(db_session.query(ProjectDocument).filter_by(project_id=PID).all())
    assert "Le présent document fixe" in recu and ("QUE TU N'AS PAS ===\n- Rapport diagnostic.pdf, " + (dit or "") in recu) is bool(dit)


def test_la_part_a_partir_de_laquelle_les_pages_sont_dites():
    assert [en_partie(8, [1] * n) is not None for n in (0, 1, 2)] == [False, False, True]
