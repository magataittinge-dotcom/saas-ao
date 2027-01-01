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
from services import calendrier_ecrit
from services import docx_exporter as exporteur
from services import memoire_markdown as md
from services.calendrier_ecrit import SEMAINES, dit
from services.docx_exporter import _add_footer_page_numbers, _blocs_du_texte
from services.marque_ia import marquer_word
from services.pieces_demandees import ATTRIBUTION
from services.sans_accents import sans_accents
from services.texte_libre import sans_controles
from services.visuels.assemblage import HOTES
from services.visuels.couleurs import ACCENT_PAR_DEFAUT, Theme, couleur_dominante_logo
from services.visuels.gantt import gantt_svg, phases_valides
from services.visuels.modele import Visuel
from services.word_conforme import enregistrer

_DATE = re.compile(r"\b\d{1,2}/\d{1,2}\b")
_PIECE = re.compile(r"\b(?:planning|calendrier|gantt)", re.I)


class Planning(NamedTuple):
    phases: list[dict[str, Any]]            # celles que `visuels/gantt.py` dessine
    tableaux: list[md.Bloc]                 # avec leurs intertitres
    espacees: bool = False                  # des semaines de travaux qui ne se suivent pas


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
    """Ce que le mémoire dit du calendrier, là où il en parle. None : ni phase, ni semaine, ni date."""
    textes, ecrit = calendrier_ecrit.textes(contenu), calendrier_ecrit.du_memoire(contenu)
    phases = (variables or {}).get("gantt_phases")
    espacees = False
    if not phases_valides(phases):
        phases, espacees = (ecrit.phases, ecrit.espacees) if ecrit else ([], False)
    ordre = sorted(textes, key=lambda section: not ecrit or section != ecrit.section)          # d'abord celui que montre le dessin
    tableaux = next(filter(None, (list(_tableaux(textes[section])) for section in ordre)), [])
    return Planning(phases, tableaux, espacees) if phases or tableaux else None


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
    cellules = (sans_accents(dit(c)) for rangee in (tableau.entetes, *tableau.lignes) for c in rangee)
    return sum(bool(SEMAINES.search(c) or _DATE.search(c)) for c in cellules) > 1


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
        *_dessin(planning, logo_image),
        *planning.tableaux,
    ])
    doc.paragraphs[0].paragraph_format.space_before = Pt(0)
    return enregistrer(doc)


def _dessin(planning: Planning, logo_image: bytes | None) -> Iterator[Visuel]:
    theme = Theme(couleur_dominante_logo(logo_image) if logo_image else ACCENT_PAR_DEFAUT)
    if dessine := gantt_svg(planning.phases, theme, paysage=True, espacees=planning.espacees):
        svg, texte_alt, _paysage, largeur_cm = dessine
        yield Visuel(HOTES["gantt"][0].split("."), svg, texte_alt, "", largeur_cm)
