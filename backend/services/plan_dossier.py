"""Le plan du mémoire d'un lot, lu en base : celui que l'entreprise a enregistré, à défaut celui que le dossier donne.

L'écran du plan (``routers/plan_memoire.py``) et la rédaction (``routers/memoire.py``) passent par ici : le mémoire suit le plan que
l'écran montre. Le calcul, sans base ni IA, est dans ``plan_memoire``, ``plan_chapitres`` et ``plan_fiches``.

Isolement multi-tenant : le plan, les références et l'équipe sont toujours cherchés avec l'organisation du projet, que l'appelant a
lu pour l'utilisateur."""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Sequence
from functools import partial
from itertools import chain
from typing import Literal, NamedTuple, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session, defer

from models.checklist_item import ChecklistItem
from models.memoire_config import MemoireConfig
from models.plan_memoire import PlanMemoire
from models.project import TYPE_ADDITIF, TYPE_CADRE, TYPE_CCP, ProjectDocument, types_portant
from models.reference import Reference
from models.team_member import TeamMember
from services import additifs, plan_chapitres, plan_fiches, plan_memoire, prestations_supplementaires, trame_sanctionnee
from services.caracteres import Caracteres, caracteres_imposes
from services.checklist_typology import AJOUTEES
from services.critical_fields import champs_ranges
from services.document_tagger import est_commune, get_documents_for_lot, ids_des_lots
from services.dpgf_ouvrages import est_tableur
from services.exigences import exigences_pour_memoire
from services.exigences_du_lot import criteres_du_projet, texte_du_lot
from services.limite_des_notes import limite_de_la_note
from services.limite_pages import avec_celle_du_tout, choix_en_vigueur, limite_de_pages, limite_par_chapitre, limite_retenue
from services.lots_suivis import nom_du_lot
from services.notes_remises import EXTRAIT, remplace
from services.parties_annoncees import MAX_EXTRAIT, listes_du_memoire, parties_des_listes, une_demande
from services.pieces_recues import pieces_recues
from services.sans_accents import sans_accents
from services.version_de_piece import recentes_d_abord

logger = logging.getLogger(__name__)

_CATEGORIES_ANNONCE = ("offre", "technique")
_PIECES_TECHNIQUES = ("cctp", TYPE_CCP)

ModeleDePlan = Literal["acheteur", "habituel"]


def plan_enregistre(db: Session, project, lot: str) -> Optional[PlanMemoire]:
    return (db.query(PlanMemoire)
            .filter(PlanMemoire.project_id == project.id, PlanMemoire.organization_id == project.organization_id, PlanMemoire.lot == lot)
            .first())


# ── Ce que le dossier dit du mémoire ──────────────────────────────────────────

def en_word(nom: Optional[str]) -> bool:
    """Le mémoire peut s'écrire dans ce fichier (``services/cadre_acheteur.py``)."""
    return (nom or "").lower().endswith((".docx", ".doc", ".odt", ".rtf"))


_DU_MEMOIRE = re.compile(r"memoire|technique|(?<![a-z])c[rm]t(?![a-z])")


def est_a_cote(piece: ProjectDocument, cadres: Iterable[ProjectDocument]) -> bool:
    """« Cadre de réponse - Action d'insertion - Lot 10.docx », quand tous les lots ont « Cadre de réponse du mémoire technique.docx » : une
    note de plus pour ce lot, pas son mémoire."""
    def du_memoire(d) -> bool:
        return bool(_DU_MEMOIRE.search(sans_accents(d.file_name or "").lower()))
    return not est_commune(piece.related_lots) and not du_memoire(piece) and any(
        est_commune(c.related_lots) and du_memoire(c) and not est_tableur(c.file_name) for c in cadres)


def _cadres(retenus: list[ProjectDocument]) -> list[ProjectDocument]:
    """Les cadres de mémoire parmi les pièces d'un lot : le sien avant celui de tous les lots, s'il n'est pas à côté ; de chacun, le Word avant son PDF."""
    cadres = [d for d in retenus if d.type == TYPE_CADRE]
    return sorted(cadres, key=lambda d: (est_a_cote(d, cadres), est_commune(d.related_lots), not en_word(d.file_name)))


