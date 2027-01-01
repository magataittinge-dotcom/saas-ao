"""Les cases à cocher d'un PDF, rendues au texte : « ☒ Il n'est pas prévu de visite », « ☐ Il est prévu des visites ».

Word enregistre ses cases de formulaire en PDF comme un carré et deux traits en croix : le texte de la page garde les deux phrases et perd la
coche. Une trame de règlement se lisait alors à l'envers, visite obligatoire et tranches comprises. D'autres cases sont des lettres d'une
police de symboles (« Wingdings »), que le texte rend par un signe sans nom ; un Word en porte aussi (``glyphe``).

Ici, la géométrie seule : quels carrés sont des cases, lesquelles sont cochées, devant quel caractère elles se posent. Une case vide ne se
marque que sur une page où une autre est cochée : ailleurs, un petit carré est une puce ou le symbole d'un plan. Module pur."""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import NamedTuple, Optional

COCHEE, VIDE = "☒ ", "☐ "

_COTE_MIN, _COTE_MAX, _PRESQUE = 6.0, 17.0, 2.0         # points : de la case d'une ligne de 8 à celle d'une ligne de 14
_DANS = 1.5                                              # une croix déborde d'un trait
_PART = 0.45                                             # de la case : en dessous, une poussière
_A_COTE = 24.0                                           # entre la case et son texte
_CASES_MAX = 200                                         # au-delà : un plan, une légende
_COCHES = frozenset("xX×✓✔✕✖✗✘")
_DEJA_COCHEES, _CARRES = frozenset("☒☑"), frozenset("❑❒□◻▢")
_DE_SYMBOLES = re.compile("[\uf000-\uf0ff❑❒□◻▢]")
_BLANCS = re.compile(r"(?<=[☒☐])[ \t\u00a0]{2,}")

# Les lettres qui dessinent une case dans les polices de symboles de Windows (le texte les rend dans la zone privée d'Unicode, U+F0xx).
_WINGDINGS = {0x6F: VIDE, 0x71: VIDE, 0x72: VIDE, 0xA8: VIDE, 0x78: COCHEE, 0xFD: COCHEE, 0xFE: COCHEE}
_WINGDINGS_2 = {0xA3: VIDE, 0x52: COCHEE, 0x53: COCHEE, 0x54: COCHEE}


class Trace(NamedTuple):
    """Une forme dessinée, origine en bas à gauche ; `carre` : un cadre fermé à quatre côtés, tracé et non rempli."""
    gauche: float
    bas: float
    droite: float
    haut: float
    carre: bool


class Lettre(NamedTuple):
    indice: int
    gauche: float
    bas: float
    droite: float
    haut: float
    signe: str


class Marques(NamedTuple):
    """Ce qui s'écrit devant un caractère, ce qui s'écrit après, et ceux que la marque remplace (leurs indices)."""
    devant: dict[int, str]
    apres: dict[int, str]
    remplaces: frozenset[int]


AUCUNE = Marques({}, {}, frozenset())


def porte_des_symboles(texte: str) -> bool:
    return bool(_DE_SYMBOLES.search(texte))


def glyphe(code: int, police: Callable[[], str]) -> Optional[str]:
    """La case que dessine ce caractère, s'il vient d'une police de symboles ou s'il en est une (« ❑ »)."""
    if not 0xF000 <= code <= 0xF0FF:
        return VIDE if chr(code) in _CARRES else None
    lettre = code - 0xF000
    if lettre not in _WINGDINGS and lettre not in _WINGDINGS_2:
        return None
    nom = police().replace(" ", "").replace("-", "").lower()
    if "wingdings2" in nom:
        return _WINGDINGS_2.get(lettre)
    return _WINGDINGS.get(lettre) if "wingdings" in nom and "wingdings3" not in nom else None


def possible(largeur: float, hauteur: float) -> bool:
    """Une case, ou ce qui la coche : assez petit pour l'un ou l'autre."""
    return largeur <= _COTE_MAX + 2 * _DANS and hauteur <= _COTE_MAX + 2 * _DANS and max(largeur, hauteur) >= _COTE_MIN * _PART


