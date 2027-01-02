"""Combien de pages fera le Word du mémoire, sans le construire ni le convertir.

La limite de l'acheteur se compare à des pages, et « tant de mots par page » se trompait de une à sept : un tableau, une liste ou un
titre prennent plus de place que leurs mots. Chaque bloc que l'export imprime (``docx_exporter.derouler``) est donc posé ici sur une
page A4, aux tailles des styles du Word et à la largeur réelle des lettres (Carlito, celle de Calibri) : mêmes lignes, mêmes pages. Quand
l'acheteur impose une police ou une taille (``caracteres``), ce sont celles-là que mesure chaque fonction.
``tests/test_pages_memoire.py`` compare avec le PDF de LibreOffice. Ni base, ni réseau, ni modèle ; quelques millisecondes.

Unité : le point. Hauteurs relevées dans les PDF produits : interligne de 1,15 sous chaque ligne (1 dans un tableau), l'écart entre deux
blocs est le plus grand des deux, aucun en haut d'une page que le texte a remplie.
"""
from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import pairwise, zip_longest
from typing import Any, NamedTuple

from services import memoire_markdown as md
from services.caracteres import HABITUELS, Caracteres
from services.docx_exporter import (
    AVANT_INTERTITRE, BANDEAU_TRAIT_PT, CARTE, HAUTEUR_UTILE_CM, LARGEUR_CARTE_CM, LARGEUR_UTILE_CM, TEXTE_PT, TEXTE_TABLEAU_PT, TITRES, LigneBandeau,
    _largeurs_colonnes, _texte_imprime, derouler,
)
from services.docx_sommaire import ECARTS, NIVEAU_MAX, SERRES
from services.structure_memoire import chapitre_de, parties_suivies
from services.visuels.texte import largeur
from services.visuels.word import RANGEES_SOLIDAIRES

CM = 72 / 2.54
_BAS = HAUTEUR_UTILE_CM * CM + 0.05     # le bas et la droite de la page, à l'arrondi près
_LARGEUR = LARGEUR_UTILE_CM * CM + 0.03
_RETRAIT = 18.0                 # d'un élément de liste, par niveau
_FILET = 0.5                    # épaisseur des bordures d'un tableau
_SOUS_L_IMAGE = 2.1             # une image est posée sur la ligne de base : le bas des lettres reste dessous


_HAUTEUR = {"Calibri": 1.2207, "Arial": 1.149, "Times New Roman": 1.149}        # d'une ligne simple, pour un corps de 1


def _ligne(taille: float, interligne: int = 115, c: Caracteres = HABITUELS) -> float:
    """Hauteur d'une ligne, son interligne en pour cent, arrondie comme LibreOffice (au vingtième de point)."""
    return round(c.taille(taille) * _HAUTEUR[c.police] * 20) * interligne // 100 / 20


def _dessous(taille: float, c: Caracteres = HABITUELS) -> float:
    """L'interligne sous une ligne, compté en moins : sous la dernière d'une page, il peut en sortir."""
    return _ligne(taille, 100, c) - _ligne(taille, c=c)


_MORCEAUX = re.compile(r"[ \t\n]+|[^ \t\n-]*-+(?!\d)|[^ \t\n-]+-*")        # une ligne se coupe aux espaces et après un trait d'union


# Deux lettres que LibreOffice dessine d'un seul signe, plus étroit : ce qu'il gagne, en 2 048es de corps. C'est peu, mais une ligne sur
# quatre cents se coupe un mot plus loin.
_LIGATURES = {"Calibri": {"tt": 73, "tf": 57, "ff": 55, "ft": 50, "ti": 15, "fi": 11, "fl": 11}}
_INSECABLE = 0.005      # une espace insécable se dessine à part, avec ce qu'elle arrondit : un vingtième de point pour un corps de 11


def _mesurer(mot: str, gras: bool, police: str) -> float:
    ligatures = _LIGATURES.get(police, {})
    return largeur(mot, 1, gras, police) - sum(ligatures.get(a + b, 0) for a, b in pairwise(mot)) / 2048 + _INSECABLE * mot.count("\u00a0")


_mesurer_et_retenir = lru_cache(maxsize=20_000)(_mesurer)


def _mot(mot: str, gras: bool, police: str) -> float:
    """Largeur d'un mot, pour un corps de 1. Le vocabulaire d'un mémoire revient sans cesse : il est retenu, pas un « mot » démesuré."""
    return (_mesurer_et_retenir if len(mot) < 40 else _mesurer)(mot, gras, police)


