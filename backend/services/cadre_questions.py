"""La case où l'acheteur pose plusieurs questions, avec des lignes vides sous chacune : « - Effectifs compatibles avec les travaux », cinq lignes,
« - Encadrement de chantier », cinq lignes.

Sans place à elle, une question n'avait sa réponse qu'au bout de la case, ou le cadre ne se remplissait pas. La case devient une rangée par
question et une par place laissée, sans filet entre elles : à l'œil, rien ne change. Pur."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from copy import deepcopy
from itertools import groupby
from typing import Any

from docx.oxml import OxmlElement
from docx.oxml.ns import qn

_VIDES = 2                      # une ligne vide seule sépare deux consignes ; deux attendent une réponse


def en_rangees(tableau, vide: Callable[[Any], bool]) -> None:
    """``vide`` : ce paragraphe n'attend qu'une réponse (blancs, pointillés, « [À compléter] »)."""
    for rangee in tableau.findall(qn("w:tr")):
        cases = rangee.findall(qn("w:tc"))
        if len(cases) != 1 or rangee.find(f"{qn('w:trPr')}/{qn('w:tblHeader')}") is not None or cases[0].find(f"{qn('w:tcPr')}/{qn('w:vMerge')}") is not None:
            continue
        contenu = [el for el in cases[0] if el.tag != qn("w:tcPr")]
        if len(contenu) < 2 * (1 + _VIDES):                 # pas de quoi poser deux questions : la plupart des cases d'un cadre
            continue
        morceaux = _morceaux(contenu, vide) if all(el.tag == qn("w:p") for el in contenu) else []
        if sum(place for place, _ in morceaux) > 1:
            _separer(rangee, cases[0], [suite for _, suite in morceaux])


def _morceaux(paragraphes: Iterable, vide: Callable[[Any], bool]) -> list[tuple[bool, list]]:
    """(une place, ses paragraphes), ou (une question, les siens), dans l'ordre ; des lignes vides en tête vont à la première question."""
    morceaux: list[tuple[bool, list]] = []
    for blanche, groupe in groupby(paragraphes, vide):
        suite = list(groupe)
        place = bool(morceaux) and blanche and len(suite) >= _VIDES
        if morceaux and not place and not morceaux[-1][0]:
            morceaux[-1][1].extend(suite)
        else:
            morceaux.append((place, suite))
    return morceaux


def _separer(rangee, case, morceaux: list[list]) -> None:
    for rang, suite in enumerate(morceaux):
        nouvelle, cellule = OxmlElement("w:tr"), OxmlElement("w:tc")
        if (pr := rangee.find(qn("w:trPr"))) is not None:
            nouvelle.append(pr := deepcopy(pr))
            for hauteur in (*pr.findall(qn("w:trHeight")), *pr.findall(qn("w:cantSplit"))):          # celles de la case entière
                pr.remove(hauteur)
        pr = case.find(qn("w:tcPr"))
        cellule.append(pr := OxmlElement("w:tcPr") if pr is None else deepcopy(pr))
        for cote, touche in (("top", rang > 0), ("bottom", rang < len(morceaux) - 1)):
            if touche:
                _sans_filet(pr, cote)
        cellule.extend(suite)
        nouvelle.append(cellule)
        rangee.addprevious(nouvelle)
    rangee.getparent().remove(rangee)


def _sans_filet(pr, cote: str) -> None:
    filets = pr.find(qn("w:tcBorders"))
    if filets is None:
        pr.append(filets := OxmlElement("w:tcBorders"))         # `word_conforme.enregistrer` les range dans leur ordre
    for deja in filets.findall(qn(f"w:{cote}")):
        filets.remove(deja)
    filets.append(filet := OxmlElement(f"w:{cote}"))
    filet.set(qn("w:val"), "nil")
