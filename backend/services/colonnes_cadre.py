"""La colonne où l'entreprise répond, quand l'acheteur l'a laissée étroite dans son tableau.

« Article | Critères | Points développés par le candidat | Points » : dix centimètres pour une réponse de plusieurs pages, à côté de colonnes
presque vides, et un mémoire de quarante pages presque blanches. Les voisines cèdent ce que leur texte n'emploie pas, comme quand on tire le
bord d'une colonne à la souris : aucun mot de l'acheteur ne change, ni la largeur du tableau. Une grille qui ne se lit pas reste telle quelle."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any, NamedTuple, Optional

from docx.oxml.ns import qn
from docx.shared import Twips
from docx.text.paragraph import Paragraph

from services.visuels.texte import largeur

_TR, _TC, _P = qn("w:tr"), qn("w:tc"), qn("w:p")
_DESSINE = tuple(qn(f"w:{nom}") for nom in ("drawing", "pict", "object", "tbl"))
_ETROITE = 0.5                  # part du tableau en deçà de laquelle la réponse manque de place
_GARDE = 0.55                   # de sa largeur, ce qu'une voisine garde au moins : ses consignes ne deviennent pas une colonne de mots seuls
_PETITE = 1_400                 # vingtièmes de point : une colonne de numéros ou de points
_MARGES = 260                   # des deux côtés d'une case, filets compris
_RETRAIT = 720                  # celui d'un titre numéroté, que son style ne dit pas toujours
_SURETE = 1.12                  # une police plus large qu'Arial
_GAIN = 0.15                    # en deçà, le bord ne se tire pas
_CORPS = 11.0


def cellules(tr) -> list:
    return [tc for tc in tr.iter(_TC) if next(a for a in tc.iterancestors() if a.tag == _TR) is tr]


def entier(el, attribut: str = "w:w") -> int:
    valeur = "" if el is None else el.get(qn(attribut), "")
    return int(valeur) if valeur.isdecimal() and len(valeur) < 7 else 0


def colonnes(tableau) -> list[int]:
    return [entier(col) for col in tableau.findall(f"{qn('w:tblGrid')}/{qn('w:gridCol')}")]


class _Case(NamedTuple):
    tc: Any
    rang: int
    etendue: int


def donner_de_la_place(document, tableau, reponse, au_plus: int) -> None:
    """Élargit la colonne de la case ``reponse``, jusqu'à ``au_plus`` (vingtièmes de point)."""
    grille, cases = colonnes(tableau), _cases(tableau)
    sienne = next((c for c in cases or () if c.tc is reponse), None)
    if sienne is None or sienne.etendue != 1 or not all(grille) or grille[sienne.rang] >= _ETROITE * sum(grille):
        return
    cedes = [0 if rang == sienne.rang or large <= _PETITE else max(0, large - max(round(_GARDE * large), _employee(document, cases, rang, large)))
             for rang, large in enumerate(grille)]
    gain = min(sum(cedes), au_plus - grille[sienne.rang])
    if gain < _GAIN * grille[sienne.rang]:
        return
    part = gain / sum(cedes)
    neuves = [large - int(cede * part) for large, cede in zip(grille, cedes)]
    neuves[sienne.rang] += sum(grille) - sum(neuves)
    for colonne, large in zip(tableau.findall(f"{qn('w:tblGrid')}/{qn('w:gridCol')}"), neuves):
        colonne.set(qn("w:w"), str(large))
    for tc, rang, etendue in cases:
        tc.width = Twips(sum(neuves[rang:rang + etendue]))


def _cases(tableau) -> Optional[list[_Case]]:
    """Chaque case et sa colonne. None : une rangée ne suit pas la grille."""
    n, cases = len(colonnes(tableau)), []
    for tr in tableau.iter(_TR):
        if next(tr.iterancestors(qn("w:tbl"))) is not tableau:
            continue
        rang = 0
        if any(tr.find(f"{qn('w:trPr')}/{qn(f'w:{nom}')}") is not None for nom in ("gridBefore", "gridAfter")):
            return None
        for tc in cellules(tr):
            etendue = entier(tc.find(f"{qn('w:tcPr')}/{qn('w:gridSpan')}"), "w:val") or 1
            cases.append(_Case(tc, rang, etendue))
            rang += etendue
        if rang != n:
            return None
    return cases


def _employee(document, cases: list[_Case], rang: int, large: int) -> int:
    """La largeur dont le texte de cette colonne a besoin : son plus long mot. Un dessin ou un tableau la veulent tout entière."""
    besoin = 0
    for tc, debut, etendue in cases:
        if debut != rang or etendue != 1:
            continue
        if next(tc.iter(*_DESSINE), None) is not None:
            return large
        besoin = max([besoin, *(_du_mot_le_plus_long(Paragraph(p, document)) for p in tc.iter(_P))])
    return besoin


def _du_mot_le_plus_long(paragraphe: Paragraph) -> int:
    styles, large = list(_styles(paragraphe)), 0.0

    def dit(run, nom: str) -> Any:
        return next((v for police in (run.font, *(s.font for s in styles)) if (v := getattr(police, nom)) is not None), None)

    for run in paragraphe.runs:
        corps = dit(run, "size")
        texte = run.text.upper() if dit(run, "all_caps") else run.text
        large = max([large, *(largeur(mot, corps.pt if corps else _CORPS, bool(dit(run, "bold")), "Arial") for mot in texte.split())])
    if not large:
        return 0
    numerote = any(el.find(f"{qn('w:pPr')}/{qn('w:numPr')}") is not None for el in (paragraphe._p, *(s.element for s in styles)))
    retrait = paragraphe.paragraph_format.left_indent
    return round(large * 20 * _SURETE) + _MARGES + max(_RETRAIT if numerote else 0, retrait.twips if retrait else 0)


def _styles(paragraphe: Paragraph) -> Iterator[Any]:
    style, vus = paragraphe.style, 0
    while style is not None and vus < 12:                       # un style mal écrit se donne pour parent
        yield style
        style, vus = style.base_style, vus + 1
