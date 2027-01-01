"""L'encadré qu'un acheteur trace avec les bordures de ses paragraphes : « Moyens humains : (note /4) [Cadre à remplir par l'entreprise] »,
puis vingt lignes vides dans le même filet.

Un texte écrit sous ce titre sortait du filet, qui se refermait au-dessus de lui et se rouvrait, vide, au-dessous. L'encadré devient un
tableau d'une colonne, aux mêmes filets : les mots de l'acheteur dans sa première case, la réponse dans la seconde. Pur."""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from itertools import groupby
from typing import Any

from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

from services.listes_texte import places_a_remplir

_P, _T, _BR = qn("w:p"), qn("w:t"), qn("w:br")
_IMAGES = tuple(qn(f"w:{nom}") for nom in ("drawing", "pict", "object", "sdt", "fldChar", "sym"))
_COTES = ("top", "left", "bottom", "right")
_VIDES = 3                      # lignes vides dans le filet qui font une place, sans un mot qui le dise
_SANS_FILET = frozenset(("nil", "none"))
_MARGE = 20                     # vingtièmes de point dans un point : `w:space` est en points


def en_cases(corps, largeur: Callable[[Any], int]) -> None:
    """``largeur`` : celle du texte à l'endroit d'un paragraphe, en vingtièmes de point."""
    for filet, suite in [(filet, list(suite)) for filet, suite in groupby(corps, _filet)]:
        if filet:
            _encadre(suite, largeur)


def _filet(el) -> bytes:
    """Les quatre bordures de ce paragraphe ; rien s'il en manque une : un trait sous un titre n'encadre pas."""
    bords = el.find(f"{qn('w:pPr')}/{qn('w:pBdr')}") if el.tag == _P else None
    if bords is None or el.find(f"{qn('w:pPr')}/{qn('w:sectPr')}") is not None:
        return b""
    cotes = [bords.find(qn(f"w:{cote}")) for cote in _COTES]
    return etree.tostring(bords) if all(c is not None and c.get(qn("w:val")) not in _SANS_FILET for c in cotes) else b""


def _encadre(suite: list, largeur: Callable[[Any], int]) -> None:
    dernier = max((k for k, p in enumerate(suite) if _montre(p)), default=-1)
    mots, dessous = suite[:dernier + 1], suite[dernier + 1:]
    sauts = [p for p in dessous if any(br.get(qn("w:type")) in ("page", "column") for br in p.iter(_BR))]
    vides = [p for p in dessous if p not in sauts]
    place = next((p for p in mots if _sa_place(p)), None)
    if place is None and len(vides) < _VIDES:
        return
    cote = largeur(suite[0])
    tableau = _tableau(suite[0], cote)
    suite[0].addprevious(tableau)
    for voisin, ecarter in ((tableau.getprevious(), tableau.addprevious), (suite[-1].getnext(), suite[-1].addnext)):
        if voisin is not None and voisin.tag == tableau.tag:
            ecarter(OxmlElement("w:p"))                          # Word réunirait les deux tableaux
    if place is not None:
        vides.insert(0, _detacher(place))
        mots = [p for p in mots if p is not place or _montre(p)]
        if place not in mots:
            place.getparent().remove(place)
    for p in sauts:                                              # dans une case, il ne tournerait rien : il reste sous l'encadré
        _sans_filet(p)
    for case in filter(None, (mots, vides)):
        rangee, cellule, pr, large = (OxmlElement(f"w:{nom}") for nom in ("tr", "tc", "tcPr", "tcW"))
        large.set(qn("w:w"), str(cote))
        large.set(qn("w:type"), "dxa")
        pr.append(large)
        cellule.append(pr)
        for p in case:
            _sans_filet(p)
            cellule.append(p)
        rangee.append(cellule)
        tableau.append(rangee)


def _montre(p) -> bool:
    """Autre chose que des blancs : un mot, une image."""
    return bool(_texte(p).strip()) or next(p.iter(*_IMAGES), None) is not None


def _sans_filet(p) -> None:
    if (bords := p.find(f"{qn('w:pPr')}/{qn('w:pBdr')}")) is not None:
        bords.getparent().remove(bords)


def _texte(p) -> str:
    return "".join(t.text or "" for t in p.iter(_T))


def _sa_place(p) -> tuple[int, int] | None:
    """« [Cadre à remplir par l'entreprise] », au bout de ce paragraphe ; pas « Nom : [À compléter] », un champ."""
    texte = _texte(p)
    debut, fin = (places_a_remplir(texte) or [(0, 0)])[-1]
    return (debut, fin) if fin and not texte[fin:].strip() and not texte[:debut].rstrip().endswith(":") else None


def _detacher(p):
    """Le paragraphe de l'encadré qui dit sa place, seul ; `p` garde le reste, sans le tiret ni le retour à la ligne qui l'annonçaient."""
    debut, _ = _sa_place(p) or (0, 0)
    seul, place = deepcopy(p), 0
    for el, copie in list(zip(p.iter(_T, _BR), seul.iter(_T, _BR))):
        if el.tag == _T:
            ecrit = el.text or ""
            ici = max(debut - place, 0)
            el.text, copie.text = ecrit[:ici], ecrit[ici:]
            place += len(ecrit)
        elif place <= debut:
            copie.getparent().remove(copie)
    for el in reversed(list(p.iter(_T, _BR))):
        if el.tag == _T:
            el.text = (el.text or "").rstrip(" \u00a0–—-")
            if el.text:
                break
        else:
            el.getparent().remove(el)
    return seul


def _tableau(modele, cote: int):
    """Une colonne de cette largeur, aux filets de ce paragraphe."""
    bords = modele.find(f"{qn('w:pPr')}/{qn('w:pBdr')}")
    tableau, pr, large, filets, fixe, marges, grille, colonne = (
        OxmlElement(f"w:{nom}") for nom in ("tbl", "tblPr", "tblW", "tblBorders", "tblLayout", "tblCellMar", "tblGrid", "gridCol"))
    large.set(qn("w:w"), str(cote))
    large.set(qn("w:type"), "dxa")
    fixe.set(qn("w:type"), "fixed")
    for nom in _COTES:
        modele_du_cote = bords.find(qn(f"w:{nom}"))
        filet = OxmlElement(f"w:{nom}")
        for attribut in ("val", "sz", "color"):
            if (valeur := modele_du_cote.get(qn(f"w:{attribut}"))) is not None:
                filet.set(qn(f"w:{attribut}"), valeur)
        filet.set(qn("w:space"), "0")
        filets.append(filet)
        if nom in ("left", "right"):
            marge = OxmlElement(f"w:{nom}")
            espace = modele_du_cote.get(qn("w:space")) or ""
            marge.set(qn("w:w"), str(max(int(espace) if espace.isdecimal() else 0, 4) * _MARGE))
            marge.set(qn("w:type"), "dxa")
            marges.append(marge)
    colonne.set(qn("w:w"), str(cote))
    grille.append(colonne)
    pr.extend((large, filets, fixe, marges))
    tableau.extend((pr, grille))
    return tableau
