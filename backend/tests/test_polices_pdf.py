"""Les PDF dont le texte sort en numéros de glyphe : lettres retrouvées dans la police jointe (``services/polices_pdf.py``). Textes inventés."""
import logging

import pytest

from services import pdf_ancre, pdf_lecture, polices_pdf
from tests.pdf_fabrique import pdf_lettres_decalees, pdf_texte, police_jointe

LIGNES = ["Mise en œuvre des plaques", "L'entreprise prévoit des filets de protection", "pendant toute la durée des travaux"]


def test_le_texte_decale_se_relit_avec_ses_lettres():
    for format_ in (4, 12):
        octets = pdf_lettres_decalees([LIGNES, ["Nettoyage du chantier"]], format_=format_)
        lu = pdf_lecture.lire_document(octets)
        assert lu.pages == ["\n".join(LIGNES) + "\n", "Nettoyage du chantier\n"] and lu.total == 2


def test_sans_la_table_de_la_police_le_texte_reste_celui_de_pdfium():
    octets = pdf_lettres_decalees([LIGNES], dit_ses_lettres=False)
    lu = pdf_lecture.lire_document(octets)
    assert "œuvre" not in lu.pages[0] and len(lu.pages[0]) > 50
    assert polices_pdf.avec_ses_lettres(octets) is None


def test_un_pdf_qui_se_lit_n_est_jamais_recopie(monkeypatch):
    monkeypatch.setattr(polices_pdf, "avec_ses_lettres", lambda source: pytest.fail("copie inutile"))
    assert "Mise en œuvre" in pdf_lecture.lire_document(pdf_texte(["\n".join(LIGNES)])).pages[0]
    # des noms propres d'Europe centrale ne sont pas des numéros de glyphe
    assert pdf_lecture.copie_lisible(b"", ["Řehoř Dvořák, Łukasz Świątek, Žďár, Čeřňůvka, Běřňůvka, Pářňůvka"]) is None
    assert pdf_lecture.copie_lisible(b"", ["ŝƐĞĞ", "ƈƵǀƌĞ"]) is None


def test_un_gros_fichier_se_donne_par_son_chemin(tmp_path, monkeypatch):
    chemin = tmp_path / "cctp.pdf"
    chemin.write_bytes(pdf_lettres_decalees([LIGNES]))
    monkeypatch.setattr(pdf_lecture, "SEUIL_LECTURE_EN_UNE_FOIS", 10)
    assert "filets de protection" in pdf_lecture.lire_document(str(chemin), max_pages=1).pages[0]
    monkeypatch.setattr(polices_pdf, "TAILLE_MAX", 10)
    assert "filets de protection" not in pdf_lecture.lire_document(str(chemin)).pages[0]


def test_un_fichier_que_la_copie_refuse_garde_son_texte_sans_rien_dire_de_lui(caplog):
    with caplog.at_level(logging.WARNING):
        assert polices_pdf.avec_ses_lettres(b"%PDF-1.4 secret du client") is None
    assert "secret" not in caplog.text and "Polices du PDF non reprises" in caplog.text


def test_une_police_abimee_ne_dit_aucune_lettre():
    entiere = police_jointe({"a": 300, "b": 301})
    assert polices_pdf.lettres_de_la_police(entiere) == {300: 97, 301: 98}
    assert polices_pdf.lettres_de_la_police(entiere[:-4]) == {}
    assert polices_pdf.lettres_de_la_police(b"rien") == {}
    # de deux lettres pour un glyphe, la plus courante : l'espace, pas l'espace insécable
    assert polices_pdf.lettres_de_la_police(police_jointe({" ": 3, "\u00a0": 3, "a": 300})) == {3: 32, 300: 97}


def test_voir_dans_le_dossier_montre_le_passage_relu():
    octets = pdf_lettres_decalees([["Objet du marché"], LIGNES])
    ancres = pdf_ancre.calculer_ancres(octets, "doc-1", [
        {"id": "a", "page": 2, "extrait": "L'entreprise prévoit des filets de protection"},
        {"id": "b", "page": 1, "extrait": "Une phrase que personne n'a écrite ici"},
        {"id": "c", "page": None, "extrait": ""}])
    assert ancres["a"]["niveau"] == "passage" and ancres["a"]["page"] == 2 and len(ancres["a"]["rects"]) == 1
    assert ancres["a"]["citation"]["passage"] == "L'entreprise prévoit des filets de protection"
    assert ancres["b"]["niveau"] == "page" and ancres["c"] is None
