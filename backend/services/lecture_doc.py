"""Le texte d'un ancien Word (.doc, Word 97 à 2003), lu dans le fichier lui-même : sans LibreOffice, ni attente, ni PDF.

Dans son conteneur (`ole2.py`), le flux « WordDocument » porte les caractères par morceaux, que la table des morceaux d'un autre flux remet
dans l'ordre ([MS-DOC] § 2.4.1). Même forme que le texte d'un .docx (`document_processor.texte_docx`) : un paragraphe par ligne, une ligne
de tableau par ligne, ses cellules séparées par une tabulation, un tableau imbriqué ou une zone de texte après la ligne qui les porte. Les
numéros et les puces que Word calcule à l'affichage y sont aussi (`numeros_doc.py`)."""
import re
from bisect import bisect_right
from itertools import accumulate
from struct import pack, unpack_from
from typing import Dict, Iterator, List, NamedTuple, Tuple, Union

from services.lecture_odt import rangee
from services.numeros_doc import LISTE, NIVEAU, STYLE, numeros_du_doc, reglages
from services.ole2 import Ole2

_WORD_97 = 0xA5EC
_CHIFFRE, _TABLE_1 = 0x0100, 0x0200
# Dans l'en-tête : la longueur de chaque partie du texte, puis la place des tables de l'autre flux
_LONGUEURS, _CARACTERES, _PARAGRAPHES, _MORCEAUX, _ANCRES, _ZONES = 0x4C, 0xFA, 0x102, 0x1A2, 0x1DA, 0x25A
_HUIT_BITS = 0x4000_0000
_PAGE = 512                         # les mises en forme, par pages
_SUPPRIME, _EN_TABLEAU, _FIN_DE_RANGEE, _PROFONDEUR, _FIN_DE_SOUS_CELLULE, _FIN_DE_SOUS_RANGEE = 0x0800, 0x2416, 0x2417, 0x6649, 0x244B, 0x244C
_AILLEURS, _SYMBOLE = 0x6646, 0x6A09        # une rangée de vingt colonnes a trop de réglages pour la page : ils sont ailleurs

# Un champ (« page 3 », un lien) : seul son résultat s'affiche
_CHAMP = re.compile("\x13[^\x13-\x15]*(?:\x14([^\x13-\x15]*))?\x15")
_CHAMPS_IMBRIQUES = 20
_EFFACE = 0x02                      # l'octet mis à la place d'un caractère supprimé : « \x02 », ou « \u0202 » sur deux octets
_SIGNES = str.maketrans({"\x1e": "-", **dict.fromkeys(map(chr, (*range(1, 7), 8, *range(0x13, 0x16), 0x1F, _EFFACE * 0x101)))})
# Mis à la place des fins de paragraphe d'un tableau : dans une cellule, fin de rangée ; puis les mêmes dans un tableau imbriqué
PARAGRAPHE, RANGEE, SOUS_PARAGRAPHE, SOUS_CELLULE, SOUS_RANGEE = "\x1c\x1d\x18\x1a\x19"
CELLULE = "\x07"
_FIN_DE_LIGNE = re.compile("[\r\x1d]")
_LIGNES = "[\r\x0c\x0e\x1d]"
_FIN_DE_PARAGRAPHE = re.compile("[\r\x07\x0c\x18\x19\x1a\x1c\x1d]")
_SUR_DEUX = re.compile("[\U00010000-\U0010ffff]")           # un signe qui compte pour deux dans le fichier


class DocIllisible(ValueError):
    """Pas un Word 97 à 2003, protégé, ou abîmé."""


def texte_doc(octets: bytes) -> str:
    """Le texte de ce .doc ; lève si le fichier n'en est pas un."""
    lu = _parties(octets)
    return en_lignes(_avec_ses_zones(_en_rangees(lu.corps), _en_rangees(lu.zones), lu.ancres, lu.places, lu.numeros))


def rangees_doc(octets: bytes) -> Iterator[Union[str, List[str]]]:
    """Dans l'ordre : un paragraphe, ou une rangée de tableau, chaque cellule à sa place, vide comprise. Un tableau s'arrête au paragraphe
    qui le suit, vide aussi. Sans les mises en forme (abîmées), une cellule vide ressemble à une fin de rangée : aucune rangée n'est donnée."""
    lu = _parties(octets)
    return rangees(_avec_ses_numeros(lu.corps, lu.numeros))


