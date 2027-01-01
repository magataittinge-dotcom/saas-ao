"""Ouvre un .xls (Excel 97 à 2003) déposé par un client ; `garde_archives.controler_tableur` a borné sa taille avant."""
import io
import re
from pathlib import Path
from struct import pack, unpack_from
from typing import Iterator, Optional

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

    def ouvrir(octets: bytes):
        return xlrd.open_workbook(file_contents=octets, logfile=io.StringIO(), on_demand=True, ragged_rows=True)

    try:
        return ouvrir(octets)
    except AssertionError:
        return ouvrir(_textes_bien_comptes(octets))


_TEXTES, _SUITE = 0x00FC, 0x003C


def _textes_bien_comptes(octets: bytes) -> bytes:
    """Le même classeur, qui annonce autant de textes qu'il en contient.

    Certains logiciels d'économiste y écrivent le nombre de cases de texte au lieu du nombre de textes différents. Excel et LibreOffice n'en
    tiennent pas compte ; xlrd cherche les textes annoncés après le dernier, et refuse tout le classeur."""
    position, blocs, debut = 0, [], None
    while position + 4 <= len(octets):
        genre, longueur = unpack_from("<HH", octets, position)
        if debut is None and genre == _TEXTES:
            debut, blocs = position + 4, [octets[position + 4:position + 4 + longueur]]
        elif debut is not None:
            if genre != _SUITE:
                break
            blocs.append(octets[position + 4:position + 4 + longueur])
        position += 4 + longueur
    if debut is None or len(blocs[0]) < 8:
        return octets
    return octets[:debut + 4] + pack("<I", _nombre_de_textes(blocs)) + octets[debut + 8:]


def _nombre_de_textes(blocs: list[bytes]) -> int:
    """Combien de textes ces blocs contiennent. Un texte peut passer d'un bloc au suivant : la suite redit alors comment il est écrit."""
    nombre, rang, position = 0, 0, 8
    while True:
        while rang < len(blocs) and position >= len(blocs[rang]):
            rang, position = rang + 1, position - len(blocs[rang])
        if rang == len(blocs) or position + 3 > len(blocs[rang]):
            return nombre
        reste, options = unpack_from("<HB", blocs[rang], position)
        position += 3
        mises_en_forme = annexe = 0
        if options & 0x08:
            mises_en_forme, position = unpack_from("<H", blocs[rang], position)[0], position + 2
        if options & 0x04:
            annexe, position = unpack_from("<I", blocs[rang], position)[0], position + 4
        while reste:
            largeur = 2 if options & 0x01 else 1
            lus = min(reste, (len(blocs[rang]) - position) // largeur)
            reste, position = reste - lus, position + lus * largeur
            if reste:
                rang, position = rang + 1, 1
                if rang == len(blocs) or not blocs[rang]:
                    return nombre
                options = blocs[rang][0]
        position += 4 * mises_en_forme + annexe
        nombre += 1


def feuilles_xls(classeur) -> Iterator:
    """Ses feuilles, une seule à la fois en mémoire ; les 255 premières, le plus qu'Excel 2003 en crée d'un coup."""
    for i in range(min(classeur.nsheets, _MAX_FEUILLES)):
        yield classeur.sheet_by_index(i)
        classeur.unload_sheet(i)


_FORMULE, _PARTAGEE, _DEBUT, _FIN = 0x0006, 0x04BC, 0x0809, 0x000A
_ENTIER = re.compile(r"(?<![\w.'])(\d+)\.0(?=[,)+*/-]|$)")             # « ROUND(D9,2.0) »
_UNE_CASE = re.compile(r"(!\$?([A-Z]{1,3})\$?(\d+)):\$?\2\$?\3\b")     # « 'LOT 1'!F13:F13 »
_RENVOI = 0x01          # la formule de cette case est écrite une fois, pour toute une plage


def formules_xls(classeur, rang: int) -> dict[tuple[int, int], Optional[str]]:
    """(ligne, colonne), comptées à partir de 1 → sa formule, comme Excel l'affiche, sans le « = » (« SUM(F9:F16) »). None : elle ne se relit pas.

    xlrd n'en rend que la valeur calculée. Il sait pourtant les écrire en clair : on lui donne celles de la feuille, une par une."""
    from xlrd.formula import FMLA_TYPE_CELL, FMLA_TYPE_SHARED, decompile_formula

    octets, position, profondeur = classeur.mem, classeur._sh_abs_posn[rang], 0
    lues: dict[tuple[int, int], tuple[bytes, int]] = {}
    partagees: dict[tuple[int, int], bytes] = {}
    derniere = None
    while position + 4 <= len(octets):
        genre, longueur = unpack_from("<HH", octets, position)
        corps, position = octets[position + 4:position + 4 + longueur], position + 4 + longueur
        if genre == _DEBUT:
            profondeur += 1             # un graphique posé sur la feuille s'écrit dedans
        elif genre == _FIN:
            profondeur -= 1
            if profondeur <= 0:
                break
        elif genre == _FORMULE and profondeur == 1 and len(corps) >= 22:
            derniere = unpack_from("<HH", corps)
            taille, = unpack_from("<H", corps, 20)
            lues[derniere] = corps[22:], taille
        elif genre == _PARTAGEE and profondeur == 1 and derniere and len(corps) >= 10:
            partagees[derniere] = corps[8:]

    def en_clair(case: tuple[int, int], jetons: bytes, taille: int) -> Optional[str]:
        type_ = FMLA_TYPE_CELL
        if jetons[:1] == bytes((_RENVOI,)) and len(jetons) >= 5:
            partagee = partagees.get(unpack_from("<HH", jetons, 1))
            if partagee is None:        # une formule matricielle
                return None
            type_, jetons, (taille,) = FMLA_TYPE_SHARED, partagee[2:], unpack_from("<H", partagee)
        try:
            texte = decompile_formula(classeur, jetons, taille, type_, browx=case[0], bcolx=case[1])
            return _UNE_CASE.sub(r"\1", _ENTIER.sub(r"\1", texte)) if texte else None
        except Exception:               # un jeton que xlrd ne connaît pas, ou un fichier abîmé
            return None

    return {(ligne + 1, colonne + 1): en_clair((ligne, colonne), *formule) for (ligne, colonne), formule in lues.items()}