def groupe_du_cadre(piece: ProjectDocument, cadres: Iterable[ProjectDocument] = ()) -> tuple[bool, bool]:
    """Les cadres d'un même groupe se complètent : ceux du lot, ou de tous les lots avec ceux que le lot a à côté ; un tableur se remet à côté du mémoire."""
    return est_commune(piece.related_lots) or est_a_cote(piece, cadres), est_tableur(piece.file_name)


def cadres_du_lot(db: Session, project, lot: str) -> list[ProjectDocument]:
    """Les cadres de mémoire que l'acheteur donne à remplir pour ce lot, dans l'ordre où le plan les lit."""
    docs = recentes_d_abord(pieces_recues(db, project.id).filter(ProjectDocument.type == TYPE_CADRE)
                            .order_by(ProjectDocument.uploaded_at, ProjectDocument.id))
    return _cadres(get_documents_for_lot(docs, lot, ids_des_lots(project)))


def _textes(db: Session, project, lot: str, exigences: list) -> tuple[list[dict], list[dict]]:
    """(les textes qui peuvent donner le plan du mémoire, ceux qui peuvent en fixer la longueur), avec leur source : le premier qui répond
    l'emporte. Le plan : le cadre de mémoire (d'abord celui du lot), le dernier additif, le règlement, ce que l'analyse en a relevé ; une
    pièce technique et le CCAP ne donnent que des demandes de plus. La longueur : un additif la change, il passe donc avant le cadre ; après le texte
    de chaque pièce, ce que l'analyse y a relevé. Un article titré pour un autre lot n'est pas lu."""
    ids_lots = ids_des_lots(project)
    docs = recentes_d_abord(pieces_recues(db, project.id).options(defer(ProjectDocument.extracted_text))
                            .filter(ProjectDocument.type.in_((*types_portant("rc", "ccap", "cctp"), TYPE_ADDITIF, TYPE_CADRE)))
                            .order_by(ProjectDocument.uploaded_at, ProjectDocument.id))
    retenus = get_documents_for_lot(docs, lot, ids_lots)
    # D-03 — les textes des pièces retenues en UNE requête (avant : une par pièce).
    par_id = dict(db.query(ProjectDocument.id, ProjectDocument.extracted_text)
                  .filter(ProjectDocument.id.in_([d.id for d in retenus])).all()) if retenus else {}

    joints = [d for d in retenus if d.type == TYPE_CADRE]

    def lus(pieces, origine: str = "champ", **plus) -> list[dict]:
        return [{"texte": texte_du_lot(par_id[d.id], lot, project.lots_detectes), "source": {"type": origine, "document": d.file_name, "page": None}, "groupe": groupe_du_cadre(d, joints),
                 "a_cote": est_a_cote(d, joints), **plus}
                for d in pieces if par_id.get(d.id)]

    du_contrat = {d.file_name for d in docs if d.type in (*_PIECES_TECHNIQUES, "ccap")}
    relevees = [(e, {"texte": e.exigence_text, "plan": e.source_document not in du_contrat,         # les mots de l'IA : le passage à montrer est celui qu'elle a cité
                     "source": {"type": "exigence", "id": e.id, "document": e.source_document, "page": e.source_page,
                                "extrait": (e.source_excerpt or "")[:MAX_EXTRAIT]}})
                for e in additifs.d_abord(exigences, docs)]
    cadres = lus(_cadres(retenus), "cadre", cadre=True)
    corrections = lus(reversed(additifs.dans_l_ordre(retenus)))
    autres = [d for d in retenus if d.type not in (TYPE_CADRE, TYPE_ADDITIF)]
    pieces = lus(d for d in autres if d.type not in (*_PIECES_TECHNIQUES, "ccap"))
    clauses = lus((d for d in autres if d.type == "ccap"), plan=False)     # ce que doit dire une note à part (« mémoire environnemental »)
    techniques = lus((d for d in autres if d.type in _PIECES_TECHNIQUES), plan=False)

    par_piece = defaultdict(list)
    for e, texte in relevees:
        par_piece[e.source_document].append(texte)
    longueur = [t for piece in (*corrections, *cadres, *pieces) for t in (piece, *par_piece.pop(piece["source"]["document"], ()))]
    return ([*cadres, *corrections, *pieces, *(texte for e, texte in relevees if e.category in _CATEGORIES_ANNONCE), *techniques, *clauses],
            [*longueur, *chain.from_iterable(par_piece.values()), *techniques])


