"""Combien de pages fera le cadre de l'acheteur une fois rempli, sans l'écrire ni le convertir.

« 2 pages maximum », écrit dans un cadre, se compte dans ce fichier : ni notre page de garde ni notre sommaire n'y sont, mais les titres
et les consignes de l'acheteur prennent leur place. Ses lignes sont donc posées à la taille qu'il leur a donnée, nos réponses là où
`cadre_rempli` les écrit. La page de garde qu'il met devant ses rubriques n'est pas dans le compte. Ni base, ni réseau, ni modèle ;
quelques millisecondes."""
from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Sequence
from copy import deepcopy
from dataclasses import replace
from itertools import chain, pairwise
from typing import Any, NamedTuple

from docx.oxml.ns import qn

from services import cadre_rempli as cr
from services.caracteres import HABITUELS, Caracteres
from services.memoire_markdown import Segment
from services.pages_memoire import CM, Document, Pave, lignes_du_texte, paves

_DESSIN = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
_VINGTIEMES = 20                # une cote de Word, en vingtièmes de point
_EMU = 12_700                   # celles d'une image, par point
_VRAI = ("1", "true", "on")
_CORPS = 10.0                   # quand ni le texte, ni son style, ni le document ne disent la taille : le défaut du format
# La place que prennent d'autres lettres que celles de Calibri, en largeur, et la hauteur de leur ligne
_LARGES, _ETROITES = (1.12, 1.17), (1.0, 1.15)
_POLICES = {**dict.fromkeys(("arial", "helvetica", "liberation sans", "marianne", "roboto", "tahoma", "century gothic", "aptos"), _LARGES),
            **dict.fromkeys(("times new roman", "liberation serif", "garamond", "cambria"), _ETROITES),
            **dict.fromkeys(("verdana", "dejavu sans"), (1.28, 1.22)), "segoe ui": (1.1, 1.33), "arial narrow": (0.94, 1.15)}
_CALIBRI = (1.0, 1.2207)
_FILET, _AIR = 0.5, 4.0          # la bordure d'une rangée ; ce que `cadre_rempli._aerer` laisse au-dessus et au-dessous d'une réponse
_SURETE = 0.97                  # une page pleine au ras n'a pas les mêmes lignes partout : ses polices ne sont pas sur tous les postes


class PagesDuCadre(NamedTuple):
    """Celles de l'acheteur avant ses rubriques, quand un saut de page les en sépare ; les autres, et jusqu'où va la dernière (2,4)."""
    garde: int
    corps: int
    occupees: float = 0.0

    @property
    def total(self) -> int:
        return self.garde + self.corps

    def comptees(self, _sans: Iterable[str] = ()) -> int:
        return self.corps


class PagesDesCadres(NamedTuple):
    """Celles de plusieurs fichiers de l'acheteur, un par critère."""
    chacun: tuple[PagesDuCadre, ...]

    @property
    def garde(self) -> int:
        return sum(p.garde for p in self.chacun)

    @property
    def total(self) -> int:
        return sum(p.total for p in self.chacun)

    @property
    def occupees(self) -> float:
        return sum(p.occupees for p in self.chacun)

    def comptees(self, _sans: Iterable[str] = ()) -> int:
        return sum(p.corps for p in self.chacun)


