"""Le plan du mémoire (B1) : proposé sans IA, modifié par le patron, validé. Quand le dossier donne le plan du mémoire (cadre joint,
liste du règlement), c'est lui qui est proposé, chapitre par chapitre ; l'entreprise peut revenir au plan habituel.

Aucune de ces routes n'appelle le modèle. Isolement multi-tenant : le projet est lu avec ``org_id`` (404 sinon) et le
plan est toujours cherché par ``project_id`` ET ``organization_id``."""
import copy
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy.orm import Session, defer

from database import get_db
from models.memoire_config import MemoireConfig
from models.plan_memoire import PlanMemoire
from models.project import TYPE_ADDITIF, TYPE_CADRE, TYPE_CCP, ProjectDocument, types_portant
from models.reference import Reference
from models.team_member import TeamMember
from models.user import User
from routers.auth import get_auth_user
from schemas.plan_memoire import PlanMemoireIn
from services import additifs, plan_chapitres, plan_fiches
from services import plan_memoire as service
from services.audit_logger import log_action
from services.document_tagger import est_commune, get_documents_for_lot
from services.exigences import exigences_pour_memoire
from services.lots_suivis import LotAffiche, lot_de_la_demande, nom_du_lot
from services.parties_annoncees import listes_du_memoire, parties_des_listes
from services.pieces_recues import pieces_recues
from services.project_access import get_owned_project
from services.project_status import ensure_relaunchable
from services.rate_limit import limiter
from services.relecture_memoire import limite_de_pages

router = APIRouter()

_CATEGORIES_ANNONCE = ("offre", "technique")
_PIECES_TECHNIQUES = ("cctp", TYPE_CCP)

ModeleDePlan = Literal["acheteur", "habituel"]


def _plan_enregistre(db: Session, project, org_id: str, lot: str) -> Optional[PlanMemoire]:
    return (db.query(PlanMemoire)
            .filter(PlanMemoire.project_id == project.id, PlanMemoire.organization_id == org_id, PlanMemoire.lot == lot)
            .first())


def _textes_du_dossier(db: Session, project, exigences: list, lot: str) -> tuple[list[dict], list[dict]]:
    """(textes où lire ce que le mémoire doit contenir, exigences pour la limite de pages), avec leur source. Le premier qui donne le
    plan l'emporte : le cadre de mémoire (d'abord celui du lot), le dernier additif, le règlement, ce que l'analyse en a relevé. Une
    pièce technique ne donne pas le plan, seulement des demandes de plus."""
    ids_lots = [l.get("id") for l in (project.lots_detectes or []) if l.get("id")]
    docs = (pieces_recues(db, project.id).options(defer(ProjectDocument.extracted_text))
            .filter(ProjectDocument.type.in_((*types_portant("rc", "cctp"), TYPE_ADDITIF, TYPE_CADRE))).all())
    pour_limite = [{"texte": e.exigence_text, "source": {"type": "exigence", "id": e.id}} for e in additifs.d_abord(exigences, docs)]
    relevees = [{"texte": e.exigence_text,
                 "source": {"type": "exigence", "id": e.id, "document": e.source_document, "page": e.source_page}}
                for e in exigences if e.category in _CATEGORIES_ANNONCE]
    retenus = get_documents_for_lot(docs, lot, ids_lots)
    # D-03 — les textes des pièces retenues en UNE requête (avant : une par pièce).
    par_id = dict(db.query(ProjectDocument.id, ProjectDocument.extracted_text)
                  .filter(ProjectDocument.id.in_([d.id for d in retenus])).all()) if retenus else {}

    def lus(pieces, origine: str = "champ", **plus) -> list[dict]:
        return [{"texte": par_id[d.id], "source": {"type": origine, "document": d.file_name, "page": None}, **plus}
                for d in pieces if par_id.get(d.id)]

    autres = [d for d in retenus if d.type not in (TYPE_CADRE, TYPE_ADDITIF)]
    return [
        *lus(sorted((d for d in retenus if d.type == TYPE_CADRE), key=lambda d: est_commune(d.related_lots)), "cadre", cadre=True),
        *lus(reversed(additifs.dans_l_ordre(retenus))),
        *lus(d for d in autres if d.type not in _PIECES_TECHNIQUES),
        *relevees,
        *lus((d for d in autres if d.type in _PIECES_TECHNIQUES), plan=False),
    ], pour_limite


def _proposer(project, listes: list[dict], modele: Optional[ModeleDePlan] = None) -> list[dict]:
    """Le plan de l'acheteur quand le dossier le donne, sinon (ou si l'entreprise le demande) le plan habituel."""
    plan = plan_chapitres.proposer(project.criteres_jugement, listes) if modele != "habituel" else None
    return plan or service.proposer(project.criteres_jugement, parties_des_listes(listes))


def _plan_de_l_acheteur(listes: list[dict]) -> Optional[dict]:
    """D'où vient le plan que l'acheteur donne, pour le dire à l'écran ; None s'il n'en donne pas."""
    liste = plan_chapitres.liste_du_plan(listes)
    return {"source": liste["parties"][0]["source"], "chapitres": len(liste["parties"])} if liste else None