def rangees(corps: str) -> Iterator[Union[str, List[str]]]:
    for ligne in re.split(_LIGNES, _sans_champs(corps).translate(_SIGNES)):
        *cellules, reste = re.sub(f"[\x0b{SOUS_PARAGRAPHE}{SOUS_CELLULE}{SOUS_RANGEE}{PARAGRAPHE}]", " ", ligne).split(CELLULE)
        yield [cellule.strip() for cellule in cellules] if cellules and RANGEE in corps else reste.strip()


class _Parties(NamedTuple):
    corps: str
    zones: str
    ancres: bytes                   # des zones de texte, et leurs places
    places: bytes
    numeros: List[Tuple[int, str]]  # (où il s'écrit dans le corps, « 3.2 »)


def _parties(octets: bytes) -> _Parties:
    conteneur = Ole2(octets)
    texte = conteneur.flux("WordDocument") or b""
    if len(texte) < _ZONES + 8 or unpack_from("<H", texte)[0] != _WORD_97:
        raise DocIllisible("autre format que Word 97 à 2003")
    drapeaux, = unpack_from("<H", texte, 0x0A)
    if drapeaux & _CHIFFRE:
        raise DocIllisible("protégé par un mot de passe")
    tables = conteneur.flux("1Table" if drapeaux & _TABLE_1 else "0Table") or b""

    lu = bytearray(texte)
    _marque_les_rangees(lu, texte, _table(texte, tables, _PARAGRAPHES))
    _efface_le_supprime(lu, texte, _table(texte, tables, _CARACTERES))
    morceaux = _morceaux(texte, _table(texte, tables, _MORCEAUX))
    lettres = _recolle(bytes(lu), morceaux)
    corps, notes, en_tetes, macros, commentaires, notes_de_fin, zones = unpack_from("<7I", texte, _LONGUEURS)
    avant = corps + notes + en_tetes + macros + commentaires + notes_de_fin
    du_corps, des_zones = (part.decode("utf-16-le", "replace") for part in (lettres[:2 * corps], lettres[2 * avant:2 * (avant + zones)]))
    return _Parties(du_corps, des_zones, _table(texte, tables, _ANCRES), _table(texte, tables, _ZONES),
                    _numeros(du_corps, texte, tables, morceaux))


def _table(texte: bytes, tables: bytes, place: int) -> bytes:
    debut, longueur = unpack_from("<II", texte, place)
    return tables[debut:debut + longueur]


def _bornes(table: bytes, debut: int, n: int) -> tuple:
    """Les n + 1 bornes de n parties qui se suivent. Dans le désordre, elles feraient lire cent fois le même texte."""
    bornes = unpack_from(f"<{n + 1}I", table, debut)
    if any(a > b for a, b in zip(bornes, bornes[1:])):
        raise DocIllisible("bornes dans le désordre")
    return bornes


def _passages(texte: bytes, formes: bytes, largeur: int, *cherches: int) -> Iterator[Tuple[int, int, dict]]:
    """(début, fin, réglages) des passages du fichier, dans les pages où l'un des réglages cherchés figure, toutes s'il n'y en a pas
    ([MS-DOC] § 2.9.33 et 2.9.167).
    Une page abîmée est passée, ce qui recule aussi : cent fois le même passage occuperait le serveur."""
    n, lu = (len(formes) - 4) // 8, 0
    for place in dict.fromkeys(unpack_from(f"<{n}I", formes, 4 * (n + 1)) if n > 0 else ()):
        page = texte[_PAGE * (place & 0x3F_FFFF):][:_PAGE]
        if len(page) < _PAGE or 4 + (4 + largeur) * page[-1] >= _PAGE or cherches and not any(pack("<H", reglage) in page for reglage in cherches):
            continue
        bornes = unpack_from(f"<{page[-1] + 1}I", page)
        if list(bornes) != sorted(bornes):
            continue
        for k, (debut, fin) in enumerate(zip(bornes, bornes[1:])):
            if lu <= debut < fin <= len(texte):
                yield debut, fin, _reglages(page, 2 * page[4 * len(bornes) + largeur * k], largeur > 1)
                lu = fin


def _reglages(page: bytes, place: int, de_paragraphe: bool) -> Dict[int, int]:
    """Ceux d'un paragraphe suivent le numéro de son style, et leur longueur compte par deux."""
    if not place:
        return {}                                           # ceux du style
    if not de_paragraphe:
        return reglages(page, place + 1, place + 1 + page[place])
    i, fin = (place + 1, place + 2 * page[place]) if page[place] else (place + 2, place + 2 + 2 * page[place + 1])
    return {STYLE: unpack_from("<H", page, i)[0], **reglages(page, i + 2, fin)} if i + 2 <= _PAGE else {}