def compteur(cadre: bytes, *, libelles: dict[str, str], candidat: Sequence[tuple[str, str]] = (), lot: str | None = None,
             visuels: Sequence = (), carte: bool = False, en_haut: Collection[str] = (),
             caracteres: Caracteres = HABITUELS) -> Callable[..., PagesDuCadre]:
    """De quoi compter les pages de ce cadre rempli d'un contenu ou d'un autre ; avec des ``chapitres``, les leurs seules, chacun commencé
    en haut d'une page ; le premier du cadre, avec le préambule qui l'ouvre. Lève les mêmes erreurs que `cadre_rempli.remplir`."""
    cible = cr.ouvrir_le_cadre(cadre)
    lignes = cr._toutes_les_lignes(cible)
    mise = _MiseEnPage(cible, caracteres)
    # les éléments se reconnaissent à leur `id` : lxml en refait un à chaque lecture, sous un numéro déjà servi, tant que personne ne les tient
    mise.tenus = list(cible.element.body.iter())

    def compter(contenu: dict[str, Any], chapitres: Collection[str] | None = None) -> PagesDuCadre:
        reperes = cr._reperer(lignes, contenu, libelles, visuels)
        places = cr._places(cible, lignes, reperes, contenu, carte, visuels)
        cr.commencer_une_page(lignes, reperes, en_haut)
        debut = cr._debut(lignes, reperes)
        tete = [*([] if cr._se_nommer(lignes, debut, candidat, lot) else cr._carte_de_visite(candidat, lot)), *cr._preambule(contenu)]
        if chapitres is not None:
            titres = [(i, chapitre.id) for i, chapitre, section in reperes if section is None]
            fins = [*(cr._fin(lignes, i, suivant) for (i, _), (suivant, _) in pairwise(titres)), titres[0][0] + len(cr._a_resserrer(lignes, reperes))]
            siens = [mise.poser(lignes, reperes, i if k else debut, [] if k else tete, places, jusqu_a=fin)
                     for k, ((i, ident), fin) in enumerate(zip(titres, fins)) if ident in chapitres]
            return PagesDuCadre(0, sum(p.corps for p in siens), sum(p.occupees for p in siens))
        return mise.poser(lignes, reperes, debut, tete, places)

    return compter


