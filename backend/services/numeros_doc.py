"""Les numéros et les puces des listes automatiques d'un ancien Word (.doc), pour `lecture_doc.py`.

Le fichier n'a que « Moyens humains » et son rang dans une liste ; sans eux, le cadre de mémoire d'un acheteur n'avait plus ni chapitres ni
sous-chapitres, et un règlement plus d'articles. Ses listes ([MS-DOC] § 2.9.131, 2.9.147 et 2.9.150) et ses styles (§ 2.9.271) se lisent ici ;
ce que Word en calcule à l'affichage est celui d'un .docx (`numeros_word.Numeros`)."""
from struct import error, unpack_from
from typing import Dict, Tuple

from services.numeros_word import Niveau, Numeros

_STYLES, _MODELES, _LISTES = 0xA2, 0x2E2, 0x2EA             # dans l'en-tête : leur place dans l'autre flux
STYLE, LISTE, NIVEAU = 0x4600, 0x460B, 0x260A               # les réglages d'un paragraphe
_FORMATS = {0: "decimal", 1: "upperRoman", 2: "lowerRoman", 3: "upperLetter", 4: "lowerLetter", 5: "ordinal", 22: "decimalZero", 23: "bullet",
            255: "none"}
_RANGS = {rang: f"%{rang + 1}" for rang in range(9)}        # « \x00.\x01 » : là où s'écrivent les numéros des niveaux
_AUCUN = 0xFFF
# Combien d'octets prend la valeur d'un réglage, selon sa sorte (la septième dit elle-même sa longueur)
_VALEURS = (1, 1, 2, 4, 2, 2, None, 3)


def reglages(octets: bytes, debut: int, fin: int) -> Dict[int, int]:
    """{réglage: sa valeur si elle tient sur deux octets, sinon son premier octet}."""
    lus: Dict[int, int] = {}
    while debut + 3 <= min(fin, len(octets)):
        reglage, valeur = unpack_from("<HB", octets, debut)
        taille = _VALEURS[reglage >> 13]
        if taille == 2 and debut + 4 <= min(fin, len(octets)):
            valeur, = unpack_from("<H", octets, debut + 2)
        lus[reglage] = valeur
        debut += 2 + (taille or valeur + 1)
    return lus


def numeros_du_doc(texte: bytes, tables: bytes) -> Numeros:
    """Ceux de ce .doc, d'après son en-tête et l'autre flux. Une numérotation abîmée n'est pas suivie : le texte compte plus que ses numéros."""
    try:
        listes, departs = _listes(texte, tables)
        return Numeros(listes, departs, _styles(texte, tables)) if listes else Numeros()
    except (error, IndexError):
        return Numeros()


def _niveau(tables: bytes, i: int, style: int) -> Tuple[Niveau, int]:
    """Le niveau écrit à cette place, et où commence le suivant."""
    depart, format_, drapeaux, des_lettres, du_paragraphe, limite = unpack_from("<iBB18xBBB", tables, i)
    i += 28 + des_lettres + du_paragraphe
    longueur, = unpack_from("<H", tables, i)
    modele = tables[i + 2:i + 2 + 2 * longueur].decode("utf-16-le", "replace").translate(_RANGS)[:60]
    return Niveau(max(0, min(depart, 99_999)), _FORMATS.get(format_, "decimal"), modele, None if style == _AUCUN else str(style),
                  limite if drapeaux & 8 else None, bool(drapeaux & 4)), i + 2 + 2 * longueur


def _listes(texte: bytes, tables: bytes) -> Tuple[dict, dict]:
    """(chaque liste, avec le modèle dont elle vient et ses niveaux ; les niveaux où elle repart)."""
    (i, taille), (ici, celle_ci) = unpack_from("<II", texte, _MODELES), unpack_from("<II", texte, _LISTES)
    if not taille or not celle_ci:
        return {}, {}
    n, = unpack_from("<H", tables, i)
    modeles, suite = {}, i + 2 + 28 * n
    for k in range(n):
        ident, *styles, drapeaux = unpack_from("<i4x9HB", tables, i + 2 + 28 * k)
        niveaux = {}
        for rang in range(1 if drapeaux & 1 else 9):
            niveaux[rang], suite = _niveau(tables, suite, styles[rang])
        modeles[ident] = niveaux

    n, = unpack_from("<I", tables, ici)
    n = min(n, celle_ci // 16)
    listes, departs, suite = {}, {}, ici + 4 + 16 * n
    for k in range(n):
        modele, changes = unpack_from("<i8xB", tables, ici + 4 + 16 * k)
        niveaux, suite = dict(modeles.get(modele, {})), suite + 4
        for _ in range(changes):
            depart, drapeaux = unpack_from("<iI", tables, suite)
            suite, rang = suite + 8, drapeaux & 0xF
            if drapeaux & 0x20:
                nouveau, suite = _niveau(tables, suite, _AUCUN)
                niveaux[rang] = nouveau._replace(style=niveaux[rang].style if rang in niveaux else None)
            elif drapeaux & 0x10 and rang in niveaux:
                niveaux[rang] = niveaux[rang]._replace(depart=max(0, min(depart, 99_999)))
            if drapeaux & 0x10:
                departs.setdefault(str(k + 1), set()).add(rang)
        listes[str(k + 1)] = str(modele), {rang: niveau for rang, niveau in niveaux.items() if rang < 9}
    return listes, departs


def _styles(texte: bytes, tables: bytes) -> dict:
    """{style: (sa liste, son niveau, le style dont il hérite)}."""
    i, taille = unpack_from("<II", texte, _STYLES)
    fin = i + taille
    en_tete, n, base = unpack_from("<HHH", tables, i)
    i += 2 + en_tete
    styles = {}
    for k in range(n):
        if i + 2 > fin:
            break
        longueur, = unpack_from("<H", tables, i)
        debut, i = i + 2, i + 2 + longueur + longueur % 2
        if longueur < base + 2:
            continue
        sorte, = unpack_from("<H", tables, debut + 2)
        if sorte & 0xF != 1:                                # pas un style de paragraphe
            continue
        nom, = unpack_from("<H", tables, debut + base)
        place = debut + base + 2 * nom + 4
        sien, = unpack_from("<H", tables, place)            # le numéro du style, puis ses réglages
        lus = reglages(tables, place + 4, min(place + 2 + sien, debut + longueur))
        styles[str(k)] = str(lus[LISTE]) if LISTE in lus else None, lus.get(NIVEAU), None if sorte >> 4 == _AUCUN else str(sorte >> 4)
    return styles
