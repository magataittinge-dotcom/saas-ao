"""Le texte d'un .odt (LibreOffice, OpenOffice), lu dans son content.xml bloc par bloc : la mémoire reste celle d'un tableau.

Même forme que le texte d'un .docx (`document_processor.texte_docx`) : un paragraphe par ligne, une ligne de tableau par ligne, ses
cellules séparées par une tabulation, un tableau imbriqué ou une zone de texte après la ligne qui les porte."""
import re
from typing import Iterator, List

_BUREAU, _TEXTE, _TABLE, _DESSIN = (f"{{urn:oasis:names:tc:opendocument:xmlns:{nom}:1.0}}" for nom in ("office", "text", "table", "drawing"))
_TABLEAU, _RANGEE, _CELLULE, _ELEMENT = _TABLE + "table", _TABLE + "table-row", _TABLE + "table-cell", _TEXTE + "list-item"
_CELLULE_COUVERTE = _TABLE + "covered-table-cell"               # par une fusion
_BLOCS = frozenset({_TEXTE + "p", _TEXTE + "h", _TABLEAU})
# Ce qui ne s'affiche pas dans le corps : notes, commentaires, et ce que le suivi des modifications a supprimé, rangé en tête du fichier
_HORS_DU_CORPS = frozenset({_TEXTE + "note", _BUREAU + "annotation", _TEXTE + "tracked-changes", _BUREAU + "forms", _TEXTE + "script"})
_ESPACES, _TABULATION, _SAUT = _TEXTE + "s", _TEXTE + "tab", _TEXTE + "line-break"
_ESPACES_MAX = 20
_BLANCS = re.compile(r"[ \t\r\n]+")


def lignes_odt(flux) -> Iterator[str]:
    """Les lignes de ce content.xml ; lève s'il n'en est pas un (abîmé, protégé par un mot de passe)."""
    for bloc in blocs_odt(flux):
        yield from _lignes(bloc)


def blocs_odt(flux) -> Iterator:
    """Chaque paragraphe et chaque tableau du corps, à lire avant de demander le suivant : il est libéré ensuite."""
    from lxml import etree

    for _evenement, bloc in etree.iterparse(flux, events=("end",), tag=(*_BLOCS, _ELEMENT), resolve_entities=False, no_network=True, load_dtd=False):
        if any(porteur.tag in _BLOCS or porteur.tag in _HORS_DU_CORPS for porteur in bloc.iterancestors()):
            continue                        # lu avec ce qui le porte, ou jamais affiché
        if bloc.tag in _BLOCS:
            yield bloc
        bloc.clear()                        # lu : libéré, avec ce qui le précède
        while bloc.getprevious() is not None:
            del bloc.getparent()[0]


def rangee(cellules: List[List[str]]) -> Iterator[str]:
    """La ligne d'une rangée de tableau, chaque cellule donnée par ses paragraphes ; une seule cellule, un encadré, garde les siens."""
    if len(cellules) == 1:
        yield from cellules[0]
    elif cellules:
        yield "\t".join(" ".join(paragraphes).replace("\t", " ").replace("\n", " ") for paragraphes in cellules)


def _lignes(element) -> Iterator[str]:
    """Les lignes d'un paragraphe, d'un tableau, ou de ce que porte une forme."""
    if element.tag == _TABLEAU:
        yield from _lignes_tableau(element)
    elif element.tag in _BLOCS:
        texte, formes = _paragraphe(element)
        if texte:
            yield texte
        for forme in formes:
            yield from _lignes(forme)
    else:
        for bloc in _blocs(element):
            yield from _lignes(bloc)


def _blocs(conteneur) -> Iterator:
    """Les paragraphes et les tableaux d'une cellule ou d'une forme, à travers listes, sections et cadres."""
    for enfant in conteneur:
        if enfant.tag in _BLOCS:
            yield enfant
        elif isinstance(enfant.tag, str) and enfant.tag not in _HORS_DU_CORPS:
            yield from _blocs(enfant)


def rangees_odt(tableau) -> Iterator:
    for enfant in tableau:
        if enfant.tag == _RANGEE:
            yield enfant
        elif isinstance(enfant.tag, str):
            yield from rangees_odt(enfant)                      # les rangées d'en-tête, ou un groupe


def _lignes_tableau(tableau) -> Iterator[str]:
    for ligne in rangees_odt(tableau):
        cellules, a_la_suite = [], []
        for cellule in ligne.iterchildren(_CELLULE):            # pas celles qu'une fusion recouvre
            paragraphes = []
            for bloc in _blocs(cellule):
                texte, portes = ("", [bloc]) if bloc.tag == _TABLEAU else _paragraphe(bloc)
                if texte:
                    paragraphes.append(texte)
                a_la_suite += portes
            if paragraphes:
                cellules.append(paragraphes)
        yield from rangee(cellules)
        for porte in a_la_suite:
            yield from _lignes(porte)


def _paragraphe(paragraphe) -> tuple:
    """(texte affiché, formes et zones de texte qu'il porte)."""
    morceaux: List[str] = []
    formes: list = []
    _parcourir(paragraphe, morceaux, formes)
    return "".join(morceaux).strip(" \t\n"), formes


def _parcourir(element, morceaux: List[str], formes: list) -> None:
    if element.text:
        morceaux.append(_BLANCS.sub(" ", element.text))
    for enfant in element:
        balise = enfant.tag
        if balise == _ESPACES:
            nombre = enfant.get(_TEXTE + "c", "1")[:4]
            morceaux.append(" " * (min(int(nombre), _ESPACES_MAX) if nombre.isdecimal() else 1))
        elif balise == _TABULATION:
            morceaux.append("\t")
        elif balise == _SAUT:
            morceaux.append("\n")
        elif isinstance(balise, str) and balise.startswith(_DESSIN):
            formes.append(enfant)
        elif isinstance(balise, str) and balise not in _HORS_DU_CORPS:
            _parcourir(enfant, morceaux, formes)
        if enfant.tail:
            morceaux.append(_BLANCS.sub(" ", enfant.tail))