class _MiseEnPage:
    """Le Word de l'acheteur, ses styles et sa page."""

    def __init__(self, cible, caracteres: Caracteres = HABITUELS) -> None:
        self.caracteres = caracteres
        racine = cible.styles.element
        self.styles = {s.get(qn("w:styleId")): s for s in racine.findall(qn("w:style"))}
        self.defaut = next((i for i, s in self.styles.items() if s.get(qn("w:type")) == "paragraph" and s.get(qn("w:default")) in ("1", "true")), None)
        self.defauts = {genre: racine.find(f"{qn('w:docDefaults')}/{qn(f'w:{genre}Default')}/{qn(f'w:{genre}')}") for genre in ("pPr", "rPr")}
        page, marges = (cible.element.body.sectPr.find(qn(f"w:{nom}")) for nom in ("pgSz", "pgMar"))
        self.hauteur = (cr._entier(page, "w:h") - cr._entier(marges, "w:top") - cr._entier(marges, "w:bottom")) / _VINGTIEMES
        self.largeur = (cr._entier(page) - cr._entier(marges, "w:left") - cr._entier(marges, "w:right")) / _VINGTIEMES
        if self.hauteur < 200 or self.largeur < 100:            # page non dite, ou cotes absurdes : A4
            self.hauteur, self.largeur = 700.0, 482.0
        self.propres: dict[tuple[int, bool], Pave] = {}
        # un en-tête plus haut que la marge pousse le texte ; un pied de page, de même
        for genre, cote, ecart in (("header", "w:top", "w:header"), ("footer", "w:bottom", "w:footer")):
            zone = getattr(cible.sections[-1], genre)._element
            haut = cr._entier(marges, ecart) / _VINGTIEMES + sum(_empiler(
                self._mesurer(l.el, self.largeur) if l.tableau is None else self._rangee(l, {}, set(), False) for l in cr._lignes(zone)))
            self.hauteur -= max(0.0, haut - cr._entier(marges, cote) / _VINGTIEMES)
        self.hauteur *= _SURETE

    # ─── Poser ───────────────────────────────────────────────────

    def poser(self, lignes: list, reperes: list, debut: int, tete: list, places: list, jusqu_a: int | None = None) -> PagesDuCadre:
        """``jusqu_a`` : un chapitre seul, de son titre (``debut``) à la ligne du suivant."""
        dans = {id(p.el): p for p in places if p.genre == "cellule"}
        apres = {id(p.el): p for p in places if p.genre != "cellule"}
        ecrites = {*dans, *apres}
        serrees = cr._a_resserrer(lignes, reperes)
        otees = {id(p) for p in cr._vides_de_trop(lignes, serrees, ecrites)}
        effacees = {id(p) for place in places if place.genre == "apres" for p in cr.pointilles_dessous(place.el)}
        grandissent = {id(l.el) for l in serrees}
        solidaires = {id(l.el) for l in cr._avec_leur_reponse(lignes, reperes, ecrites)}
        tournes = [t for i, l in enumerate(lignes[:debut + 1]) if (sens := cr.saut_de_page(l.el)) and (t := i + (sens == "apres")) <= debut]
        premiere, document = max(tournes, default=0), Document(self.hauteur)
        if jusqu_a is not None:
            premiere, tournes = debut, []
            lignes = lignes[:jusqu_a]
            while lignes[-1].muette and not any(id(el) in ecrites for el in (lignes[-1].tableau, *lignes[-1].el.iter())):
                lignes.pop()                                    # ce qui le sépare du suivant n'est pas à lui
        rappel = 0.0
        for k, ligne in enumerate(lignes[premiere:], premiere):
            if k == debut:
                document.ajouter(paves(tete, self.largeur, self.caracteres))
            if cr.saut_de_page(ligne.el) == "avant" and k != premiere:
                document.tourner()
            if id(ligne.el) not in otees:
                pave = self._paragraphe(ligne.el, self.largeur, id(ligne.el) in effacees) if ligne.tableau is None else self._rangee(ligne, dans, otees, id(ligne.el) in grandissent)
                if ligne.tableau is None or k and lignes[k - 1].tableau is not ligne.tableau:
                    rappel = 0.0
                document.ajouter([replace(pave, colle=pave.colle or id(ligne.el) in solidaires, rappel=rappel)])
                if ligne.tableau is not None and ligne.el.find(f"{qn('w:trPr')}/{qn('w:tblHeader')}") is not None:
                    rappel += sum(pave.rangees) + pave.filet
            finie = ligne.tableau is not None and (k + 1 == len(lignes) or lignes[k + 1].tableau is not ligne.tableau)
            for el in (ligne.el, *([ligne.tableau] if finie else ())):
                if place := apres.get(id(el)):
                    if place.petite is not None:
                        document.ecart = max(document.ecart, cr.SOUS_LA_CASE)
                    document.ajouter(self._reponse(place))
                    if place.genre == "apres" and cr.touche_la_suite(place.el):
                        document.ecart = max(document.ecart, cr.AIR)
            if cr.saut_de_page(ligne.el) == "apres" and (jusqu_a is None or k + 1 < len(lignes)):
                document.tourner()
        return PagesDuCadre(len(set(tournes)), document.page, document.page - 1 + document.y / document.bas)

    def _reponse(self, place) -> Iterable[Pave]:
        siens = paves(cr._a_la_largeur(chain.from_iterable(place.blocs), place.largeur_cm), place.largeur_cm * CM, self.caracteres)
        return [Pave([_AIR, *_empiler(siens), _AIR], filet=_FILET)] if place.genre == "rangee" else siens

    def _rangee(self, ligne, dans: dict[int, Any], otees: set[int], grandit: bool) -> Pave:
        """Une rangée a la hauteur de sa case la plus haute, au moins celle que l'acheteur lui donne tant qu'elle ne `grandit` pas."""
        colonnes, rang, cases = cr._colonnes(ligne.tableau), 0, []
        for tc in cr._cellules(ligne.el):
            etendue = cr._entier(tc.find(f"{qn('w:tcPr')}/{qn('w:gridSpan')}"), "w:val") or 1
            large = sum(colonnes[rang:rang + etendue]) / _VINGTIEMES or self.largeur / max(len(colonnes), 1)
            rang += etendue
            place = dans.get(id(tc))
            siens = self._reponse(place) if place else (self._paragraphe(p, large - 10.8) for p in tc.iter(qn("w:p")) if id(p) not in otees)
            cases.append([_AIR, *_empiler(siens), _AIR] if place else _empiler(siens))
        rangees = max(cases, key=sum, default=[0.0]) or [0.0]
        if not grandit:
            dite = cr._entier(ligne.el.find(f"{qn('w:trPr')}/{qn('w:trHeight')}"), "w:val") / _VINGTIEMES
            rangees = [*rangees[:-1], rangees[-1] + max(0.0, dite - sum(rangees))]
        return Pave(rangees, filet=_FILET)

    # ─── Les lignes de l'acheteur ───────────────────────────────────────

    def _paragraphe(self, p, large: float, sans_pointilles: bool = False) -> Pave:
        if (cle := (id(p), sans_pointilles)) not in self.propres:
            if sans_pointilles:
                cr.sans_pointilles(p := deepcopy(p))
            self.propres[cle] = self._mesurer(p, large)
        return self.propres[cle]

    def _mesurer(self, p, large: float) -> Pave:
        pr = p.find(qn("w:pPr"))
        style = self._chaine(pr, "w:pStyle", self.defaut)
        en_p = [x for x in (pr, *(s.find(qn("w:pPr")) for s in style), self.defauts["pPr"]) if x is not None]
        de_style = [x for x in (*(s.find(qn("w:rPr")) for s in style), self.defauts["rPr"]) if x is not None]
        morceaux = [(cr._texte(r), [x for x in (r.find(qn("w:rPr")), *de_style) if x is not None]) for r in p.iter(qn("w:r"))]
        texte, dits = max(morceaux, key=lambda m: len(m[0]), default=("", [x for x in (pr.find(qn("w:rPr")) if pr is not None else None, *de_style) if x is not None]))
        corps = _cote(dits, "w:sz", "w:val", 2 * _CORPS) / 2
        etire, haute = _POLICES.get((_dit(dits, "w:rFonts", "w:ascii") or "").lower(), _CALIBRI)
        gras = _dit(dits, "w:b", "w:val", sans="1") in _VRAI
        interligne, regle = _cote(en_p, "w:spacing", "w:line", 240), _dit(en_p, "w:spacing", "w:lineRule") or "auto"
        hauteur = corps * haute * interligne / 240 if regle == "auto" else max(interligne / _VINGTIEMES, 0 if regle == "exact" else corps * haute)
        retraits = sum(_cote(en_p, "w:ind", cote, 0) for cote in ("w:left", "w:right")) / _VINGTIEMES
        place = max((large - retraits) / etire, 40.0)
        n = sum(lignes_du_texte([Segment(l)], corps, place, gras=gras) for l in cr._en_lignes(p).split("\n")) if texte else 1
        dessin = sum(int(x.get("cy") or 0) for x in p.iter(f"{_DESSIN}extent")
                     if x.getparent().tag.endswith("}inline") or x.getparent().find(f"{_DESSIN}wrapTopAndBottom") is not None) / _EMU
        ecarts = (_cote(en_p, "w:spacing", cote, 0) / _VINGTIEMES for cote in ("w:before", "w:after"))
        return Pave([hauteur] * (n - 1) + [max(hauteur, dessin)], *ecarts)

    def _chaine(self, pr, balise: str, defaut: str | None) -> list:
        """Le style d'un paragraphe et ceux dont il hérite."""
        nomme = pr.find(qn(balise)) if pr is not None else None
        ident, chaine = nomme.get(qn("w:val")) if nomme is not None else defaut, []
        while (style := self.styles.get(ident)) is not None and style not in chaine:
            chaine.append(style)
            parent = style.find(qn("w:basedOn"))
            ident = parent.get(qn("w:val")) if parent is not None else None
        return chaine


def _dit(proprietes: Iterable, balise: str, attribut: str, sans: str | None = None) -> str | None:
    """La première valeur dite, du texte à son style puis au document. `sans` : ce que dit la balise quand elle n'a pas cet attribut."""
    trouvees = (el.get(qn(attribut), sans) for pr in proprietes if (el := pr.find(qn(balise))) is not None)
    return next((v for v in trouvees if v is not None), None)


def _cote(proprietes: Iterable, balise: str, attribut: str, defaut: float) -> float:
    valeur = _dit(proprietes, balise, attribut) or ""
    return float(valeur) if re.fullmatch(r"\d{1,6}(?:\.\d{1,3})?", valeur) else defaut


def _empiler(siens: Iterable[Pave]) -> list[float]:
    """Les hauteurs, l'une sous l'autre, de ce qui tient dans une case."""
    hauteurs: list[float] = []
    ecart = 0.0
    for pave in siens:
        premiere, *autres = pave.rangees or [0.0]
        hauteurs += [premiere + max(ecart, pave.avant), *autres]
        ecart = pave.apres
    return hauteurs