def lignes_du_texte(segments: Iterable[md.Segment], taille: float, place: float, gras: bool = False, c: Caracteres = HABITUELS) -> int:
    """Le nombre de lignes que prend ce texte, coupé entre les mots."""
    place /= c.taille(taille)
    lignes, x = 1, 0.0
    for segment in segments:
        epais = segment.gras or gras
        for morceau in _MORCEAUX.findall(_texte_imprime(segment.texte)):
            large = _mot(morceau, epais, c.police)
            if morceau.isspace():
                x += large if x else 0                      # une espace peut dépasser en bout de ligne
            elif x and x + large > place:
                lignes, x = lignes + 1, large
            else:
                x += large
    return lignes


@dataclass
class Pave:
    """Ce qui se pose d'un bloc : ses rangées, qu'une page ne coupe pas, et l'écart qu'il demande avant et après lui."""
    rangees: list[float]
    avant: float = 0.0
    apres: float = 0.0
    solidaires: int = 1         # rangées gardées ensemble, en tête comme en queue : deux lignes d'un texte, deux rangées d'un tableau
    filet: float = 0.0          # la place qu'il faut encore sous une rangée ; négative : l'interligne d'un texte, qui peut sortir de la page
    entete: bool = False        # la première rangée se répète en haut de chaque page (tableau)
    colle: bool = False         # ne quitte pas ce qui le suit (titre, « Nos engagements : »)
    en_haut: bool = False       # commence une page
    a_part: bool = False        # seul sur une page en paysage ; la suite reprend sur une page neuve
    rappel: float = 0.0         # ce que chaque page où il se poursuit remet d'abord en haut : l'en-tête d'un tableau posé rangée par rangée

    @property
    def garde(self) -> int:
        """Les rangées de la plus petite part qui peut rester en bas d'une page, en-tête compris."""
        n = len(self.rangees) - self.entete
        return self.entete + (n if self.colle or n < 2 * self.solidaires else self.solidaires)

    @property
    def debut(self) -> float:
        return sum(self.rangees[:self.garde])

    def sous(self, k: int) -> float:
        """Ce qu'il faut sous la k-ième rangée. Sous les premières d'un tableau, rien : ce filet est à la suivante (`tenir_les_rangees`)."""
        return 0.0 if self.entete and k == self.solidaires < len(self.rangees) - 1 else self.filet


def _texte(lignes: int, apres: float, c: Caracteres, avant: float = 0.0) -> Pave:
    return Pave([_ligne(TEXTE_PT, c=c)] * lignes, avant, apres, solidaires=2, filet=_dessous(TEXTE_PT, c))


def paves(blocs: Iterable[Any], place: float = _LARGEUR, c: Caracteres = HABITUELS) -> Iterator[Pave]:
    """Chaque bloc de l'export, tel qu'il se pose sur `place` points de large."""
    for bloc, la_suite in md.deux_a_deux(blocs):
        if isinstance(bloc, md.Titre):
            taille, avant, apres = TITRES[bloc.niveau]
            lignes = lignes_du_texte(bloc.segments, taille, place, gras=True, c=c)
            yield Pave([_ligne(taille, c=c)] * lignes, avant, apres, filet=_dessous(taille, c), colle=True, en_haut=bloc.en_haut)
        elif isinstance(bloc, md.Paragraphe):
            avant = AVANT_INTERTITRE if md.intertitre(bloc, la_suite) else 0.0
            yield replace(_texte(lignes_du_texte(bloc.segments, TEXTE_PT, place, c=c), 4, c, avant), colle=md.annonce(bloc, la_suite))
        elif isinstance(bloc, md.Liste):
            for element, suivant in zip_longest(bloc.elements, bloc.elements[1:]):
                n = lignes_du_texte(element.segments, TEXTE_PT, place - _RETRAIT * (element.profondeur + 1), c=c)
                serre = suivant is not None and suivant.profondeur == element.profondeur
                yield _texte(n, 0 if serre else 2, c)
        elif isinstance(bloc, md.Tableau):
            *rangees, sous = _tableau(bloc, place, c)
            yield from rangees
            if not getattr(la_suite, "paysage", False):         # sinon elle porte la coupure, sans hauteur (`_changer_orientation`)
                yield sous
        elif bloc == CARTE:
            yield _dessin(LARGEUR_CARTE_CM * CM / 2, 2, c)
        elif bloc.tableau:
            yield from _tableau_natif(bloc.tableau, bloc.legende, place, c)
        else:
            legende = lignes_du_texte([md.Segment(bloc.legende)], 9, place, c=c)
            yield _dessin(bloc.largeur_cm * CM * _hauteur_sur_largeur(bloc.svg), legende, c, bloc.paysage)


