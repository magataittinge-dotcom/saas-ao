"""Le texte d'un ancien Word (.doc, Word 97 à 2003), lu dans le fichier lui-même : sans LibreOffice, ni attente, ni PDF.

Dans son conteneur (`ole2.py`), le flux « WordDocument » porte les caractères par morceaux, que la table des morceaux d'un autre flux remet
dans l'ordre ([MS-DOC] § 2.4.1). Même forme que le texte d'un .docx (`document_processor.texte_docx`) : un paragraphe par ligne, une ligne
de tableau par ligne, ses cellules séparées par une tabulation, une zone de texte après la ligne qui la porte."""
import re
from struct import unpack_from

from services.ole2 import Ole2

_WORD_97 = 0xA5EC
_CHIFFRE, _TABLE_1 = 0x0100, 0x0200
# Dans l'en-tête : la longueur de chaque partie du texte, puis la place des tables de l'autre flux
_LONGUEURS, _FORMES, _MORCEAUX, _ANCRES, _ZONES = 0x4C, 0xFA, 0x1A2, 0x1DA, 0x25A
_HUIT_BITS = 0x4000_0000
# Les mises en forme, par pages : combien d'octets prend la valeur d'un réglage, selon sa sorte (la septième dit elle-même sa longueur)
_PAGE, _PASSAGES_MAX, _VALEURS = 512, 101, (1, 1, 2, 4, 2, 2, None, 3)
_SUPPRIME = 0x0800

# Un champ (« page 3 », un lien) : seul son résultat s'affiche
_CHAMP = re.compile("\x13[^\x13-\x15]*(?:\x14([^\x13-\x15]*))?\x15")
_CHAMPS_IMBRIQUES = 20
_FIN_DE_LIGNE = re.compile("\r|\x07{2,}")
_EFFACE = 0x02                      # l'octet mis à la place d'un caractère supprimé : « \x02 », ou « \u0202 » sur deux octets
_SIGNES = str.maketrans({"\r": "\n", "\x0b": "\n", "\x0c": "\n", "\x0e": "\n", "\x07": "\t", "\x1e": "-",
                         **dict.fromkeys(map(chr, (*range(1, 7), 8, *range(0x13, 0x16), 0x1F, _EFFACE * 0x101)))})


class DocIllisible(ValueError):
    """Pas un Word 97 à 2003, protégé, ou abîmé."""


def texte_doc(octets: bytes) -> str:
    """Le texte de ce .doc ; lève si le fichier n'en est pas un."""
    conteneur = Ole2(octets)
    texte = conteneur.flux("WordDocument") or b""
    if len(texte) < _ZONES + 8 or unpack_from("<H", texte)[0] != _WORD_97:
        raise DocIllisible("autre format que Word 97 à 2003")
    drapeaux, = unpack_from("<H", texte, 0x0A)
    if drapeaux & _CHIFFRE:
        raise DocIllisible("protégé par un mot de passe")
    tables = conteneur.flux("1Table" if drapeaux & _TABLE_1 else "0Table") or b""

    lettres = _recolle(_sans_le_supprime(texte, _table(texte, tables, _FORMES)), _table(texte, tables, _MORCEAUX))
    corps, notes, en_tetes, macros, commentaires, notes_de_fin, zones = unpack_from("<7I", texte, _LONGUEURS)
    avant = corps + notes + en_tetes + macros + commentaires + notes_de_fin
    return _en_lignes(_avec_ses_zones(
        lettres[:2 * corps].decode("utf-16-le", "replace"), lettres[2 * avant:2 * (avant + zones)].decode("utf-16-le", "replace"),
        _table(texte, tables, _ANCRES), _table(texte, tables, _ZONES)))


def _table(texte: bytes, tables: bytes, place: int) -> bytes:
    debut, longueur = unpack_from("<II", texte, place)
    return tables[debut:debut + longueur]


def _bornes(table: bytes, debut: int, n: int) -> tuple:
    """Les n + 1 bornes de n parties qui se suivent. Dans le désordre, elles feraient lire cent fois le même texte."""
    bornes = unpack_from(f"<{n + 1}I", table, debut)
    if any(a > b for a, b in zip(bornes, bornes[1:])):
        raise DocIllisible("bornes dans le désordre")
    return bornes


