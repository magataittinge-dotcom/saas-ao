"""Combien de pages fera le Word du mémoire, sans le construire ni le convertir.

La limite de l'acheteur se compare à des pages, et « tant de mots par page » se trompait de une à sept : un tableau, une liste ou un
titre prennent plus de place que leurs mots. Chaque bloc que l'export imprime (``docx_exporter.derouler``) est donc posé ici sur une
page A4, aux tailles des styles du Word et à la largeur réelle des lettres (Carlito, celle de Calibri) : mêmes lignes, mêmes pages.
``tests/test_pages_memoire.py`` compare avec le PDF de LibreOffice. Ni base, ni réseau, ni modèle ; quelques millisecondes.

Unité : le point. Hauteurs relevées dans les PDF produits : interligne de 1,15 sous chaque ligne (1 dans un tableau), l'écart entre deux
blocs est le plus grand des deux, aucun en haut d'une page que le texte a remplie.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import pairwise, zip_longest
from typing import Any, NamedTuple

from services import memoire_markdown as md
from services.docx_exporter import (
    CARTE, HAUTEUR_UTILE_CM, LARGEUR_CARTE_CM, LARGEUR_UTILE_CM, TEXTE_PT, TEXTE_TABLEAU_PT, TITRES, _largeurs_colonnes, _texte_imprime,
    derouler,
)
from services.docx_sommaire import NIVEAU_MAX
from services.visuels.texte import largeur

_CM = 72 / 2.54
_BAS = HAUTEUR_UTILE_CM * _CM + 0.05     # le bas et la droite de la page, à l'arrondi près
_LARGEUR = LARGEUR_UTILE_CM * _CM + 0.03
_RETRAIT = 18.0                 # d'un élément de liste, par niveau
_FILET = 0.5                    # épaisseur des bordures d'un tableau
_SOUS_L_IMAGE = 2.1             # une image est posée sur la ligne de base : le bas des lettres reste dessous


def _ligne(taille: float, interligne: int = 115) -> float:
    """Hauteur d'une ligne de Calibri, son interligne en pour cent, arrondie comme LibreOffice (au vingtième de point)."""
    return round(taille * 1.2207 * 20) * interligne // 100 / 20


def _dessous(taille: float) -> float:
    """L'interligne sous une ligne, compté en moins : sous la dernière d'une page, il peut en sortir."""
    return _ligne(taille, 100) - _ligne(taille)


_MORCEAUX = re.compile(r"[ \t\n]+|[^ \t\n-]*-+(?!\d)|[^ \t\n-]+-*")        # une ligne se coupe aux espaces et après un trait d'union


# Deux lettres que LibreOffice dessine d'un seul signe, plus étroit : ce qu'il gagne, en 2 048es de corps. C'est peu, mais une ligne sur
# quatre cents se coupe un mot plus loin.
_LIGATURES = {"tt": 73, "tf": 57, "ff": 55, "ft": 50, "ti": 15, "fi": 11, "fl": 11}


def _mesurer(mot: str, gras: bool) -> float:
    return largeur(mot, 1, gras) - sum(_LIGATURES.get(a + b, 0) for a, b in pairwise(mot)) / 2048


_mesurer_et_retenir = lru_cache(maxsize=20_000)(_mesurer)


def _mot(mot: str, gras: bool) -> float:
    """Largeur d'un mot, pour un corps de 1. Le vocabulaire d'un mémoire revient sans cesse : il est retenu, pas un « mot » démesuré."""
    return (_mesurer_et_retenir if len(mot) < 40 else _mesurer)(mot, gras)


def _lignes(segments: Iterable[md.Segment], taille: float, place: float, gras: bool = False) -> int:
    """Le nombre de lignes que prend ce texte, coupé entre les mots."""
    place /= taille
    lignes, x = 1, 0.0
    for segment in segments:
        epais = segment.gras or gras
        for morceau in _MORCEAUX.findall(_texte_imprime(segment.texte)):
            large = _mot(morceau, epais)
            if morceau.isspace():
                x += large if x else 0                      # une espace peut dépasser en bout de ligne
            elif x and x + large > place:
                lignes, x = lignes + 1, large
            else:
                x += large
    return lignes


