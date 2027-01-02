"""Le calendrier que le mémoire écrit, relu pour être dessiné (`visuels/gantt.py`) : les phases d'un tableau dont une colonne donne les semaines.

Il sert au mémoire lui-même quand l'entreprise n'a pas saisi ses phases à l'étape « Rédiger », et au planning que le règlement demande à part
(`planning_remis`). Rien n'est inventé : une rangée sans numéro de semaine reste dans le tableau, elle n'a pas de barre."""
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any, NamedTuple

from services import memoire_markdown as md
from services.listes_texte import fond
from services.sans_accents import sans_accents
from services.structure_memoire import chapitres_du_memoire, texte_de, texte_utile
from services.texte_libre import abreger
from services.visuels.assemblage import HOTES
from services.visuels.gantt import phases_valides

_NOM_MAX = 90
_A_DESSINER = 3                          # deux barres n'apprennent rien de plus que leur phrase
# « S3 », « S1 à S2 », « S1–S3 », « semaines 1 à 4 ». Un nombre seul est peut-être une durée, « avant S36 » ne dit pas quand : rien ne s'y place.
SEMAINES = re.compile(r"\b(?:s|semaines?)\s?(\d{1,3})(?!\d)(?:\s?(?:a|au|-)\s?(?:s|semaines?)?\s?(\d{1,3})(?![\d/]))?", re.I)
_SANS_PLACE = re.compile(r"\b(?:avant|apres|jusqu.?(?:a|en)|a partir de|a compter de|des)(?: la| le)?\s*$", re.I)
_TIRETS = re.compile("[‐‑‒–—]")          # `sans_accents` les perdrait
_ESPACEES = re.compile(r"\b(?:semaines?|interventions?)\b[^.]{0,60}?\b(?:non|pas)(?: necessairement| forcement)? (?:consecutives?|continues?)\b|"
                       r"\bsemaines?\b[^.]{0,60}?\b(?:ne se suivent pas|discontinues?)\b", re.I)
_COLONNE = re.compile(r"\b(?:semaines?|periode|calendrier|planning)\b", re.I)
# « Phase (semaines) » : « Tronçon 2 (S8 à S9) » porte son nom avec ses semaines
_PHASE = re.compile(r"\b(?:phases?|taches?|etapes?|operations?|interventions?|troncons?|travaux)\b", re.I)
_PARENTHESE = re.compile(r"\([^()]*\)")
# « 3.2 L'organisation du chantier et intégration des contraintes de planning » : l'acheteur y attend le calendrier.
_PLACE = re.compile(r"\b(?:plannings?|calendriers?|phasages?|delais?|programme d.?execution)\b", re.I)


class Calendrier(NamedTuple):
    section: str                         # « partie_c.delai »
    phases: list[dict[str, Any]]
    espacees: bool = False               # « 6 semaines de travaux non consécutives, dans les créneaux du planning enveloppe »


def textes(contenu: Any) -> dict[str, str]:
    """Ce qu'écrivent les sections qui parlent du délai, celles du plan habituel d'abord, puis celles où l'acheteur le demande."""
    sections = {f"{s.partie}.{s.cle}": (s, f"{chapitre.titre} {s.intitule}") for chapitre in chapitres_du_memoire(contenu) for s in chapitre.sections}
    retenues = [cle for cle in HOTES["gantt"] if cle in sections] + [
        cle for cle, (_, titre) in sections.items() if cle not in HOTES["gantt"] and _PLACE.search(sans_accents(titre))]
    return {cle: texte for cle in retenues if (texte := texte_utile(texte_de(contenu, sections[cle][0])))}


def du_memoire(contenu: Any) -> Calendrier | None:
    """Le plus détaillé des calendriers écrits, à sa place dans le mémoire."""
    lus = [Calendrier(cle, phases, bool(_ESPACEES.search(" ".join(sans_accents(texte).split())))) for cle, texte in textes(contenu).items() if phases_valides(phases := phases_ecrites(texte))]
    return max(lus, key=lambda c: len({p["nom"] for p in c.phases}), default=None)


def a_dessiner(contenu: Any) -> Calendrier | None:
    lu = du_memoire(contenu)
    return lu if lu and len({p["nom"] for p in lu.phases}) >= _A_DESSINER else None


def phases_ecrites(texte: str) -> list[dict[str, Any]]:
    """Les phases du premier tableau dont une colonne donne les semaines. Une phase en deux interventions a deux barres ; une rangée sans
    numéro de semaine (« 29/07 au 30/08 ») ne se dessine pas : le tableau, lui, la montre."""
    for tableau in _les_tableaux(texte):
        entetes = [sans_accents(dit(e)) for e in tableau.entetes]
        colonne = next((j for j, e in enumerate(entetes) if _COLONNE.search(e)), None)
        if colonne is None or len(entetes) < 2:
            continue
        rangees = [(_nom(_devant_ses_semaines(dit(rangee[colonne])) or dit(rangee[0 if colonne else 1])) if _PHASE.search(entetes[colonne])
                    else _nom(dit(rangee[0 if colonne else 1])), _intervalles(dit(rangee[colonne]))) for rangee in tableau.lignes]
        phases = [{"nom": nom, "debut_semaine": debut, "duree_semaines": fin - debut + 1} for nom, places in rangees if nom for debut, fin in places]
        if sum(bool(nom and places) for nom, places in rangees) > 1:
            return phases
    return []


def _les_tableaux(texte: str) -> Iterator[md.Tableau]:
    return (bloc for bloc in md.analyser(texte) if isinstance(bloc, md.Tableau))


def dit(cellule: list[md.Segment]) -> str:
    return " ".join("".join(s.texte for s in cellule).split())


def _nom(texte: str) -> str:
    """« Terrassements : décapage, fouille, plateforme… » : ce qui précède le détail, quand le tout est long."""
    if "[" in texte:                        # un passage à compléter
        return ""
    return texte if len(texte) <= _NOM_MAX else abreger(texte.split(" : ")[0], _NOM_MAX)


def _devant_ses_semaines(texte: str) -> str:
    """« Préparation (S1 à S4, mars 2027) » : « Préparation ». Vide si la cellule ne dit que des semaines."""
    nu = _PARENTHESE.sub("", texte)
    for m in reversed(list(SEMAINES.finditer(fond(_TIRETS.sub("-", nu))))):
        nu = nu[:m.start()] + nu[m.end():]
    nu = " ".join(nu.split()).strip(" ,;:.–—-")
    return nu if sum(c.isalpha() for c in nu) >= 4 else ""


def _intervalles(texte: str) -> list[tuple[int, int]]:
    """« S1 et S2, puis S9 » : (1, 2) et (9, 9)."""
    places: list[tuple[int, int]] = []
    for debut, fin in sorted((int(m[1]), int(m[2] or m[1])) for m in _places(texte)):
        if places and debut <= places[-1][1] + 1:
            places[-1] = places[-1][0], max(fin, places[-1][1])
        elif 0 < debut <= fin:
            places.append((debut, fin))
    return places


def _places(texte: str) -> Iterator[re.Match[str]]:
    texte = sans_accents(_TIRETS.sub("-", texte))
    return (m for m in SEMAINES.finditer(texte) if not _SANS_PLACE.search(texte[:m.start()]))
