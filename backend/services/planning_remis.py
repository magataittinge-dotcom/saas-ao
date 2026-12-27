"""Le planning des travaux dans son propre fichier, quand le règlement le demande parmi les pièces de l'offre.

Le mémoire qui contient le calendrier n'en tient pas lieu : là où l'absence d'une pièce fait rejeter l'offre, l'acheteur cherche un fichier.
Celui-ci ne dit rien de plus que le mémoire : ses phases dessinées, saisies à l'étape « Rédiger » ou relues dans le calendrier écrit, puis
ses tableaux de semaines et de dates. Rien de tout cela : pas de fichier, et l'écran le dit (`routers/export.py`)."""
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any, NamedTuple

from docx.enum.section import WD_ORIENT
from docx.shared import Cm, Pt
from sqlalchemy import or_
from sqlalchemy.orm import Session

from models.checklist_item import ChecklistItem
from services import docx_exporter as exporteur
from services import memoire_markdown as md
from services.docx_exporter import _add_footer_page_numbers, _blocs_du_texte
from services.marque_ia import marquer_word
from services.pieces_demandees import ATTRIBUTION
from services.sans_accents import sans_accents
from services.structure_memoire import texte_utile
from services.texte_libre import abreger, sans_controles
from services.visuels.assemblage import HOTES
from services.visuels.couleurs import ACCENT_PAR_DEFAUT, Theme, couleur_dominante_logo
from services.visuels.gantt import gantt_svg, phases_valides
from services.visuels.modele import Visuel
from services.word_conforme import enregistrer

_NOM_MAX = 90
# « S3 », « S1 à S2 », « S1–S3 », « semaines 1 à 4 ». Un nombre seul est peut-être une durée : il ne place rien.
_SEMAINES = re.compile(r"\b(?:s|semaines?)\s?(\d{1,3})(?!\d)(?:\s?(?:a|au|-)\s?(?:s|semaines?)?\s?(\d{1,3})(?![\d/]))?", re.I)
_TIRETS = re.compile("[‐‑‒–—]")          # `sans_accents` les perdrait
_DATE = re.compile(r"\b\d{1,2}/\d{1,2}\b")
_COLONNE = re.compile(r"\b(?:semaines?|periode|calendrier|planning)\b", re.I)
_PIECE = re.compile(r"\b(?:planning|calendrier|gantt)", re.I)


class Planning(NamedTuple):
    phases: list[dict[str, Any]]            # celles que `visuels/gantt.py` dessine
    tableaux: list[md.Bloc]                 # avec leurs intertitres


def demande(db: Session, project_id: str, lot: str | None) -> bool:
    """Le règlement veut le planning dans son propre fichier, avec l'offre : le dossier l'écrira d'après le mémoire (`routers/export.py`)."""
    lignes = db.query(ChecklistItem.id).filter(ChecklistItem.project_id == project_id, ChecklistItem.document_type_required == "planning",
                                               or_(ChecklistItem.quand.is_(None), ChecklistItem.quand != ATTRIBUTION))
    if lot and lot != "all":
        lignes = lignes.filter(or_(ChecklistItem.lot.is_(None), ChecklistItem.lot == lot))
    return lignes.first() is not None


def nomme_un_planning(*noms: str | None) -> bool:
    return any(_PIECE.search((nom or "").replace("_", " ")) for nom in noms)


def du_memoire(contenu: dict[str, Any] | None, variables: dict[str, Any] | None) -> Planning | None:
    """Ce que le mémoire dit du calendrier, dans la première partie qui le porte. None : ni phase, ni semaine, ni date."""
    textes = [t for t in (_texte(contenu, hote) for hote in HOTES["gantt"]) if t]
    phases = (variables or {}).get("gantt_phases")
    if not phases_valides(phases):
        phases = next(filter(phases_valides, map(phases_ecrites, textes)), [])
    tableaux = next(filter(None, (list(_tableaux(t)) for t in textes)), [])
    return Planning(phases, tableaux) if phases or tableaux else None


def _texte(contenu: dict[str, Any] | None, hote: str) -> str:
    partie, _, section = hote.partition(".")
    sections = (contenu or {}).get(partie)
    return texte_utile(sections.get(section)) if isinstance(sections, dict) else ""


# ─── Le calendrier écrit ───────────────────────────────────────────────────────

