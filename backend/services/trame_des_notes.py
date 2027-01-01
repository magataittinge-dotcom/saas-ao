"""La trame que le règlement écrit sous les sous-critères qu'il note : « MOYENS HUMAINS », puis, une ligne chacun et sans puce,
« Organigramme », « Conducteur de travaux identifié ». Ces lignes sont ce que le mémoire doit dire sous ce titre.

Lue seulement si le texte donne les titres notés dans l'ordre, l'un après l'autre, avec des lignes courtes dessous : un tableau de
notation, qui n'a que des points entre ses titres, ou un règlement qui les commente en phrases, n'est pas une trame. Dans le doute, rien.
Module pur, sans IA."""
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import NamedTuple

from services.limite_pages import fixe_une_longueur
from services.listes_texte import Ligne, Texte, pied_de_page, suit
from services.memoire_criteres import _mots, _racines

_MIN_TITRES = 3
_RETROUVES, _DE_LA_LIGNE = 0.75, 0.6        # la part des mots du titre que porte la ligne, et la part des siens qui en sont
_LONG_TITRE, _LONG_POINT = 120, 160
_ECART = 40                                 # lignes entre deux titres qui se suivent
_MAX_LIGNES = 20_000
_LETTRES = re.compile(r"[a-z]{2}")
_PHRASE = re.compile(r"(?:il|elle|ils|elles|les? (?:candidat|memoire|offre|corps|entreprise|soumissionnaire)\w*|nb|nota|rappel|attention|toute?s?|en cas|ces|cette|ce)\b")
_ARTICLE = re.compile(r"\W*(?:article\b|\d{1,2}(?:\.\d{1,2})+\b|annexe\b)")


class Trame(NamedTuple):
    titres: list[str]                       # comme le règlement les écrit, dans l'ordre de ceux qu'on cherchait ; vide s'il n'y est pas
    points: list[list[str]]                 # sous chacun
    fin: dict[int, str]                     # la ligne qui limite les pages, sous le titre qu'elle suit


def _titre(ligne: Ligne, titres: Sequence[frozenset[str]]) -> int | None:
    if len(ligne.brut) > _LONG_TITRE or not (mots := _racines(ligne.brut)):
        return None
    portes = [len(mots & racines) for racines in titres]
    k = max(range(len(titres)), key=lambda i: (portes[i] / max(1, len(titres[i])), portes[i]))
    return k if portes[k] and portes[k] >= _RETROUVES * len(titres[k]) and portes[k] >= _DE_LA_LIGNE * len(mots) else None


def _abrege(ligne: Ligne, titre: frozenset[str], nom: str) -> bool:
    """« Réduction des émissions de gaz à effet de serre », que l'analyse nomme « Réduction des émissions de GES » : le même début."""
    siens, dits = _mots(nom), _mots(ligne.brut)
    return len(siens) >= 2 and siens[:2] == dits[:2] and 2 * len(titre & frozenset(dits)) >= len(titre)


def _suites(trouves: list[tuple[int, int]]) -> list[list[tuple[int, int]]]:
    """Les passages où les titres se suivent dans l'ordre : (rang de la ligne, rang du titre)."""
    suites: list[list[tuple[int, int]]] = []
    for ligne, k in trouves:
        if suites and k > suites[-1][-1][1] and ligne - suites[-1][-1][0] <= _ECART:
            suites[-1].append((ligne, k))
        else:
            suites.append([(ligne, k)])
    return suites


def _completee(suite: list[tuple[int, int]], lignes: list[Ligne], titres: Sequence[frozenset[str]], noms: Sequence[str]) -> list[tuple[int, int]]:
    """Avec les titres que l'analyse a abrégés, cherchés entre ceux qui les entourent."""
    complete = suite[:1]
    for i, k in suite[1:]:
        for absent in range(complete[-1][1] + 1, k):
            if trouve := next((j for j in range(complete[-1][0] + 1, i) if _abrege(lignes[j], titres[absent], noms[absent])), None):
                complete.append((trouve, absent))
        complete.append((i, k))
    return complete


def _dessous(t: Texte, lignes: list[Ligne]) -> tuple[list[str], str]:
    """(les points écrits sous un titre, la ligne qui limite ses pages). Le premier qui n'en est pas un arrête la liste."""
    points: list[str] = []
    fermee = False
    for rang, ligne in enumerate(lignes):
        if fixe_une_longueur(ligne.brut):
            return points, ligne.brut.strip()
        if fermee or not _LETTRES.search(ligne.plie) or t.revient(ligne):
            continue
        if points and suit(points[-1], ligne.brut, pleine=False):
            points[-1] += " " + ligne.brut.strip()
        elif _PHRASE.match(ligne.plie) or _ARTICLE.match(ligne.plie):
            fermee = True
        elif not (ligne.brut.rstrip().endswith(":") and rang == len(lignes) - 1):        # « ENVIRONNEMENT : », au-dessus du titre suivant
            points.append(ligne.brut.strip())
    return points, ""


def lire(noms: Sequence[str], texte: str) -> Trame | None:
    """Les lignes que ``texte`` écrit sous chacun des titres ``noms``, ou None s'il n'en fait pas une trame."""
    titres = [_racines(nom.partition("(")[0]) or _racines(nom) for nom in noms]
    if len(titres) < _MIN_TITRES:
        return None
    t = Texte(texte)
    lignes = [l for l in t.lignes(0, _MAX_LIGNES) if l.brut.strip() and not pied_de_page(l)]
    trouves = [(i, k) for i, l in enumerate(lignes) if (k := _titre(l, titres)) is not None]
    for suite in sorted(_suites(trouves), key=len, reverse=True):
        if len(suite) < max(_MIN_TITRES, _RETROUVES * len(titres)):
            return None
        suite = _completee(suite, lignes, titres, noms)
        points: list[list[str]] = [[] for _ in titres]
        fin: dict[int, str] = {}
        ecrits = {k: lignes[i].brut.strip() for i, k in suite}
        for (i, k), (j, _) in zip(suite, [*suite[1:], (min(len(lignes), suite[-1][0] + _ECART), 0)]):
            points[k], borne = _dessous(t, lignes[i + 1:j])
            if borne:
                fin[k] = borne
        tous = [p for sous in points for p in sous]
        if sum(bool(sous) for sous in points) >= _RETROUVES * len(suite) and 4 * sum(len(p) > _LONG_POINT or p.endswith(".") for p in tous) <= len(tous):
            return Trame([ecrits.get(k, "") for k in range(len(titres))], points, fin)
    return None
