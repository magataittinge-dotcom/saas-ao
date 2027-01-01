"""Les tableaux d'un Word (.docx, .doc, .odt, .rtf), chaque cellule à sa place, vide comprise.

Le texte d'une pièce (`document_processor.texte_word`) saute les cellules vides : assez pour lire un règlement, pas pour voir qu'un prix
n'est pas écrit. À appeler dans le processus de lecture (`extraction_processus.tableaux_du_fichier`) : le fichier vient d'un client."""
import zipfile
from itertools import islice
from typing import Iterator, List, Optional, Union

from services import document_processor as docx
from services import lecture_odt as odt
from services.garde_archives import controler_archive_office
from services.lecture_doc import rangees_doc
from services.lecture_rtf import est_un_rtf, rangees_rtf
from services.ole2 import SIGNATURE as SIGNATURE_OLE2

Rangee = List[Optional[str]]                # une cellule vide, ou couverte par une fusion : None
Bloc = Union[str, List[Rangee]]             # un paragraphe, ou un tableau

_COLONNES = 64                              # par rangée
_BLOCS, _RANGEES = 20_000, 20_000           # rendus au plus, tous tableaux compris : un fichier hostile en aurait des millions
_CARACTERES = 500                           # d'un paragraphe ou d'une cellule : une désignation, un prix, le titre d'un lot


def blocs(chemin: str) -> List[Bloc]:
    """Dans l'ordre du document. Lève si le fichier ne se lit pas."""
    lus: List[Bloc] = []
    rangees = 0
    for bloc in islice(_blocs(chemin), _BLOCS):
        if isinstance(bloc, str):
            lus.append(bloc[:_CARACTERES])
            continue
        bloc = [[(cellule or "").strip()[:_CARACTERES] or None for cellule in rangee[:_COLONNES]] for rangee in bloc[:_RANGEES - rangees]]
        rangees += len(bloc)
        lus.append(bloc)
    return lus


def _blocs(chemin: str) -> Iterator[Bloc]:
    with open(chemin, "rb") as f:
        if (tete := f.read(8)) == SIGNATURE_OLE2 or est_un_rtf(tete):
            f.seek(0)
            yield from _en_tableaux((rangees_rtf if est_un_rtf(tete) else rangees_doc)(f.read()))
            return
    controler_archive_office(chemin)
    with zipfile.ZipFile(chemin) as archive:
        if "content.xml" in archive.namelist():
            with archive.open("content.xml") as flux:
                for bloc in odt.blocs_odt(flux):
                    yield from _de_l_odt(bloc)
            return
    for bloc, numeros in docx.corps_docx(chemin):
        yield from _du_docx(bloc, numeros)


def _en_tableaux(lignes: Iterator[Union[str, List[str]]]) -> Iterator[Bloc]:
    tableau: List[Rangee] = []
    for ligne in lignes:
        if isinstance(ligne, list):
            tableau.append(ligne)
            continue
        if tableau:
            yield tableau
            tableau = []
        if ligne:
            yield ligne
    if tableau:
        yield tableau


# ─── .docx ────────────────────────────────────────────────────────────────────────

def _du_docx(bloc, numeros) -> Iterator[Bloc]:
    if bloc.tag == docx._PARAGRAPHE:
        if texte := _texte_docx(bloc, numeros):
            yield texte
    elif bloc.tag == docx._TABLEAU:
        dedans: list = []
        yield [_rangee_docx(ligne, numeros, dedans) for ligne in docx._contenu(bloc) if ligne.tag == docx._LIGNE]
        for tableau in dedans:
            yield from _du_docx(tableau, numeros)
    else:
        porte = bloc.find(docx._CONTENU_CONTROLE) if bloc.tag == docx._CONTROLE else bloc
        for enfant in docx._contenu(porte) if porte is not None else ():
            if enfant.tag in (docx._PARAGRAPHE, docx._TABLEAU):
                yield from _du_docx(enfant, numeros)


def _texte_docx(paragraphe, numeros) -> str:
    numero, texte, _zones = docx._paragraphe(paragraphe, numeros)
    return f"{numero} {texte.strip()}".strip() if texte.strip() else ""


def _rangee_docx(ligne, numeros, dedans: list) -> Rangee:
    """`dedans` reçoit les tableaux que ses cellules portent."""
    cellules: Rangee = [None] * _entier(ligne.find(f"{docx._W}trPr/{docx._W}gridBefore"), 0)
    for cellule in docx._contenu(ligne):
        if cellule.tag != docx._CELLULE:
            continue
        portes = list(docx._contenu(cellule))
        textes = [] if docx._suite_de_fusion(cellule) else [_texte_docx(p, numeros) for p in portes if p.tag == docx._PARAGRAPHE]
        dedans += [t for t in portes if t.tag == docx._TABLEAU]
        cellules.append(" ".join(filter(None, textes)))
        cellules += [None] * (_entier(cellule.find(f"{docx._PROPRIETES_CELLULE}/{docx._W}gridSpan"), 1) - 1)
    return cellules


def _entier(element, defaut: int) -> int:
    valeur = "" if element is None else element.get(docx._VAL, "")
    return min(int(valeur), _COLONNES) if valeur.isdecimal() and len(valeur) < 6 else defaut


# ─── .odt ─────────────────────────────────────────────────────────────────────────

def _de_l_odt(bloc) -> Iterator[Bloc]:
    if bloc.tag != odt._TABLEAU:
        if texte := odt._paragraphe(bloc)[0]:
            yield texte
        return
    dedans: list = []
    yield [_rangee_odt(rangee, dedans) for rangee in odt.rangees_odt(bloc)]
    for tableau in dedans:
        yield from _de_l_odt(tableau)


def _rangee_odt(rangee, dedans: list) -> Rangee:
    cellules: Rangee = []
    for cellule in rangee:
        if cellule.tag not in (odt._CELLULE, odt._CELLULE_COUVERTE):
            continue
        portes = list(odt._blocs(cellule)) if cellule.tag == odt._CELLULE else []
        dedans += [t for t in portes if t.tag == odt._TABLEAU]
        texte = " ".join(filter(None, (odt._paragraphe(p)[0] for p in portes if p.tag != odt._TABLEAU)))
        nombre = cellule.get(odt._TABLE + "number-columns-repeated", "1")
        cellules += [texte] * (min(int(nombre), _COLONNES) if nombre.isdecimal() and len(nombre) < 6 else 1)
    return cellules