def _efface_le_supprime(lu: bytearray, texte: bytes, formes: bytes) -> None:
    """Le suivi des modifications garde dans le fichier ce qu'il a supprimé, une ancienne date de remise par exemple, et ne le dit que dans
    les mises en forme. Effacé sur place : les autres tables comptent en caractères. Une case à cocher aussi, ou un « µ » pris dans une police
    de symboles : Word écrit « ( » à leur place."""
    for debut, fin, lus in _passages(texte, formes, 1, _SUPPRIME, _SYMBOLE):
        supprime = lus.get(_SUPPRIME, 0) & 1                # 1, ou 0x81 : « le contraire du style », qui ne supprime jamais rien
        if supprime or _SYMBOLE in lus and not texte[debut:fin].strip(b"(\0"):
            lu[debut:fin] = bytes([_EFFACE]) * (fin - debut)


def _marque_les_rangees(lu: bytearray, texte: bytes, formes: bytes) -> None:
    """Dans un tableau, un paragraphe d'une cellule finit comme un autre, et une rangée comme une cellule : seules leurs mises en forme les
    distinguent ([MS-DOC] § 2.4.3). Marqués sur place."""
    for _debut, fin, lus in _passages(texte, formes, 13, _EN_TABLEAU, _AILLEURS):
        i = _dernier_signe(texte, fin)
        if texte[i] == 0x07 and (lus.get(_FIN_DE_RANGEE) or _AILLEURS in lus):
            lu[i] = ord(RANGEE)
        elif texte[i] == 0x0D and lus.get(_EN_TABLEAU):
            lu[i] = ord(SOUS_RANGEE if lus.get(_FIN_DE_SOUS_RANGEE) else SOUS_CELLULE if lus.get(_FIN_DE_SOUS_CELLULE)
                        else SOUS_PARAGRAPHE if lus.get(_PROFONDEUR, 1) > 1 else PARAGRAPHE)


def _dernier_signe(texte: bytes, fin: int) -> int:
    return fin - (2 if texte[fin - 2:fin] in (b"\r\0", b"\x07\0", b"\x0c\0") else 1)          # de deux octets, ou d'un