@dataclass
class _Pave:
    """Ce qui se pose d'un bloc : ses rangées, qu'une page ne coupe pas, et l'écart qu'il demande avant et après lui."""
    rangees: list[float]
    avant: float = 0.0
    apres: float = 0.0
    solidaires: int = 1         # rangées gardées ensemble, en tête comme en queue : deux lignes d'un même texte
    filet: float = 0.0          # la place qu'il faut encore sous une rangée ; négative : l'interligne d'un texte, qui peut sortir de la page
    entete: bool = False        # la première rangée se répète en haut de chaque page (tableau)
    colle: bool = False         # ne quitte pas ce qui le suit (titre, « Nos engagements : »)
    a_part: bool = False        # seul sur une page en paysage ; la suite reprend sur une page neuve

    @property
    def debut(self) -> float:
        """La plus petite part qui peut rester en bas d'une page."""
        n = len(self.rangees)
        garde = n if self.colle or n < 2 * self.solidaires else self.solidaires
        return sum(self.rangees[:garde + self.entete])

    def sous(self, k: int) -> float:
        """Ce qu'il faut sous la k-ième rangée. Sous la première d'un tableau, rien : ce filet est à la suivante (`tenir_les_rangees`)."""
        return 0.0 if self.entete and k == 1 < len(self.rangees) - 1 else self.filet


def _texte(lignes: int, apres: float, avant: float = 0.0) -> _Pave:
    return _Pave([_ligne(TEXTE_PT)] * lignes, avant, apres, solidaires=2, filet=_dessous(TEXTE_PT))


def _paves(blocs: Iterable[Any]) -> Iterator[_Pave]:
    for bloc, la_suite in md.deux_a_deux(blocs):
        if isinstance(bloc, md.Titre):
            taille, avant, apres = TITRES[bloc.niveau]
            lignes = _lignes(bloc.segments, taille, _LARGEUR, gras=True)
            yield _Pave([_ligne(taille)] * lignes, avant, apres, filet=_dessous(taille), colle=True)
        elif isinstance(bloc, md.Paragraphe):
            yield replace(_texte(_lignes(bloc.segments, TEXTE_PT, _LARGEUR), 4), colle=md.annonce(bloc, la_suite))
        elif isinstance(bloc, md.Liste):
            for element, suivant in zip_longest(bloc.elements, bloc.elements[1:]):
                n = _lignes(element.segments, TEXTE_PT, _LARGEUR - _RETRAIT * (element.profondeur + 1))
                serre = suivant is not None and suivant.profondeur == element.profondeur
                yield _texte(n, 0 if serre else 2)
        elif isinstance(bloc, md.Tableau):
            yield from _tableau(bloc)
        elif bloc == CARTE:
            yield _dessin(LARGEUR_CARTE_CM * _CM / 2, 2)
        elif bloc.tableau:
            yield from _tableau_natif(bloc.tableau, bloc.legende)
        else:
            yield _dessin(bloc.largeur_cm * _CM * _hauteur_sur_largeur(bloc.svg), _lignes([md.Segment(bloc.legende)], 9, _LARGEUR), bloc.paysage)


def _dessin(hauteur: float, legende: int, paysage: bool = False) -> _Pave:
    """Une image et sa légende, que Word garde sur la même page."""
    return _Pave([hauteur + _SOUS_L_IMAGE + 4 + legende * _ligne(9)], 8, 12, filet=_dessous(9), a_part=paysage)


def _hauteur_sur_largeur(svg: str) -> float:
    boite = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg)
    return float(boite[2]) / float(boite[1])


def _tableau_natif(tableau: dict, legende: str) -> Iterator[_Pave]:
    """Le tableau des références : 9 points, la seconde ligne d'une cellule (le lot) en 8,5."""
    places = [cm * _CM - 10 for cm in tableau["largeurs_cm"]]
    rangees = []
    for k, cellules in enumerate([tableau["entetes"], *tableau["lignes"]]):
        hauteurs = [sum(_lignes([md.Segment(t)], corps, place, gras=not k) * _ligne(corps)
                        for t, corps in zip(str(cellule).split("\n"), (9, 8.5, 8.5))) for cellule, place in zip(cellules, places)]
        rangees.append(max(hauteurs) + 5.2 + _FILET)
    rangees[min(1, len(rangees) - 1)] += 1                          # le trait sous l'en-tête est plus épais
    yield _Pave(rangees, entete=True, filet=_FILET)
    yield _Pave([_ligne(9)] * _lignes([md.Segment(legende)], 9, _LARGEUR), 4 + _FILET, 12, filet=_dessous(9))


def _tableau(tableau: md.Tableau) -> Iterator[_Pave]:
    places = [cm * _CM - 9 for cm in _largeurs_colonnes(tableau)]
    rangees = []
    for k, cellules in enumerate([tableau.entetes, *tableau.lignes]):
        n = max((_lignes(c, TEXTE_TABLEAU_PT, place, gras=not k) for c, place in zip(cellules, places)), default=1)
        rangees.append(n * _ligne(TEXTE_TABLEAU_PT, 100) + 5 + _FILET)
    rangees[min(1, len(rangees) - 1)] += _FILET
    yield _Pave(rangees, entete=True, filet=_FILET)
    yield _texte(1, 2, avant=_FILET)                                # la ligne vide que l'export pose sous un tableau


