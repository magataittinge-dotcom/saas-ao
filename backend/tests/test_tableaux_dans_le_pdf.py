"""Un tableau du Word est entier dans le PDF, où qu'il tombe dans la page, et aucune de ses rangées n'est coupée en deux.

LibreOffice perdait toute la suite d'un tableau dont l'en-tête, ou la première rangée, tenait au bas de la page sans son filet mais pas
avec : deux mémoires d'essai sur quarante y laissaient des lignes, sans un mot. Chaque tableau que le produit écrit est donc posé ici de
quatre dixièmes de point en quatre dixièmes de point : sa première rangée, puis son en-tête, passent le bas de la page.
"""
import io
import re
from collections import Counter

import pytest
from docx.oxml.ns import qn
from docx.shared import Pt

from services import cadre_rempli, docx_exporter, fiches_entreprise
from services import memoire_markdown as md
from services.libreoffice_isole import convertir_en_pdf, soffice_available
from services.pdf_lecture import lire_pages
from services.visuels.word import ajouter_tableau

LONG = "Un intitulé assez long pour prendre plusieurs lignes dans la colonne " * 2


def _memoire(doc, noms, entete="Durée", texte=""):
    docx_exporter._rendre_tableau(doc, md.Tableau([[md.Segment("Phase")], [md.Segment(entete)]],
                                                  [[[md.Segment(nom)], [md.Segment(f"{texte}fin {nom}")]] for nom in noms]))


def _memoire_haut(doc, noms):
    _memoire(doc, noms, LONG, LONG)


def _references(doc, noms):
    ajouter_tableau(doc, {"entetes": ["Opération", "Lieu"], "lignes": [[nom, f"fin {nom}"] for nom in noms], "largeurs_cm": [12, 5]}, "Références")


def _fiche(doc, noms):
    encre = dict.fromkeys(("bandeau", "bandeau_texte", "filet", "accent", "accent_pale", "accent_clair", "accent_texte", "encre", "discret"), "#334155")
    lignes = [{"numero": 1, "client": nom, "particulier": False, "client_adresse": "", "intervention": "", "chantier": f"fin {nom}", "lieu": "",
               "travaux": "", "montant": "1 000 €"} for nom in noms]
    fiches_entreprise._tableau_references(doc, {"lignes": lignes, "note": "", "total": {"chantiers": 4, "sous_traitance": 0, "montant": "4 000 €"}}, encre)


def _fiche_d_une_reference(doc, noms):
    _fiche(doc, noms[:1])


@pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")
@pytest.mark.parametrize("ecrire, hauteur, rangees", [
    (_memoire, 54, 4), (_memoire, 54, 5), (_memoire, 54, 3), (_memoire, 36, 2), (_memoire, 36, 1), (_memoire_haut, 126, 4), (_memoire_haut, 126, 3),
    (_references, 57, 4), (_fiche, 78, 4), (_fiche, 78, 2), (_fiche_d_une_reference, 44, 4)])
def test_aucune_rangee_perdue_ni_coupee_au_bas_d_une_page(ecrire, hauteur, rangees):
    doc = docx_exporter._setup_doc("Entreprise", "Essai")
    reste = docx_exporter.HAUTEUR_UTILE_CM * 72 / 2.54 - 19.45                 # ce que laisse, sur sa page, la ligne « cas n »
    positions = [round(reste - hauteur - 2 + 0.4 * k, 2) for k in range(int(hauteur / 0.4) + 6)]
    noms = [[f"r{k}x{i}" for i in range(rangees)] for k in range(len(positions))]
    for k, position in enumerate(positions):
        doc.add_paragraph(f"cas {k}").paragraph_format.page_break_before = True
        vide = doc.add_paragraph()
        vide.paragraph_format.line_spacing, vide.paragraph_format.space_after = Pt(position), Pt(0)
        ecrire(doc, noms[k])
    ecrits = Counter(re.findall(r"r\d+x\d+", " ".join(t.text or "" for t in doc.element.body.iter(qn("w:t")))))
    octets = io.BytesIO()
    doc.save(octets)

    pages = [Counter(re.findall(r"r\d+x\d+", page)) for page in lire_pages(convertir_en_pdf(octets.getvalue(), ".docx"))]
    assert len(ecrits) >= len(positions) and sum(pages, Counter()) == ecrits, "rangées perdues"
    assert not [page for page in pages if set(page.values()) - {2}], "rangée coupée entre deux pages"       # son nom y est au début et à la fin
    restent = [Counter(nom.split("x")[0] for nom in page) for page in pages]
    assert not [page for page in restent if 1 in page.values()] or rangees == 1 or ecrire is _fiche_d_une_reference, "rangée seule sur une page"


@pytest.mark.skipif(not soffice_available(), reason="LibreOffice absent de cet environnement")
def test_dans_l_encadre_d_un_acheteur_aucune_rangee_n_est_perdue():
    """La même grille, sous un texte, dans la case où l'acheteur fait répondre : une position sur cent cinquante y perdait quatre rangées."""
    reste = docx_exporter.HAUTEUR_UTILE_CM * 72 / 2.54
    positions = [round(reste - 85 + 0.5 * k, 2) for k in range(70)]
    doc = docx_exporter._setup_doc("Entreprise", "Essai")
    for k, position in enumerate(positions):
        doc.add_paragraph().paragraph_format.page_break_before = True
        encadre = doc.add_table(rows=1, cols=1, style="Table Grid").rows[0].cells[0]
        haut = encadre.paragraphs[0].paragraph_format
        haut.line_spacing, haut.space_after = Pt(position), Pt(0)
        avant = list(doc.element.body)
        _memoire(doc, [f"r{k}x{i}" for i in range(6)])
        for el in [el for el in doc.element.body if not any(el is deja for deja in avant)]:
            encadre._tc.append(el)
        encadre.add_paragraph("La suite.")
        cadre_rempli._sans_en_tete_repete(encadre._tc)
    octets = io.BytesIO()
    doc.save(octets)
    lus = Counter(re.findall(r"r\d+x\d+", " ".join(lire_pages(convertir_en_pdf(octets.getvalue(), ".docx")))))
    assert lus == Counter({f"r{k}x{i}": 2 for k in range(len(positions)) for i in range(6)})


def test_sous_une_seule_reference_le_total_garde_son_trait():
    doc = docx_exporter._setup_doc("Entreprise", "Essai")
    _fiche(doc, ["Commune de Lorval"])
    total = doc.tables[0].rows[-1]._tr
    assert [[e.get(qn("w:sz")) for e in tc.iter(qn("w:top"))] for tc in total.tc_lst] == [["12"], ["12"]]