def _dessin(hauteur: float, legende: int, c: Caracteres, paysage: bool = False) -> Pave:
    """Une image et sa légende, que Word garde sur la même page."""
    return Pave([hauteur + _SOUS_L_IMAGE + 4 + legende * _ligne(9, c=c)], 8, 12, filet=_dessous(9, c), a_part=paysage)


def _hauteur_sur_largeur(svg: str) -> float:
    boite = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg)
    return float(boite[2]) / float(boite[1])


def _tableau_natif(tableau: dict, legende: str, place: float, c: Caracteres) -> Iterator[Pave]:
    """Le tableau des références : 9 points, la seconde ligne d'une cellule (le lot) en 8,5."""
    places = [cm * CM - 10 for cm in tableau["largeurs_cm"]]
    rangees = []
    for k, cellules in enumerate([tableau["entetes"], *tableau["lignes"]]):
        hauteurs = [sum(lignes_du_texte([md.Segment(t)], corps, place, gras=not k, c=c) * _ligne(corps, c=c)
                        for t, corps in zip(str(cellule).split("\n"), (9, 8.5, 8.5))) for cellule, place in zip(cellules, places)]
        rangees.append(max(hauteurs) + 5.2 + _FILET)
    rangees[min(1, len(rangees) - 1)] += 1                          # le trait sous l'en-tête est plus épais
    yield Pave(rangees, solidaires=RANGEES_SOLIDAIRES, entete=True, filet=_FILET)
    if legende:
        yield Pave([_ligne(9, c=c)] * lignes_du_texte([md.Segment(legende)], 9, place, c=c), 4 + _FILET, 12, filet=_dessous(9, c))
    else:
        yield _texte(1, 2, c, avant=_FILET)


def _tableau(tableau: md.Tableau, place: float, c: Caracteres) -> Iterator[Pave]:
    places = [cm * CM - 9 for cm in _largeurs_colonnes(tableau, place / CM, c)]
    rangees = []
    for k, cellules in enumerate([tableau.entetes, *tableau.lignes]):
        n = max((lignes_du_texte(cellule, TEXTE_TABLEAU_PT, place, gras=not k, c=c) for cellule, place in zip(cellules, places)), default=1)
        rangees.append(n * _ligne(TEXTE_TABLEAU_PT, 100, c) + 5 + _FILET)
    rangees[min(1, len(rangees) - 1)] += _FILET
    yield Pave(rangees, solidaires=RANGEES_SOLIDAIRES, entete=True, filet=_FILET)
    yield _texte(1, 2, c, avant=_FILET)                                # la ligne vide que l'export pose sous un tableau


def _lignes_du_sommaire(titres: Iterable[md.Titre], ecarts: tuple[int, int], c: Caracteres) -> Iterator[Pave]:
    """« Sommaire », puis un titre par ligne, son numéro de page au bout (``docx_sommaire``)."""
    yield Pave([_ligne(18, c=c)], 0, 12)
    for titre in titres:
        partie = titre.niveau == 1
        n = lignes_du_texte([*titre.segments, md.Segment("00")], TEXTE_PT, _LARGEUR - (0 if partie else 0.6 * CM), gras=partie, c=c)
        yield _texte(n, ecarts[1], c, avant=ecarts[0] if partie else 0)


class Document:
    """Les pages qui se remplissent."""

    def __init__(self, bas: float = _BAS) -> None:
        self.bas = bas
        self.page, self.y = 1, 0.0
        self.ecart = 0.0        # celui que demande le dernier bloc posé
        self.neuve = True       # rien n'est encore posé : le premier bloc suit un saut de page, son écart compte
        self.tournee = False    # la page en cours est en paysage : ce qui suit en ouvre une autre

    def tourner(self) -> None:
        """Un saut de page."""
        self.page, self.y, self.ecart, self.neuve = self.page + 1, 0.0, 0.0, True

    def poser(self, pave: Pave) -> None:
        self.page += pave.a_part or self.tournee
        self.tournee = pave.a_part
        if pave.a_part:
            self.y, self.ecart, self.neuve = 0.0, 0.0, True
            return
        if self.y or self.neuve:
            self.y += max(self.ecart, pave.avant)
        self.neuve = False
        rangees, entete = pave.rangees, pave.rangees[0] if pave.entete else pave.rappel
        while rangees:
            tiennent, bas, deja = 0, self.y, len(pave.rangees) - len(rangees)
            while tiennent < len(rangees) and bas + rangees[tiennent] + pave.sous(deja + tiennent) <= self.bas:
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

    def ajouter(self, poses: Iterable[Pave]) -> None:
        groupe: list[Pave] = []
        for pave in poses:
            if pave.en_haut and not (self.neuve or self.tournee):
                self.tourner()
            groupe.append(pave)
            if pave.colle:
                continue
            besoin, ecart = 0.0, self.ecart
            for p in groupe:
                besoin += max(ecart, p.avant) + p.debut
                ecart = p.apres
            if self.y and not pave.a_part and self.y + besoin + pave.sous(pave.garde - 1) > self.bas:
                self.page, self.y, self.ecart = self.page + 1, groupe[0].rappel, 0.0
            for p in groupe:
                self.poser(p)
            groupe = []
        for p in groupe:
            self.poser(p)