def _annonces(db: Session, project, lot: str, exigences: list) -> tuple[list[dict], Optional[dict]]:
    """(les listes de ce que le mémoire doit contenir et, en dernier, les sous-critères notés ; sa limite de pages), avec leur source."""
    pour_le_plan, pour_la_longueur = _textes(db, project, lot, exigences)
    lues = [*listes_du_memoire(pour_le_plan), *_prestations_supplementaires(project, lot, pour_le_plan)]
    listes = _avec_les_notes(project, lues, pour_le_plan, lot)
    if sanction := trame_sanctionnee.phrase(t["texte"] for t in pour_le_plan if t["source"]["type"] == "champ" and t.get("plan", True)):
        listes = [{**liste, "sanction": sanction} for liste in listes]
    return listes, avec_celle_du_tout(_limite_des_chapitres(listes), limite_de_pages(pour_la_longueur, lot, _fichiers(lues)))


def _avec_les_notes(project, listes: list[dict], textes: list[dict], lot: str) -> list[dict]:
    reglement = (t for t in textes if t["source"]["type"] == "champ" and t.get("plan", True))
    return [*_cadres_en_un(listes), plan_chapitres.liste_des_notes(criteres_du_projet(project), reglement, lot)]


def _limite_des_chapitres(listes: list[dict]) -> Optional[dict]:
    """Celle que l'acheteur écrit chapitre par chapitre, dans la liste qui donne le plan."""
    suivie = plan_chapitres.liste_du_plan(listes)
    return limite_par_chapitre(suivie["parties"], partial(plan_chapitres.titre_court, exact=suivie["cadre"]), suivie.get("ensembles") or ()) if suivie else None


def _prestations_supplementaires(project, lot: str, textes: list[dict]) -> list[dict]:
    """« Le mémoire précise également les dispositions relatives aux PSE applicables au lot » : une demande de plus, avec le nom de celles de ce lot."""
    ecrites = (t for t in textes if t["source"]["type"] != "exigence" and t.get("plan", True))
    dite = next(((t["source"], phrase) for t in ecrites if (phrase := prestations_supplementaires.dites_au_memoire(t["texte"]))), None)
    champ = (champs_ranges(project.critical_fields, lot) or {}).get("prestations_supplementaires")
    if not dite or (noms := prestations_supplementaires.noms(champ, None if lot == "all" else lot)) is None:
        return []
    source, phrase = dite
    code, _, nom = noms[0].partition(" : ") if len(noms) == 1 else ("", "", "")
    titre, dessous = (f"{code} ({nom})", []) if nom else ("Prestations supplémentaires", noms)
    return [une_demande(titre, dessous, {**source, "extrait": phrase[:MAX_EXTRAIT]}, chapitre="chapitre" in phrase.lower())]


def _fichiers(listes: list[dict]) -> list[tuple[str, list[str]]]:
    """(le document, ses chapitres) de chacun des cadres que l'acheteur donne à remplir ensemble."""
    return [(l["parties"][0]["source"]["document"], [p["id"] for p in l["parties"]])
            for l in plan_chapitres.cadres_reunis(l for l in listes if l["cadre"])]


def _cadres_en_un(listes: list[dict]) -> list[dict]:
    """Les cadres que l'acheteur donne à remplir ensemble, un par critère, font une seule liste."""
    suivis = plan_chapitres.cadres_reunis(l for l in listes if l["cadre"])
    if len(suivis) < 2:
        return listes
    return [{**suivis[0], "parties": [p for l in suivis for p in l["parties"]]}, *(l for l in listes if not any(l is x for x in suivis))]


