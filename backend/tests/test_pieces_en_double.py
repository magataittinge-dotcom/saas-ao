"""« AE.docx » et « AE.pdf » : la même pièce, lue une fois (`services/pieces_en_double.py`)."""
from types import SimpleNamespace as N

import pytest

from routers.analysis import _build_pass1_text
from services.ai.memoire_dossier import texte_du_dossier
from services.pieces_en_double import sans_les_doubles

ACTE = ("ACTE D'ENGAGEMENT\nMarché public de travaux\nLe titulaire s'engage à exécuter les prestations dans un délai de 8 mois.\n"
        "Le présent engagement est valable 180 jours à compter de la date limite de remise des offres.\n") * 6
EN_PDF = "\n\n\n".join(f"ACTE D’ENGAGEMENT\nPage {i} sur 3\n{ACTE[:len(ACTE) // 3 * 3][len(ACTE) // 3 * (i - 1):len(ACTE) // 3 * i]}" for i in (1, 2, 3))


def _p(nom, texte=ACTE, type_="acte_engagement_template", lots=("all",)):
    return N(id=nom, file_name=nom, type=type_, extracted_text=texte, related_lots=list(lots), is_user_completed=False, extraction_warning=None,
             uploaded_at=None)


def _noms(*pieces):
    return [p.file_name for p in sans_les_doubles(pieces)]


def test_le_word_et_son_pdf_font_une_piece_et_c_est_le_pdf_qui_reste():
    assert _noms(_p("AE.docx"), _p("RC.pdf", "Règlement", "rc"), _p("ae.PDF", EN_PDF)) == ["RC.pdf", "ae.PDF"]
    texte, _ = _build_pass1_text([_p("AE.docx"), _p("AE.pdf", EN_PDF)])
    assert texte.count("AE.") == 1 and "AE.pdf" in texte


@pytest.mark.parametrize("autre", [
    _p("AE.pdf", EN_PDF.replace("8 mois", "9 mois")),                                    # un délai corrigé dans un seul des deux
    _p("AE.pdf", EN_PDF[:len(EN_PDF) // 2]),                                             # le début seulement
    _p("AE lot 2.pdf", EN_PDF),                                                          # une autre pièce, bâtie sur le même modèle
    _p("AE.pdf", EN_PDF, lots=("2",)), _p("AE.pdf", EN_PDF, type_="ccap"),
])
def test_deux_pieces_qui_ne_disent_pas_la_meme_chose_restent(autre):
    assert len(_noms(_p("AE.docx"), autre)) == 2


def test_un_word_qui_en_dit_plus_que_le_pdf_reste_avec_lui():
    assert _noms(_p("AE.docx", ACTE + "\nAnnexe : liste des sous-traitants présentés, avec leur montant et leur adresse complète.\n" * 3), _p("AE.pdf", EN_PDF)) == [
        "AE.docx", "AE.pdf"]


def test_le_meme_texte_sous_deux_noms_et_une_piece_sans_texte():
    assert _noms(_p("a.pdf"), _p("b.pdf"), _p("c.pdf", None), _p("d.pdf", None)) == ["a.pdf", "c.pdf", "d.pdf"]


def test_la_redaction_ne_recoit_pas_deux_fois_le_meme_cahier():
    cahier = "Article 3.1 Enduits\nLes enduits à la chaux sont appliqués en trois passes, sur support humidifié.\n" * 20
    texte = texte_du_dossier([_p("CCTP.docx", cahier, "cctp"), _p("CCTP.pdf", cahier + "Page 1", "cctp")])
    assert texte.count("=== ") == 1 and "CCTP.pdf" in texte