def pages_des_chapitres(contenu: dict[str, Any], chapitres: Collection[str], **mise_en_page: Any) -> Pages:
    """Les pages que prennent ces chapitres du plan, sans la page de garde ni le sommaire ; avec le préambule, pour celui qui le suit."""
    parties = [(p, (chapitre_de(p) or {}).get("id")) for p in parties_suivies(contenu) or []]
    siens = [p for p, ident in parties if ident in chapitres]
    if not siens:
        return Pages(0, 0, 0)
    ouvre = contenu.get("preambule", "") if siens[0] is parties[0][0] else ""
    return Pages(0, pages_du_memoire({**contenu, "preambule": ouvre, "_plan": {"parties": siens}}, **mise_en_page, sommaire=False).corps, 0)


def part_de_page(dessin: Any, caracteres: Caracteres = HABITUELS) -> float:
    """La place que prend un dessin : un ``Visuel``, ou ``CARTE``. En paysage, une page entière."""
    poses = list(paves([dessin], c=caracteres))
    return 1.0 if any(p.a_part for p in poses) else sum(p.avant + sum(p.rangees) + p.apres for p in poses) / _BAS


def _lignes_du_bandeau(lignes: Sequence[LigneBandeau], c: Caracteres) -> Iterator[Pave]:
    """Ce qui remplace la page de garde en tête d'un mémoire très court ; un trait sous la dernière ligne."""
    for ligne, suivante in md.deux_a_deux(lignes):
        rangees = [_ligne(ligne.taille, c=c)] * lignes_du_texte([md.Segment(ligne.texte)], ligne.taille, _LARGEUR, ligne.gras, c)
        rangees[-1] += 0 if suivante else BANDEAU_TRAIT_PT + _FILET
        yield Pave(rangees, apres=ligne.apres)


class Pages(NamedTuple):
    """Les pages du Word : la garde (une, ou rien), le sommaire, le corps."""
    sommaire: int
    corps: int
    couverture: int = 1

    @property
    def total(self) -> int:
        return self.couverture + self.sommaire + self.corps

    def comptees(self, sans: Iterable[str] = ()) -> int:
        """Celles que l'acheteur compte : sa limite laisse parfois de côté la page de garde ou le sommaire (``limite_pages``, « sans »)."""
        return self.corps + ("garde" not in sans) * self.couverture + ("sommaire" not in sans) * self.sommaire


def _pages_du_sommaire(blocs: Iterable[Any], ecarts: tuple[int, int], c: Caracteres) -> int:
    index = Document()
    index.ajouter(_lignes_du_sommaire((b for b in blocs if isinstance(b, md.Titre) and b.niveau <= NIVEAU_MAX), ecarts, c))
    return index.page


def sommaire_serre(blocs: Sequence[Any], caracteres: Caracteres = HABITUELS) -> bool:
    """Deux lignes de sommaire seules sur leur page : le resserrer l'épargne."""
    return _pages_du_sommaire(blocs, SERRES, caracteres) < _pages_du_sommaire(blocs, ECARTS, caracteres)


def pages_du_memoire(contenu: dict[str, Any], *, carte: bool = False, visuels: Iterable[Any] = (), sommaire: bool = True,
                     bandeau: Sequence[LigneBandeau] = (), caracteres: Caracteres = HABITUELS, en_haut: Collection[str] = ()) -> Pages:
    """``carte``, ``visuels``, ``sommaire``, ``caracteres``, ``en_haut`` : comme pour ``docx_exporter.build_memoire_docx``. ``bandeau`` : celui qui y tient lieu de page
    de garde."""
    blocs = list(derouler(contenu, carte=carte, visuels=tuple(visuels), en_haut=en_haut))
    couverture = 0 if bandeau else 1
    if not blocs:
        return Pages(0, 0, couverture)
    corps = Document()
    corps.ajouter(_lignes_du_bandeau(bandeau, caracteres))
    corps.ajouter(paves(blocs, c=caracteres))
    return Pages(_pages_du_sommaire(blocs, SERRES, caracteres) * sommaire, corps.page, couverture)      # serré dès que cela épargne une page