def marques(traces: list[Trace], lettres: Iterable[Lettre], glyphes: dict[int, str]) -> Marques:
    """Chaque case devant le texte qui la suit sur sa ligne ; après celui qui la précède quand elle ferme la ligne (« oui ☒ non ☐ »).
    Rien sur une page où rien n'est coché."""
    lettres = list(lettres)
    cases = _cases(traces)
    if len(cases) + len(glyphes) > _CASES_MAX:
        return AUCUNE
    devant, apres, remplaces = dict(glyphes), {}, set(glyphes)
    for case in cases:
        dedans = [x for x in lettres if _centre_dans(x, case)]
        if any(x.signe not in _COCHES for x in dedans):              # une lettre encadrée, un numéro dans sa bulle
            continue
        marque = COCHEE if dedans or any(_la_coche(t, case) for t in traces) else VIDE
        suivant, precedent = _a_cote(case, [x for x in lettres if x not in dedans], cases)
        if suivant:
            devant[suivant.indice] = marque + devant.get(suivant.indice, "")
        elif precedent:
            apres[precedent.indice] = f" {marque}"
        else:
            continue
        remplaces |= {x.indice for x in dedans}
    coche = any(COCHEE in dite for dite in (*devant.values(), *apres.values())) or any(x.signe in _DEJA_COCHEES for x in lettres)
    return Marques(devant, apres, frozenset(remplaces)) if coche else AUCUNE


def serrer(texte: str) -> str:
    """« ☒   Il est prévu » : un seul blanc après la case, quel que soit celui du fichier."""
    return _BLANCS.sub(" ", texte)


def _cases(traces: list[Trace]) -> list[Trace]:
    """Chaque carré une fois : Word le trace parfois deux fois, au même endroit."""
    cases: list[Trace] = []
    for t in traces:
        l, h = t.droite - t.gauche, t.haut - t.bas
        if (t.carre and _COTE_MIN <= l <= _COTE_MAX and _COTE_MIN <= h <= _COTE_MAX and abs(l - h) <= _PRESQUE
                and not any(abs(t.gauche - c.gauche) + abs(t.bas - c.bas) < 2 * _DANS for c in cases)):
            cases.append(t)
            if len(cases) > _CASES_MAX:
                break
    return cases


def _la_coche(t: Trace, case: Trace) -> bool:
    cote = case.droite - case.gauche
    return (not t.carre and t.gauche >= case.gauche - _DANS and t.droite <= case.droite + _DANS and t.bas >= case.bas - _DANS and t.haut <= case.haut + _DANS
            and t.droite - t.gauche >= _PART * cote and t.haut - t.bas >= _PART * cote)


def _centre_dans(x: Lettre, case: Trace) -> bool:
    return case.gauche <= (x.gauche + x.droite) / 2 <= case.droite and case.bas <= (x.bas + x.haut) / 2 <= case.haut


def _a_cote(case: Trace, lettres: list[Lettre], cases: list[Trace]) -> tuple[Optional[Lettre], Optional[Lettre]]:
    """Le caractère qui suit la case sur sa ligne, avant la case d'après ; celui qui la précède, après la case d'avant."""
    milieu, debut, fin = (case.bas + case.haut) / 2, case.gauche - _A_COTE, case.droite + _A_COTE
    for autre in cases:
        if autre is not case and autre.bas < milieu < autre.haut:
            debut, fin = (debut, min(fin, autre.gauche)) if autre.gauche >= case.droite - _DANS else (max(debut, autre.droite), fin)
    ligne = [x for x in lettres if x.bas < milieu < x.haut]
    return (min((x for x in ligne if case.droite - _DANS <= x.gauche < fin), key=lambda x: x.gauche, default=None),
            max((x for x in ligne if debut < x.droite <= case.gauche + _DANS), key=lambda x: x.droite, default=None))
