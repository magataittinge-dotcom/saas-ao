"""Ouvre un .xls (Excel 97 à 2003) déposé par un client ; `garde_archives.controler_tableur` a borné sa taille avant."""
import io
from pathlib import Path
from typing import Iterator

from services.ole2 import SIGNATURE, Ole2

_MAX_FEUILLES = 255


def ouvrir_xls(source):
    """Le classeur xlrd de ces octets ou de ce fichier, ses feuilles lues à la demande ; lève `xlrd.XLRDError` si ce n'en est pas un.

    Chaque ligne garde sa longueur (`ragged_rows`) : complétées jusqu'à la dernière colonne de leur feuille, les lignes de quatre feuilles
    dont une seule cellule est écrite tout au bout prenaient 600 Mo. Ce que xlrd raconte (des noms de feuilles) ne va pas au journal."""
    import xlrd

    octets = source if isinstance(source, (bytes, bytearray)) else Path(source).read_bytes()
    if octets[:8] == SIGNATURE:
        octets = Ole2(octets).flux("Workbook", "Book")
        if not octets:
            raise xlrd.XLRDError("no workbook in this OLE2 container")
    return xlrd.open_workbook(file_contents=octets, logfile=io.StringIO(), on_demand=True, ragged_rows=True)


def feuilles_xls(classeur) -> Iterator:
    """Ses feuilles, une seule à la fois en mémoire ; les 255 premières, le plus qu'Excel 2003 en crée d'un coup."""
    for i in range(min(classeur.nsheets, _MAX_FEUILLES)):
        yield classeur.sheet_by_index(i)
        classeur.unload_sheet(i)
