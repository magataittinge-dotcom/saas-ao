"""Un cadre de réponse s'ouvre dans l'API, pendant que le client attend son mémoire : ce qu'il coûte à lire est borné, quoi qu'il contienne.

Un Word de 150 ko peut porter six millions de paragraphes vides, un Excel deux cent mille plages qui se recouvrent : plus d'une minute de lecture."""
import contextlib
import io
import time
import zipfile

import pytest
from docx import Document
from openpyxl import Workbook

from services import cadre_excel, cadre_rempli, garde_archives
from services.garde_archives import MO, ArchiveDemesuree, controler_cadre
from tests.cadre_fabrique import cadre, contenu

PARAGRAPHE, RANGEE = "<w:p/>", "<w:tbl><w:tr><w:tc><w:p/></w:tc></w:tr></w:tbl>"


def _remplacer(octets: bytes, partie: str, change) -> bytes:
    sortie = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(octets)) as a, zipfile.ZipFile(sortie, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as b:
        for nom in a.namelist():
            b.writestr(nom, change(a.read(nom).decode()) if nom == partie else a.read(nom))
    return sortie.getvalue()


def _word(corps: str) -> bytes:
    sortie = io.BytesIO()
    Document().save(sortie)
    return _remplacer(sortie.getvalue(), "word/document.xml", lambda x: x.replace("<w:sectPr", corps + "<w:sectPr", 1))


def _excel(rangees: str = "", suite: str = "") -> bytes:
    classeur, sortie = Workbook(), io.BytesIO()
    classeur.active["A1"] = "Moyens"
    classeur.save(sortie)
    return _remplacer(sortie.getvalue(), "xl/worksheets/sheet1.xml", lambda x: x.replace("</sheetData>", f"{rangees}</sheetData>{suite}"))


def _repete(motif: str, mo: float = 6.5) -> str:
    return motif * int(mo * MO / len(motif))


@pytest.mark.parametrize("fabrique", [
    lambda: _word(_repete(PARAGRAPHE)),
    lambda: _word(_repete(RANGEE)),
    lambda: _word(_repete(PARAGRAPHE, 20)),
    lambda: _excel(_repete('<row r="5"><c r="B5"/></row>')),
    lambda: _excel(suite="<mergeCells>" + _repete('<mergeCell ref="A1:A3000"/>') + "</mergeCells>"),
    lambda: _excel('<row r="6"><c r="B6"/></row>' * 20_000,
                   "<dataValidations>" + _repete('<dataValidation type="list" sqref="Z9"/>', 5) + "</dataValidations>"),
], ids=["paragraphes", "tableaux", "trop de texte", "rangées", "fusions", "listes de choix"])
def test_un_cadre_demesure_se_refuse_vite(fabrique):
    cadre = fabrique()
    lire = cadre_rempli.verifier if b"word/document.xml" in cadre else lambda *a, **k: cadre_excel.verifier(*a, **k, lot=None)
    debut = time.process_time()
    with pytest.raises((cadre_rempli.CadreInadapte, cadre_rempli.CadreIllisible)):
        lire(cadre, contenu(), libelles={})
    assert time.process_time() - debut < 6


@pytest.mark.parametrize("motif", [
    "[À compléter ", "[À compléter] ", "[", "[…] [", "à compléter ", "______ ", "ENTREPRISE : [ ", "Annexes : ", "\t", "\n",
])
def test_un_cadre_plein_de_places_a_remplir_se_lit_vite(motif):
    """200 000 signes dans une cellule, autant sous le tableau : remplis ou refusés, jamais relus sans fin."""
    octets, long = cadre("1. Moyens humains et matériels", [("",)], "2. Méthodologie d'exécution", [("",)]), motif * (200_000 // len(motif))
    corps = "".join(f"<w:p><w:r><w:t xml:space='preserve'>{long}</w:t></w:r></w:p>" for _ in range(2))
    octets = _remplacer(octets, "word/document.xml", lambda x: x.replace("<w:sectPr", corps + "<w:sectPr", 1).replace("</w:tc>", corps + "</w:tc>", 1))
    debut = time.process_time()
    with contextlib.suppress(cadre_rempli.CadreInadapte):
        cadre_rempli.verifier(octets, contenu(), libelles={}, candidat=[("ENTREPRISE", "Synorix Test BTP")], lot="2 — Maçonnerie")
    assert time.process_time() - debut < 6


def test_une_liste_de_choix_posee_sur_une_colonne_entiere_reste_un_cadre():
    """`sqref="C1:C1048576"` : la plage s'arrête à la dernière rangée lue."""
    liste = '<dataValidations count="1"><dataValidation type="list" sqref="C1:C1048576"><formula1>"Oui,Non"</formula1></dataValidation></dataValidations>'
    feuille = cadre_excel._Classeur(_excel('<row r="2"><c r="B2"/><c r="C2"/></row>', liste)).feuilles[0][1]
    assert [case.choix for case in feuille.rangees[2]] == [False, True]


def test_les_dessins_d_un_classeur_ne_comptent_pas_dans_son_texte(monkeypatch):
    """Un vrai classeur d'acheteur porte 33 Mo de dessins et 0,5 Mo de cellules."""
    monkeypatch.setattr(garde_archives, "_MAX_CADRE", MO)
    sortie = io.BytesIO(_excel())
    with zipfile.ZipFile(sortie, "a", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/drawings/drawing1.xml", b"0" * 3 * MO)
    controler_cadre(sortie.getvalue(), 5 * MO)
    with pytest.raises(ArchiveDemesuree):
        controler_cadre(sortie.getvalue(), 3 * MO)