def limites_du_memoire(db: Session, project, lot: str, exigences: list) -> tuple[Optional[dict], Optional[dict]]:
    """(la limite de pages que suit le mémoire de ce lot, celle que dit le dossier), telles que ``limite_pages`` les rend : la même, sauf si
    l'entreprise en a choisi une autre dans son plan."""
    enregistre = plan_enregistre(db, project, lot)
    pour_le_plan, pour_la_longueur = _textes(db, project, lot, exigences)
    cadres = [t for t in pour_la_longueur if t.get("cadre")]
    du_dossier = avec_celle_du_tout(_limite_des_chapitres(_avec_les_notes(project, listes_du_memoire(pour_le_plan), pour_le_plan, lot)),
                                    limite_de_pages(pour_la_longueur, lot, _fichiers(listes_du_memoire(cadres)) if len(cadres) > 1 else ()))
    return limite_retenue(du_dossier, enregistre.longueur if enregistre else None), du_dossier


def limites_des_notes(db: Session, project, lot: str, exigences: list) -> list[dict]:
    """La limite de pages de chaque note que le règlement veut à côté du mémoire, et que le dossier en tire (`notes_remises`) : « Mémoire
    environnemental, 8 pages maximum ». Celle que l'entreprise remplace par la sienne n'est plus à tenir."""
    noms = _notes_a_part(db, project, lot)
    textes = _textes(db, project, lot, exigences)[1] if noms else []
    return [limite for nom in noms if (limite := limite_de_la_note(nom, textes, lot))]


def _notes_a_part(db: Session, project, lot: str) -> list[str]:
    """Les pièces de l'offre que le dossier tire du mémoire de ce lot, sauf celle que l'entreprise donne elle-même."""
    lignes = db.query(ChecklistItem).filter(ChecklistItem.project_id == project.id,
                                            ChecklistItem.document_type_required.in_((EXTRAIT, *AJOUTEES.values())))
    if lot and lot != "all":
        lignes = lignes.filter(or_(ChecklistItem.lot.is_(None), ChecklistItem.lot == lot))
    lignes = lignes.order_by(ChecklistItem.rc_position.asc().nulls_last(), ChecklistItem.id).all()
    siennes = [l.details for l in lignes if l.document_type_required != EXTRAIT and (l.linked_document_id or l.completed_project_doc_id)]
    return [l.details for l in lignes if l.document_type_required == EXTRAIT and not any(remplace(sienne, l.details) for sienne in siennes)]


def caracteres_du_memoire(db: Session, project, lot: str) -> Caracteres:
    """La police et la taille que l'acheteur y impose : un additif les change, puis le cadre du lot les dit, puis le règlement."""
    docs = recentes_d_abord(pieces_recues(db, project.id).filter(ProjectDocument.type.in_((*types_portant("rc"), TYPE_ADDITIF, TYPE_CADRE)))
                            .order_by(ProjectDocument.uploaded_at, ProjectDocument.id))
    retenus = get_documents_for_lot(docs, lot, ids_des_lots(project))
    reglements = [d for d in retenus if d.type not in (TYPE_CADRE, TYPE_ADDITIF)]
    return caracteres_imposes({"texte": d.extracted_text, "source": {"document": d.file_name, "page": None}}
                              for d in (*reversed(additifs.dans_l_ordre(retenus)), *_cadres(retenus), *reglements))


def _proposer(db: Session, project, lot: str, listes: list[dict], modele: Optional[ModeleDePlan] = None) -> list[dict]:
    """Le plan de l'acheteur quand le dossier le donne, sinon (ou si l'entreprise le demande) le plan habituel."""
    plan = plan_chapitres.proposer(criteres_du_projet(project), listes, _notes_a_part(db, project, lot)) if modele != "habituel" else None
    return plan or plan_memoire.proposer(criteres_du_projet(project), parties_des_listes(l for l in listes if not l.get("notes")))