def phases_ecrites(texte: str) -> list[dict[str, Any]]:
    """Les phases du premier tableau dont une colonne donne les semaines. Une phase en deux interventions a deux barres ; une rangée sans
    numéro de semaine (« 29/07 au 30/08 ») ne se dessine pas : le tableau, lui, la montre."""
    for tableau in _les_tableaux(texte):
        entetes = [sans_accents(_lu(e)) for e in tableau.entetes]
        colonne = next((j for j, e in enumerate(entetes) if _COLONNE.search(e)), None)
        if colonne is None or len(entetes) < 2:
            continue
        rangees = [(_nom(_lu(rangee[0 if colonne else 1])), _intervalles(_lu(rangee[colonne]))) for rangee in tableau.lignes]
        phases = [{"nom": nom, "debut_semaine": debut, "duree_semaines": fin - debut + 1} for nom, places in rangees if nom for debut, fin in places]
        if sum(bool(nom and places) for nom, places in rangees) > 1:
            return phases
    return []


def _les_tableaux(texte: str) -> Iterator[md.Tableau]:
    return (bloc for bloc in md.analyser(texte) if isinstance(bloc, md.Tableau))


def _lu(cellule: list[md.Segment]) -> str:
    return " ".join("".join(s.texte for s in cellule).split())


def _nom(texte: str) -> str:
    """« Terrassements : décapage, fouille, plateforme… » : ce qui précède le détail, quand le tout est long."""
    if "[" in texte:                        # un passage à compléter
        return ""
    return texte if len(texte) <= _NOM_MAX else abreger(texte.split(" : ")[0], _NOM_MAX)


def _intervalles(texte: str) -> list[tuple[int, int]]:
    """« S1 et S2, puis S9 » : (1, 2) et (9, 9)."""
    places: list[tuple[int, int]] = []
    for debut, fin in sorted((int(m[1]), int(m[2] or m[1])) for m in _SEMAINES.finditer(sans_accents(_TIRETS.sub("-", texte)))):
        if places and debut <= places[-1][1] + 1:
            places[-1] = places[-1][0], max(fin, places[-1][1])
        elif 0 < debut <= fin:
            places.append((debut, fin))
    return places


def _tableaux(texte: str) -> Iterator[md.Bloc]:
    """Les tableaux de semaines ou de dates, chacun sous l'intertitre qui le coiffe."""
    coiffe: md.Titre | None = None
    for bloc in _blocs_du_texte(texte, niveau_base=1):
        if isinstance(bloc, md.Titre):
            coiffe = bloc
        elif isinstance(bloc, md.Tableau) and _date_les_travaux(bloc):
            if coiffe:
                yield md.Titre(2, coiffe.segments)
            coiffe = None
            yield bloc


def _date_les_travaux(tableau: md.Tableau) -> bool:
    cellules = (sans_accents(_lu(c)) for rangee in (tableau.entetes, *tableau.lignes) for c in rangee)
    return sum(bool(_SEMAINES.search(c) or _DATE.search(c)) for c in cellules) > 1


# ─── Le fichier ────────────────────────────────────────────────────────────────

def en_word(planning: Planning, *, nom: str, marche: str, lot: str | None, org_name: str, logo_image: bytes | None = None) -> bytes:
    """Une page A4 couchée, deux si les tableaux sont longs : le marché, le candidat, le dessin, les tableaux."""
    nom, marche, lot, org_name = (sans_controles(t, " ") for t in (nom, marche, lot, org_name))
    doc = exporteur.nouveau_document()
    page = doc.sections[0]
    page.orientation, page.page_width, page.page_height = WD_ORIENT.LANDSCAPE, Cm(29.7), Cm(21.0)
    page.left_margin = page.right_margin = Cm(2.0)
    page.top_margin, page.bottom_margin, page.footer_distance = Cm(1.5), Cm(1.8), Cm(0.8)
    _add_footer_page_numbers(page)
    exporteur.poser_proprietes(doc, marche, lot, org_name, piece=nom)
    marquer_word(doc)

    candidat = org_name or exporteur.passage_a_completer("raison sociale", nom)
    exporteur.poser(doc, [
        exporteur.titre_imprime(1, nom),
        md.Paragraphe([md.Segment(marche, gras=True), md.Segment(f", {lot}" if lot else "")]),
        md.Paragraphe([md.Segment("Candidat : "), md.Segment(candidat, gras=True)]),
        *_dessin(planning.phases, logo_image),
        *planning.tableaux,
    ])
    doc.paragraphs[0].paragraph_format.space_before = Pt(0)
    return enregistrer(doc)


def _dessin(phases: list[dict[str, Any]], logo_image: bytes | None) -> Iterator[Visuel]:
    theme = Theme(couleur_dominante_logo(logo_image) if logo_image else ACCENT_PAR_DEFAUT)
    if dessine := gantt_svg(phases, theme, paysage=True):
        svg, texte_alt, _paysage, largeur_cm = dessine
        yield Visuel(HOTES["gantt"][0].split("."), svg, texte_alt, "", largeur_cm)
