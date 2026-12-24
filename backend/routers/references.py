from datetime import datetime
from typing import List, Literal, Optional
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field

from database import get_db
from models.user import User
from models.reference import Reference
from routers.auth import get_auth_user
from schemas.profil_entreprise import ClientType, ModeIntervention
from services import journal_effacements
from services.audit_logger import log_action

router = APIRouter()

Statut = Literal["gagné", "perdu", "en_cours"]


# S-17 : chaque texte tient dans sa colonne ; au-delà, 422, jamais 500.
class ReferenceCreate(BaseModel):
    intitule: str = Field(max_length=500)
    adresse: Optional[str] = Field(default=None, max_length=500)
    maitre_ouvrage: Optional[str] = Field(default=None, max_length=255)
    maitre_oeuvre: Optional[str] = Field(default=None, max_length=255)
    lot: Optional[str] = Field(default=None, max_length=255)
    montant_ht: Optional[float] = None
    annee: Optional[int] = None
    statut: Statut = "en_cours"
    is_reference: bool = True
    # Migration 0029
    description: Optional[str] = Field(default=None, max_length=1500)
    client_type: Optional[ClientType] = None
    client_adresse: Optional[str] = Field(default=None, max_length=500)
    mode_intervention: Optional[ModeIntervention] = None
    client_nom_complet: bool = False  # migration 0031 : nom du particulier en clair seulement si coché


class ReferenceResponse(BaseModel):
    id: str
    organization_id: str
    intitule: str
    adresse: Optional[str]
    maitre_ouvrage: Optional[str]
    maitre_oeuvre: Optional[str]
    lot: Optional[str]
    montant_ht: Optional[float]
    annee: Optional[int]
    statut: str
    is_reference: bool
    description: Optional[str] = None
    client_type: Optional[str] = None
    client_adresse: Optional[str] = None
    mode_intervention: Optional[str] = None
    client_nom_complet: bool = False

    model_config = {"from_attributes": True}


@router.get("", response_model=List[ReferenceResponse])
def list_references(
    include_deleted: bool = False,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    q = db.query(Reference).filter(Reference.organization_id == user.organization_id)
    if not include_deleted:
        q = q.filter(Reference.deleted_at.is_(None))
    return q.order_by(Reference.annee.desc()).all()


@router.post("", response_model=ReferenceResponse)
def create_reference(
    payload: ReferenceCreate,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    ref = Reference(organization_id=user.organization_id, **payload.model_dump())
    db.add(ref)
    db.commit()
    db.refresh(ref)
    log_action(
        db, user, "reference.create",
        target_type="reference", target_id=ref.id,
        extra={"intitule": ref.intitule, "lot": ref.lot},
    )
    return ref


class ReferenceUpdate(BaseModel):
    intitule: Optional[str] = Field(default=None, max_length=500)
    adresse: Optional[str] = Field(default=None, max_length=500)
    maitre_ouvrage: Optional[str] = Field(default=None, max_length=255)
    maitre_oeuvre: Optional[str] = Field(default=None, max_length=255)
    lot: Optional[str] = Field(default=None, max_length=255)
    montant_ht: Optional[float] = None
    annee: Optional[int] = None
    statut: Optional[Statut] = None
    is_reference: Optional[bool] = None
    description: Optional[str] = Field(default=None, max_length=1500)
    client_type: Optional[ClientType] = None
    client_adresse: Optional[str] = Field(default=None, max_length=500)
    mode_intervention: Optional[ModeIntervention] = None
    client_nom_complet: Optional[bool] = None


@router.patch("/{ref_id}", response_model=ReferenceResponse)
def update_reference(
    ref_id: str,
    payload: ReferenceUpdate,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    ref = db.query(Reference).filter(
        Reference.id == ref_id,
        Reference.organization_id == user.organization_id,
        Reference.deleted_at.is_(None),
    ).first()
    if not ref:
        raise HTTPException(status_code=404, detail="Référence introuvable")
    changes = payload.model_dump(exclude_none=True)
    for k, v in changes.items():
        setattr(ref, k, v)
    db.commit()
    db.refresh(ref)
    log_action(
        db, user, "reference.update",
        target_type="reference", target_id=ref_id,
        extra={"changed_fields": list(changes.keys())},
    )
    return ref


@router.delete("/{ref_id}", status_code=204)
def delete_reference(
    ref_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Soft-delete: set deleted_at, keep history."""
    ref = db.query(Reference).filter(
        Reference.id == ref_id,
        Reference.organization_id == user.organization_id,
        Reference.deleted_at.is_(None),
    ).first()
    if not ref:
        raise HTTPException(status_code=404, detail="Référence introuvable")
    ref.deleted_at = datetime.utcnow()
    db.commit()
    journal_effacements.inscrire(journal_effacements.OBJET_SUPPRIME, user.organization_id, type_objet="reference",
                                 objet=ref_id, quand=ref.deleted_at)
    log_action(
        db, user, "reference.delete",
        target_type="reference", target_id=ref_id,
        extra={"intitule": ref.intitule},
    )


@router.post("/{ref_id}/restore", response_model=ReferenceResponse)
def restore_reference(
    ref_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    ref = db.query(Reference).filter(
        Reference.id == ref_id,
        Reference.organization_id == user.organization_id,
    ).first()
    if not ref:
        raise HTTPException(status_code=404, detail="Référence introuvable")
    if not ref.deleted_at:
        raise HTTPException(status_code=400, detail="Référence non supprimée")
    ref.deleted_at = None
    db.commit()
    db.refresh(ref)
    journal_effacements.inscrire(journal_effacements.OBJET_RESTAURE, user.organization_id, type_objet="reference",
                                 objet=ref_id)
    log_action(
        db, user, "reference.restore",
        target_type="reference", target_id=ref_id,
    )
    return ref
