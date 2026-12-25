"""Le plan du mémoire (B1) : proposé sans IA, modifié par le patron, validé. Quand le dossier donne le plan du mémoire (cadre joint,
liste du règlement), c'est lui qui est proposé, chapitre par chapitre ; l'entreprise peut revenir au plan habituel.

Aucune de ces routes n'appelle le modèle. Isolement multi-tenant : le projet est lu avec ``org_id`` (404 sinon) et le
plan est toujours cherché par ``project_id`` ET ``organization_id``."""
import copy
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from database import get_db
from models.plan_memoire import PlanMemoire
from models.user import User
from routers.auth import get_auth_user
from schemas.plan_memoire import PlanMemoireIn
from services import plan_memoire as service
from services.audit_logger import log_action
from services.lots_suivis import LotAffiche, lot_de_la_demande
from services.plan_dossier import ModeleDePlan, plan_du_lot, plan_enregistre, plan_propose
from services.project_access import get_owned_project
from services.project_status import ensure_relaunchable
from services.rate_limit import limiter

router = APIRouter()


def _normaliser(payload: PlanMemoireIn) -> list[dict]:
    try:
        return service.valider([p.model_dump() for p in payload.parties])
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


def _enregistrer(db: Session, project, org_id: str, lot: str, parties: list[dict], payload: Optional[PlanMemoireIn], valider: bool) -> PlanMemoire:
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
    if payload and "longueur" in payload.model_fields_set:
        ligne.longueur = payload.longueur.model_dump() if payload.longueur else None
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
    ligne = _enregistrer(db, project, user.organization_id, lot, _normaliser(payload), payload, valider=False)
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
        existant = plan_enregistre(db, project, lot)
        parties = existant.parties if existant else plan_propose(db, project, lot)
    ligne = _enregistrer(db, project, user.organization_id, lot, parties, payload, valider=True)
    log_action(db, user, "memoire.plan_valide", target_type="project", target_id=project_id,
               extra={"version": ligne.version, "parties": len(parties)})
    return plan_du_lot(db, project, lot, ligne)