def _plan_de_l_acheteur(listes: list[dict], plan: list[dict]) -> Optional[dict]:
    """D'où vient le plan que l'acheteur donne, et si ``plan`` en a tous les chapitres (``suivi``), pour le dire à l'écran ; None s'il n'en
    donne pas. ``origine`` : « criteres » quand ce sont les sous-critères qu'il note, un conseil ; « dossier » quand il demande ce plan.
    ``sanction`` : la phrase du règlement qui pénalise un mémoire écrit autrement."""
    liste = plan_chapitres.liste_du_plan(listes)
    if not liste:
        return None
    demandes = [p["id"] for p in liste["parties"]]
    return {"origine": "criteres" if liste.get("notes") else "dossier", "source": liste["parties"][0]["source"], "chapitres": len(demandes),
            "suivi": set(demandes) <= set(plan_memoire.chapitres_du_plan(plan)), "sanction": liste.get("sanction")}


# ── Ce que « Mon entreprise » peut mettre en avant ────────────────────────────

def _moyens(db: Session, project, lot: str) -> plan_fiches.Moyens:
    """Les références, l'équipe et le matériel de l'organisation, et d'elle seule, pour ce lot."""
    org_id = project.organization_id
    references = (db.query(Reference)
                  .filter(Reference.organization_id == org_id, Reference.is_reference == True,  # noqa: E712
                          Reference.deleted_at.is_(None)).all())
    equipe = db.query(TeamMember).filter(TeamMember.organization_id == org_id).order_by(TeamMember.name, TeamMember.id).all()
    cfg = db.query(MemoireConfig).filter(MemoireConfig.organization_id == org_id).first()
    materiel = [l for l in (getattr(cfg, "materiel_liste", None) or []) if isinstance(l, dict)]
    return plan_fiches.Moyens(references, equipe, materiel, nom_du_lot(project, lot))


# ── Pour l'écran ──────────────────────────────────────────────────────────────

def plan_propose(db: Session, project, lot: str) -> list[dict]:
    """Le plan proposé pour ce lot, sans regarder celui qui est enregistré."""
    listes, _limite = _annonces(db, project, lot, exigences_pour_memoire(db, project, lot))
    return _proposer(db, project, lot, listes)


def plan_du_lot(db: Session, project, lot: str, enregistre: Optional[PlanMemoire] = None, modele: Optional[ModeleDePlan] = None) -> dict:
    """Le plan que montre l'écran : celui de ce lot, enregistré, à défaut proposé. ``modele`` : l'autre forme de plan, proposée avec ce
    que l'entreprise a déjà mis dans le sien ; rien n'est enregistré."""
    enregistre = enregistre or plan_enregistre(db, project, lot)
    lues = exigences_pour_memoire(db, project, lot)          # lues une fois pour les textes et les fiches (D-03)
    listes, limite = _annonces(db, project, lot, lues)
    if enregistre and not modele:
        plan = enregistre.parties
    else:
        plan = _proposer(db, project, lot, listes, modele)
        plan = plan_memoire.reprendre(plan, enregistre.parties) if enregistre else plan
    choix = enregistre.longueur if enregistre else None
    corps = plan_memoire.vue(plan, criteres_du_projet(project), parties_des_listes(listes), limite_retenue(limite, choix))

    # B2 — la fiche de chaque partie : exigences du dossier rattachées (sans IA) et cases proposées de « Mon entreprise »
    exigences = [{"id": e.id, "texte": e.exigence_text, "categorie": e.category,
                  "source": {"type": "exigence", "id": e.id, "document": e.source_document, "page": e.source_page,
                             "extrait": e.source_excerpt}}
                 for e in lues]
    par_exigences = plan_fiches.exigences_par_partie(plan, exigences)
    par_cases = plan_fiches.propositions(plan, _moyens(db, project, lot))
    for partie in corps["parties"]:
        partie["exigences"] = par_exigences.get(partie["cle"], [])
        partie["propose"] = par_cases.get(partie["cle"], {"references": [], "personnes": [], "materiel": []})
    return {
        **corps,
        "limite_dossier": limite,
        "longueur": choix_en_vigueur(limite, choix),
        "plan_acheteur": _plan_de_l_acheteur(listes, plan),
        "enregistre": enregistre is not None,
        "valide": bool(enregistre and enregistre.valide_le),
        "valide_le": enregistre.valide_le.isoformat() if enregistre and enregistre.valide_le else None,
        "version": enregistre.version if enregistre else 0,
    }