def _lignes_du_sommaire(titres: Iterable[md.Titre]) -> Iterator[_Pave]:
    """« Sommaire », puis un titre par ligne, son numéro de page au bout (``docx_sommaire``)."""
    yield _Pave([_ligne(18)], 0, 12)
    for titre in titres:
        partie = titre.niveau == 1
        n = _lignes([*titre.segments, md.Segment("00")], TEXTE_PT, _LARGEUR - (0 if partie else 0.6 * _CM), gras=partie)
        yield _texte(n, 2, avant=6 if partie else 0)


class _Document:
    """Les pages qui se remplissent."""

    def __init__(self) -> None:
        self.page, self.y = 1, 0.0
        self.ecart = 0.0        # celui que demande le dernier bloc posé
        self.neuve = True       # rien n'est encore posé : le premier bloc suit un saut de page, son écart compte
        self.tournee = False    # la page en cours est en paysage : ce qui suit en ouvre une autre

    def poser(self, pave: _Pave) -> None:
        self.page += pave.a_part or self.tournee
        self.tournee = pave.a_part
        if pave.a_part:
            self.y, self.ecart, self.neuve = 0.0, 0.0, True
            return
        if self.y or self.neuve:
            self.y += max(self.ecart, pave.avant)
        self.neuve = False
        rangees, entete = pave.rangees, pave.rangees[0] if pave.entete else 0.0
        while rangees:
            tiennent, bas, deja = 0, self.y, len(pave.rangees) - len(rangees)
            while tiennent < len(rangees) and bas + rangees[tiennent] + pave.sous(deja + tiennent) <= _BAS:
                bas += rangees[tiennent]
                tiennent += 1
            if 0 < len(rangees) - tiennent < pave.solidaires:
                tiennent = len(rangees) - pave.solidaires
            if tiennent < min(pave.solidaires, len(rangees)):
                tiennent = 0 if self.y > entete else 1            # plus haute que la page entière : posée quand même
            self.y += sum(rangees[:tiennent])
            rangees = rangees[tiennent:]
            if rangees:
                self.page, self.y = self.page + 1, entete
        self.ecart = pave.apres

    def ajouter(self, paves: Iterable[_Pave]) -> None:
        groupe: list[_Pave] = []
        for pave in paves:
            groupe.append(pave)
            if pave.colle:
                continue
            besoin, ecart = 0.0, self.ecart
            for p in groupe:
                besoin += max(ecart, p.avant) + p.debut
                ecart = p.apres
            if self.y and not pave.a_part and self.y + besoin + pave.sous(1) > _BAS:
                self.page, self.y, self.ecart = self.page + 1, 0.0, 0.0
            for p in groupe:
                self.poser(p)
            groupe = []
        for p in groupe:
            self.poser(p)


def part_de_page(dessin: Any) -> float:
    """La place que prend un dessin : un ``Visuel``, ou ``CARTE``. En paysage, une page entière."""
    paves = list(_paves([dessin]))
    return 1.0 if any(p.a_part for p in paves) else sum(p.avant + sum(p.rangees) + p.apres for p in paves) / _BAS


class Pages(NamedTuple):
    """Les pages du Word : la garde (une), le sommaire, le corps."""
    sommaire: int
    corps: int

    @property
    def total(self) -> int:
        return 1 + self.sommaire + self.corps

    def comptees(self, sans: Iterable[str] = ()) -> int:
        """Celles que l'acheteur compte : sa limite laisse parfois de côté la page de garde ou le sommaire (``limite_pages``, « sans »)."""
        return self.corps + ("garde" not in sans) + ("sommaire" not in sans) * self.sommaire


def pages_du_memoire(contenu: dict[str, Any], *, carte: bool = False, visuels: Iterable[Any] = ()) -> Pages:
    """``carte`` et ``visuels`` : comme pour ``docx_exporter.build_memoire_docx``."""
    blocs = list(derouler(contenu, carte=carte, visuels=tuple(visuels)))
    if not blocs:
        return Pages(0, 0)
    sommaire, corps = _Document(), _Document()
    sommaire.ajouter(_lignes_du_sommaire(b for b in blocs if isinstance(b, md.Titre) and b.niveau <= NIVEAU_MAX))
    corps.ajouter(_paves(blocs))
    return Pages(sommaire.page, corps.page)