def plan_du_lot(db: Session, project, lot: str, enregistre: Optional[PlanMemoire] = None, modele: Optional[ModeleDePlan] = None) -> dict:
    """Le plan que montre l'écran : celui de ce lot, enregistré, à défaut proposé. ``modele`` : l'autre forme de plan, proposée avec ce
    que l'entreprise a déjà mis dans le sien ; rien n'est enregistré."""
    org_id = project.organization_id
    enregistre = enregistre or _plan_enregistre(db, project, org_id, lot)
    lues = exigences_pour_memoire(db, project, lot)          # lues une fois pour les textes et les fiches (D-03)
    textes, pour_limite = _textes_du_dossier(db, project, lues, lot)
    listes = listes_du_memoire(textes)
    limite = limite_de_pages(pour_limite)
    if enregistre and not modele:
        plan = enregistre.parties
    else:
        plan = _proposer(project, listes, modele)
        plan = service.reprendre(plan, enregistre.parties) if enregistre else plan
    corps = service.vue(plan, project.criteres_jugement, parties_des_listes(listes), limite)

    # B2 — la fiche de chaque partie : exigences du dossier rattachées (sans IA) et cases proposées de « Mon entreprise »
    exigences = [{"id": e.id, "texte": e.exigence_text, "categorie": e.category,
                  "source": {"type": "exigence", "id": e.id, "document": e.source_document, "page": e.source_page}}
                 for e in lues]
    references = (db.query(Reference)
                  .filter(Reference.organization_id == org_id, Reference.is_reference == True,  # noqa: E712
                          Reference.deleted_at.is_(None)).all())
    equipe = db.query(TeamMember).filter(TeamMember.organization_id == org_id).order_by(TeamMember.name).all()
    cfg = db.query(MemoireConfig).filter(MemoireConfig.organization_id == org_id).first()
    materiel = [l for l in (getattr(cfg, "materiel_liste", None) or []) if isinstance(l, dict)]
    par_exigences = plan_fiches.exigences_par_partie(plan, exigences)
    par_cases = plan_fiches.propositions(plan, references, equipe, materiel, nom_du_lot(project, lot))
    for partie in corps["parties"]:
        partie["exigences"] = par_exigences.get(partie["cle"], [])
        partie["propose"] = par_cases.get(partie["cle"], {"references": [], "personnes": [], "materiel": []})
    return {
        **corps,
        "plan_acheteur": _plan_de_l_acheteur(listes),
        "enregistre": enregistre is not None,
        "valide": bool(enregistre and enregistre.valide_le),
        "valide_le": enregistre.valide_le.isoformat() if enregistre and enregistre.valide_le else None,
        "version": enregistre.version if enregistre else 0,
    }


def _normaliser(payload: PlanMemoireIn) -> list[dict]:
    try:
        return service.valider([p.model_dump() for p in payload.parties])
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


def _enregistrer(db: Session, project, org_id: str, lot: str, parties: list[dict], valider: bool) -> PlanMemoire:
    ligne = (db.query(PlanMemoire)
             .filter(PlanMemoire.project_id == project.id, PlanMemoire.organization_id == org_id, PlanMemoire.lot == lot)
             .with_for_update().first())
    if ligne is None:
        ligne = PlanMemoire(project_id=project.id, organization_id=org_id, lot=lot,
                            parties=parties, version=1, valide_le=None)
        db.add(ligne)
    elif ligne.parties != parties:
        ligne.parties = copy.deepcopy(parties)
        ligne.version = (ligne.version or 0) + 1
        ligne.valide_le = None            # un plan modifié est à valider de nouveau
    if valider:
        ligne.valide_le = datetime.utcnow()
    db.commit()
    db.refresh(ligne)
    return ligne


@router.get("/{project_id}/plan-memoire")
@limiter.limit("60/minute")
def lire_plan(request: Request, project_id: str, lot: LotAffiche = None, modele: Optional[ModeleDePlan] = None,
              user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    """Le plan du lot que montre l'écran, même si un autre s'est ouvert depuis : il sera enregistré dans ce lot. ``modele`` : passer au
    plan de l'acheteur, ou revenir au plan habituel ; l'écran l'enregistre ensuite."""
    project = get_owned_project(project_id, user.organization_id, db)
    return plan_du_lot(db, project, lot_de_la_demande(project, lot), modele=modele)


@router.put("/{project_id}/plan-memoire")
@limiter.limit("60/minute")
def enregistrer_plan(request: Request, project_id: str, payload: PlanMemoireIn, lot: LotAffiche = None,
                     user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    """Enregistre le plan du lot que montrait l'écran, même si un autre s'est ouvert depuis."""
    project = get_owned_project(project_id, user.organization_id, db)
    ensure_relaunchable(project)
    lot = lot_de_la_demande(project, lot)
    ligne = _enregistrer(db, project, user.organization_id, lot, _normaliser(payload), valider=False)
    return plan_du_lot(db, project, lot, ligne)


@router.post("/{project_id}/plan-memoire/valider")
@limiter.limit("30/minute")
def valider_plan(request: Request, project_id: str, payload: Optional[PlanMemoireIn] = Body(default=None),
                 lot: LotAffiche = None, user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    """Valide le plan : celui envoyé (enregistré d'abord), sinon le plan enregistré, sinon le plan proposé."""
    project = get_owned_project(project_id, user.organization_id, db)
    ensure_relaunchable(project)
    lot = lot_de_la_demande(project, lot)
    if payload is not None:
        parties = _normaliser(payload)
    else:
        existant = _plan_enregistre(db, project, user.organization_id, lot)
        if existant is not None:
            parties = existant.parties
        else:
            textes, _ = _textes_du_dossier(db, project, exigences_pour_memoire(db, project, lot), lot)
            parties = _proposer(project, listes_du_memoire(textes))
    ligne = _enregistrer(db, project, user.organization_id, lot, parties, valider=True)
    log_action(db, user, "memoire.plan_valide", target_type="project", target_id=project_id,
               extra={"version": ligne.version, "parties": len(parties)})
    return plan_du_lot(db, project, lot, ligne)