# ── Pour la rédaction ─────────────────────────────────────────────────────────

def _lisible(project, enregistre: Optional[PlanMemoire]) -> Optional[list[dict]]:
    try:
        return plan_memoire.valider(list(enregistre.parties or [])) if enregistre else None
    except (ValueError, TypeError, AttributeError):
        logger.warning("Plan du mémoire illisible pour %s : ignoré", project.id)
        return None


def _plan_suivi(db: Session, project, lot: str, enregistre: Optional[PlanMemoire],
                annonces: Callable[[], tuple[list[dict], Optional[dict]]]) -> Optional[list[dict]]:
    """Le plan que suit la rédaction ; None : les 25 sections du modèle, comme avant le plan.

    Un plan validé est toujours suivi. Celui de l'acheteur l'est même sans validation (enregistré par chapitres, ou proposé quand rien
    n'est enregistré) : un mémoire hors du cadre demandé peut faire rejeter l'offre. Un plan habituel que l'entreprise n'a pas validé ne
    l'est que si le mémoire a une limite de pages, où les 25 sections se réduiraient à quelques phrases chacune. ``annonces`` : ce que le
    dossier dit du mémoire (``_annonces``), lu seulement s'il le faut."""
    plan = _lisible(project, enregistre)
    if plan and (enregistre.valide_le or plan_memoire.chapitres_du_plan(plan)):
        return plan
    listes, limite = annonces()
    if limite_retenue(limite, enregistre.longueur if enregistre else None):
        return plan or _proposer(db, project, lot, listes)
    return None if plan else plan_chapitres.proposer(criteres_du_projet(project), listes, _notes_a_part(db, project, lot))


def plan_de_la_redaction(db: Session, project, lot: str, exigences: list,
                         retenues: Optional[Collection[str]] = None) -> tuple[Optional[list[dict]], Optional[dict]]:
    """(le plan que suit la rédaction, tel que le générateur le lit, la limite de pages du mémoire). ``retenues`` : les références gardées
    à l'étape « Rédiger »."""
    enregistre = plan_enregistre(db, project, lot)
    listes, du_dossier = _annonces(db, project, lot, exigences)
    limite = limite_retenue(du_dossier, enregistre.longueur if enregistre else None)
    plan = _plan_suivi(db, project, lot, enregistre, lambda: (listes, du_dossier))
    if not plan:
        return None, limite
    attendues = parties_des_listes(listes)
    return plan_fiches.pour_generation(plan, plan_memoire.rattacher_criteres(plan, criteres_du_projet(project), attendues),
                                       _moyens(db, project, lot), attendues, retenues), limite


class ChoixDuPlan(NamedTuple):
    """Ce que le plan suivi présente de « Mon entreprise », en dehors des consignes de ses parties."""
    references: Optional[list[str]] = None      # celles qu'il présente ; None : la rédaction ne suit aucun plan
    partie_des_references: bool = False
    materiel_ecarte: Sequence[str] = ()         # montré par des fiches, coché par aucune
    personnes_ecartees: Sequence[str] = ()      # de même


def choix_du_plan(db: Session, project, lot: str) -> ChoixDuPlan:
    """Ce que l'étape « Rédiger » coche d'avance, et ce que la rédaction ne doit pas recevoir."""
    plan = _plan_suivi(db, project, lot, plan_enregistre(db, project, lot),
                       lambda: _annonces(db, project, lot, exigences_pour_memoire(db, project, lot)))
    if not plan:
        return ChoixDuPlan()
    moyens = _moyens(db, project, lot)
    return ChoixDuPlan(plan_fiches.references_cochees(plan, moyens),
                       any(p["cle"] == plan_fiches.REFERENCES and not p.get("retiree") for p in plan),
                       plan_fiches.ecartes(plan, moyens, "materiel"), plan_fiches.ecartes(plan, moyens, "personnes"))