def _sans_le_supprime(texte: bytes, formes: bytes) -> bytes:
    """Le suivi des modifications garde dans le fichier ce qu'il a supprimé, une ancienne date de remise par exemple, et ne le dit que dans
    les mises en forme ([MS-DOC] § 2.8.25). Effacé sur place : les autres tables comptent en caractères. Une page abîmée est passée."""
    n, lu, efface = (len(formes) - 4) // 8, bytearray(texte), 0
    for place in dict.fromkeys(unpack_from(f"<{n}I", formes, 4 * (n + 1)) if n > 0 else ()):
        page = texte[_PAGE * (place & 0x3F_FFFF):][:_PAGE]
        if len(page) < _PAGE or page[-1] > _PASSAGES_MAX or b"\0\x08" not in page:     # le réglage
            continue
        passages = page[-1]
        bornes = unpack_from(f"<{passages + 1}I", page)
        for k, (debut, fin) in enumerate(zip(bornes, bornes[1:])):
            reglages = 2 * page[4 * (passages + 1) + k]
            if reglages and efface <= debut <= fin <= len(lu) and _est_supprime(page[reglages + 1:][:page[reglages]]):
                lu[debut:fin] = bytes([_EFFACE]) * (fin - debut)
                efface = fin
    return bytes(lu)


def _est_supprime(reglages: bytes) -> bool:
    i = 0
    while i + 3 <= len(reglages):
        reglage, valeur = unpack_from("<HB", reglages, i)
        if reglage == _SUPPRIME:
            return bool(valeur & 1)                         # 1, ou 0x81 : « le contraire du style », qui ne supprime jamais rien
        i += 2 + (_VALEURS[reglage >> 13] or valeur + 1)
    return False


def _recolle(texte: bytes, clx: bytes) -> bytes:
    """Les caractères du document, dans l'ordre, sur deux octets : les places se comptent ainsi."""
    i = 0
    while clx[i] == 1:                                      # des mises en forme, avant la table des morceaux
        i += 3 + unpack_from("<H", clx, i + 1)[0]
    if clx[i] != 2:
        raise DocIllisible("table des morceaux introuvable")
    n = (unpack_from("<I", clx, i + 1)[0] - 4) // 12
    bornes = _bornes(clx, i + 5, n)
    if bornes[-1] > len(texte):
        raise DocIllisible("plus de texte annoncé que d'octets")
    morceaux = []
    for k, (debut, fin) in enumerate(zip(bornes, bornes[1:])):
        place, = unpack_from("<I", clx, i + 5 + 4 * (n + 1) + 8 * k + 2)
        if place & _HUIT_BITS:
            place = (place ^ _HUIT_BITS) // 2
            morceaux.append(texte[place:place + fin - debut].decode("cp1252", "replace").encode("utf-16-le"))
        else:
            morceaux.append(texte[place:place + 2 * (fin - debut)])
    return b"".join(morceaux)


def _avec_ses_zones(corps: str, zones: str, ancres: bytes, places: bytes) -> str:
    """Chaque zone de texte après la ligne où elle est ancrée ; à la fin, celles dont l'ancre manque."""
    n = (len(places) - 4) // 26 if zones else 0
    bornes = _bornes(places, 0, n) if n > 0 else ()
    contenus = {unpack_from("<I", places, 4 * (n + 1) + 22 * k + 14)[0]: zones[debut:fin] for k, (debut, fin) in enumerate(zip(bornes, bornes[1:]))}
    m = (len(ancres) - 4) // 30 if contenus else 0
    morceaux, vu = [], 0
    for k in range(m):
        forme, = unpack_from("<I", ancres, 4 * (m + 1) + 26 * k)
        if not contenus.get(forme):
            continue
        ancre, = unpack_from("<I", ancres, 4 * k)
        if ancre >= vu:                                     # sinon, une autre zone de la même ligne : à sa suite
            ligne = _FIN_DE_LIGNE.search(corps, ancre)
            if ligne is None:
                break
            morceaux.append(corps[vu:ligne.end()])
            vu = ligne.end()
        morceaux += [contenus.pop(forme), "\r"]
    return "".join([*morceaux, corps[vu:], *(f"\r{contenu}" for contenu in contenus.values())])


def _en_lignes(texte: str) -> str:
    for _ in range(_CHAMPS_IMBRIQUES):
        if "\x13" not in texte:
            break
        texte = _CHAMP.sub(lambda m: m[1] or "", texte)
    lignes = (ligne.strip(" \t") for ligne in re.sub("\x07{2,}", "\n", texte).translate(_SIGNES).split("\n"))
    return "\n".join(ligne for ligne in lignes if ligne)