def _numeros(corps: str, texte: bytes, tables: bytes, morceaux: List["_Morceau"]) -> List[Tuple[int, str]]:
    """Le numéro ou la puce de chaque paragraphe du corps, et sa place : au début du paragraphe. Une case où Word n'écrit qu'un numéro
    le garde (« 1 | Gros œuvre »)."""
    numeros = numeros_du_doc(texte, tables)
    if not numeros:
        return []
    par_place, lus = sorted((m.place, m) for m in morceaux), {}
    places = [place for place, _ in par_place]
    for _debut, fin, ceux_la in _passages(texte, _table(texte, tables, _PARAGRAPHES), 13):
        signe = _dernier_signe(texte, fin)
        if k := bisect_right(places, signe):
            m = par_place[k - 1][1]
            lus[m.debut + (signe - m.place) // m.taille] = ceux_la
    doubles = [m.start() for m in _SUR_DEUX.finditer(corps)]
    sortie, debut = [], 0
    for marque in _FIN_DE_PARAGRAPHE.finditer(corps):
        ceux_la = lus.get(marque.start() + bisect_right(doubles, marque.start()))
        if ceux_la is not None and marque[0] not in (RANGEE, SOUS_RANGEE):
            liste = ceux_la.get(LISTE)
            numero = numeros.suivant(None if liste is None else str(liste), ceux_la.get(NIVEAU), str(ceux_la.get(STYLE, 0)))
            ecrit = corps[debut:marque.start()].translate(_SIGNES).strip()
            if numero and (ecrit or numero != "-" and marque[0] not in "\r\x0c"):
                sortie.append((debut, f"{numero} "))
        debut = marque.end()
    return sortie


def _avec_ses_numeros(corps: str, numeros: List[Tuple[int, str]]) -> str:
    places = [0, *(place for place, _ in numeros), len(corps)]
    return "".join(part for debut, fin, (_, numero) in zip(places, places[1:], [*numeros, (0, "")]) for part in (corps[debut:fin], numero))


class _Morceau(NamedTuple):
    debut: int                      # en caractères
    fin: int
    place: int                      # en octets
    taille: int                     # d'un caractère


def _recolle(texte: bytes, morceaux: List[_Morceau]) -> bytes:
    """Les caractères du document, dans l'ordre, sur deux octets : les places se comptent ainsi."""
    parts = (texte[m.place:m.place + m.taille * (m.fin - m.debut)] for m in morceaux)
    return b"".join(part if m.taille == 2 else part.decode("cp1252", "replace").encode("utf-16-le") for m, part in zip(morceaux, parts))


def _morceaux(texte: bytes, clx: bytes) -> List[_Morceau]:
    i = 0
    while clx[i] == 1:                                      # des mises en forme, avant la table des morceaux
        i += 3 + unpack_from("<H", clx, i + 1)[0]
    if clx[i] != 2:
        raise DocIllisible("table des morceaux introuvable")
    n = (unpack_from("<I", clx, i + 1)[0] - 4) // 12
    bornes = _bornes(clx, i + 5, n)
    if bornes[-1] > len(texte):
        raise DocIllisible("plus de texte annoncé que d'octets")
    places = (unpack_from("<I", clx, i + 5 + 4 * (n + 1) + 8 * k + 2)[0] for k in range(n))
    return [_Morceau(debut, fin, (place ^ _HUIT_BITS) // 2, 1) if place & _HUIT_BITS else _Morceau(debut, fin, place, 2)
            for debut, fin, place in zip(bornes, bornes[1:], places)]


def _en_rangees(texte: str) -> str:
    """Sans les mises en forme (abîmées), deux fins de cellule de suite finissent une rangée. La longueur ne change pas : les ancres comptent."""
    return texte if RANGEE in texte else re.sub("\x07{2,}", lambda fins: fins[0][1:] + RANGEE, texte)


def _avec_ses_zones(corps: str, zones: str, ancres: bytes, places: bytes, numeros: List[Tuple[int, str]]) -> str:
    """Chaque zone de texte après la ligne où elle est ancrée ; à la fin, celles dont l'ancre manque. Les numéros écrits décalent les ancres."""
    corps = _avec_ses_numeros(corps, numeros)
    debuts, ajoutes = [place for place, _ in numeros], [0, *accumulate(len(numero) for _, numero in numeros)]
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
        ancre += ajoutes[bisect_right(debuts, ancre)]
        if ancre >= vu:                                     # sinon, une autre zone de la même ligne : à sa suite
            ligne = _FIN_DE_LIGNE.search(corps, ancre)
            if ligne is None:
                break
            morceaux.append(corps[vu:ligne.end()])
            vu = ligne.end()
        morceaux += [contenus.pop(forme), "\r"]
    return "".join([*morceaux, corps[vu:], *(f"\r{contenu}" for contenu in contenus.values())])


def _sans_champs(texte: str) -> str:
    for _ in range(_CHAMPS_IMBRIQUES):
        if "\x13" not in texte:
            break
        texte = _CHAMP.sub(lambda m: m[1] or "", texte)
    return texte


def en_lignes(texte: str) -> str:
    """Un corps où les fins de paragraphe, de cellule et de rangée sont marquées (celui d'un .doc, ou d'un .rtf : `lecture_rtf.py`)."""
    lignes: List[str] = []
    for ligne in re.split(_LIGNES, _sans_champs(texte).translate(_SIGNES)):
        *avec, reste = ligne.split(SOUS_RANGEE)
        dehors, dedans = [], []
        for partie in avec:                                 # la cellule jusqu'au tableau imbriqué, puis la rangée de celui-ci
            coupe = max(partie.rfind(CELLULE), partie.rfind(PARAGRAPHE)) + 1
            dehors.append(partie[:coupe])
            dedans.append(partie[coupe:])
        lignes += rangee(_cellules("".join(dehors) + reste, CELLULE))
        for sous_rangee in dedans:
            lignes += rangee(_cellules(sous_rangee, SOUS_CELLULE))
    return "\n".join(lignes)


def _cellules(ligne: str, separateur: str) -> List[List[str]]:
    """Les cellules remplies de cette rangée, chacune par ses paragraphes ; un paragraphe hors tableau est une rangée d'une cellule."""
    cellules = ([p.strip(" \t") for p in re.split("[\x0b\x18\x1a\x1c]", cellule)] for cellule in ligne.split(separateur))
    return [paragraphes for cellule in cellules if (paragraphes := [p for p in cellule if p])]
