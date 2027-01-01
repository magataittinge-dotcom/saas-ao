"""Le classeur du tableau de prix à remplir (`services/tableau_vierge.py`) : celui de l'entreprise, à remettre à l'acheteur.

Ses totaux se calculent seuls. Un prix, une quantité que le cahier des charges ne dit pas, le taux de la TVA restent à écrire ; rien ne nomme
l'outil qui l'a préparé. Une option garde son montant à elle, hors du total."""
from __future__ import annotations

import io
import math
from collections.abc import Iterable, Sequence

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE, Cell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.properties import PageSetupProperties
from openpyxl.worksheet.worksheet import Worksheet

from services.tableau_vierge import Ligne

COLONNES = (("N°", 9), ("Désignation", 54), ("Unité", 8), ("Quantité", 11), ("Prix unitaire HT", 16), ("Montant HT", 16))
OPTIONS = "Options et prestations supplémentaires, hors du total"
_VIDES, _VIDES_SANS_LIGNE = 5, 25          # lignes à la disposition de l'entreprise, après celles du cahier des charges, et sans elles
_N, _DESIGNATION, _UNITE, _QUANTITE, _PRIX, _MONTANT = range(1, 7)
_EUROS, _NOMBRE, _TAUX = '#,##0.00 "€"', "#,##0.##", "0.0#%"
_POLICE, _ENCRE = "Calibri", "1F2328"
_FILET = Side(style="thin", color="C9CCD1")
_CADRE = Border(top=_FILET, bottom=_FILET, left=_FILET, right=_FILET)
_ENTETE, _SECTION = PatternFill("solid", fgColor="2B3036"), PatternFill("solid", fgColor="EEF0F2")
_CARACTERES, _POINTS = 58, 13.5            # une ligne de la colonne « Désignation », et sa hauteur


def classeur(titre: str, *, marche: str, lot: str | None, entreprise: str | None, lignes: Sequence[Ligne], options: Iterable[str] = ()) -> bytes:
    """``options`` : celles que le règlement nomme, pour celles que le cahier des charges ne décrit pas."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Tableau de prix"
    rang = 1
    for texte, police in ((titre, _police(14, True)), (marche, _police(11)), (lot, _police(11, True)), (entreprise, _police(11))):
        if texte:
            _texte(ws, rang, 1, texte, police)
            ws.merge_cells(start_row=rang, start_column=1, end_row=rang, end_column=len(COLONNES))
            ws.cell(rang, 1).alignment = Alignment(vertical="center", wrap_text=True)
            ws.row_dimensions[rang].height = max(18, 15.0 * math.ceil(len(texte) / 95) + 4)
            rang += 1
    entete = rang = rang + 1
    for colonne, (nom, largeur) in enumerate(COLONNES, start=1):
        cellule = _texte(ws, rang, colonne, nom, _police(10, True, "FFFFFF"))
        cellule.fill, cellule.border = _ENTETE, _CADRE
        cellule.alignment = Alignment(vertical="center", horizontal="left" if colonne == _DESIGNATION else "center", wrap_text=True)
        ws.column_dimensions[cellule.column_letter].width = largeur
    ws.row_dimensions[rang].height = 22

    de_base = [ligne for ligne in lignes if not ligne.option]
    rang = premiere = entete + 1
    for ligne in de_base + [_VIDE] * (_VIDES if de_base else _VIDES_SANS_LIGNE):
        _ligne(ws, rang, ligne)
        rang += 1
    _totaux(ws, rang, premiere)
    rang += 4
    en_option = [ligne for ligne in lignes if ligne.option] + [Ligne("", nom, False, True) for nom in options]
    if en_option:
        for ligne in (Ligne("", OPTIONS, True, True), *en_option):
            _ligne(ws, rang, ligne)
            rang += 1

    ws.freeze_panes = ws.cell(entete + 1, 1)
    ws.print_title_rows = f"{entete}:{entete}"
    ws.print_area = f"A1:F{rang - 1}"
    ws.page_setup.paperSize, ws.page_setup.orientation = ws.PAPERSIZE_A4, "portrait"
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.page_margins.left = ws.page_margins.right = 0.5
    ws.page_margins.top, ws.page_margins.bottom = 0.6, 0.7
    ws.oddFooter.right.text = "Page &P sur &N"
    ws.sheet_view.showGridLines = False
    wb.properties.title = titre[:200]
    wb.properties.creator = wb.properties.lastModifiedBy = (entreprise or "")[:200]
    wb.properties.language = "fr-FR"
    sortie = io.BytesIO()
    wb.save(sortie)
    return sortie.getvalue()


_VIDE = Ligne("", "", False, False)


def _ligne(ws: Worksheet, rang: int, ligne: Ligne) -> None:
    police = _police(10, ligne.section)
    _texte(ws, rang, _N, ligne.numero, police).alignment = Alignment(vertical="top", horizontal="left")
    _texte(ws, rang, _DESIGNATION, ligne.titre, police).alignment = Alignment(vertical="top", wrap_text=True)
    if not ligne.section:
        _texte(ws, rang, _UNITE, ligne.unite or "", police)
        ws.cell(rang, _QUANTITE).value = ligne.quantite
        ws.cell(rang, _MONTANT).value = f'=IF(OR(D{rang}="",E{rang}=""),"",ROUND(D{rang}*E{rang},2))'
    for colonne in range(1, len(COLONNES) + 1):
        cellule = ws.cell(rang, colonne)
        cellule.border, cellule.font = _CADRE, police
        if ligne.section:
            cellule.fill = _SECTION
        elif colonne >= _UNITE:
            cellule.alignment = Alignment(vertical="top", horizontal="center" if colonne == _UNITE else "right")
            cellule.number_format = {_QUANTITE: _NOMBRE, _PRIX: _EUROS, _MONTANT: _EUROS}.get(colonne, "General")
    ws.row_dimensions[rang].height = _POINTS * max(1, math.ceil(len(ligne.titre) / _CARACTERES)) + 4


def _totaux(ws: Worksheet, rang: int, premiere: int) -> None:
    """Total HT, TVA au taux que l'entreprise écrit, total TTC ; vides tant qu'aucun prix n'y est."""
    derniere, ht, tva, ttc = rang - 1, rang, rang + 1, rang + 2
    for ligne, nom, formule in (
            (ht, "Total HT", f'=IF(COUNT(F{premiere}:F{derniere})=0,"",SUM(F{premiere}:F{derniere}))'),
            (tva, "TVA, au taux de", f'=IF(OR(E{tva}="",F{ht}=""),"",ROUND(F{ht}*E{tva},2))'),
            (ttc, "Total TTC", f'=IF(OR(F{ht}="",F{tva}=""),"",F{ht}+F{tva})')):
        for colonne in range(1, len(COLONNES) + 1):
            cellule = ws.cell(ligne, colonne)
            cellule.border, cellule.font, cellule.fill = _CADRE, _police(10, True), _SECTION
            cellule.alignment = Alignment(vertical="center", horizontal="right")
        _texte(ws, ligne, _DESIGNATION, nom, _police(10, True))
        ws.cell(ligne, _MONTANT).value, ws.cell(ligne, _MONTANT).number_format = formule, _EUROS
        ws.row_dimensions[ligne].height = 19
    ws.cell(tva, _PRIX).number_format, ws.cell(tva, _PRIX).fill = _TAUX, PatternFill()


def _police(taille: int, gras: bool = False, couleur: str = _ENCRE) -> Font:
    return Font(name=_POLICE, size=taille, bold=gras, color=couleur)


def _texte(ws: Worksheet, rang: int, colonne: int, texte: str, police: Font) -> Cell:
    """Un texte reste un texte : « =… » lu dans une pièce n'est jamais une formule."""
    cellule = ws.cell(rang, colonne)
    if texte:
        cellule.value = ILLEGAL_CHARACTERS_RE.sub(" ", texte)
        cellule.data_type = "s"
    cellule.font = police
    return cellule
