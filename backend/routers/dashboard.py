from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import func, case

from database import get_db
from models.user import User
from models.project import Project
from models.document import Document
from routers.auth import get_auth_user
from services.cache import org_cache
from services.heure_paris import debut_du_mois
from services.vault_classifier import current_document_status, remplacees

router = APIRouter()


@router.get("/stats")
def get_dashboard_stats(user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    """Aggregated counters for the dashboard.

    Les compteurs des AO sont gardés 60 s par organisation ; un changement de statut les oublie (`org_cache.invalidate`).
    Ceux du coffre-fort ne le sont jamais : la pièce qu'on vient de renouveler n'est plus comptée à la lecture suivante."""
    org_id = user.organization_id
    cache_key = f"dashboard_stats:{org_id}"
    des_ao = org_cache.get(cache_key)
    if des_ao is None:
        des_ao = _compteurs_des_ao(db, org_id)
        org_cache.set(cache_key, des_ao, ttl=60)
    return {**des_ao, **_compteurs_du_coffre(db, org_id)}


def _compteurs_des_ao(db: Session, org_id: str) -> dict:
    """1 query, 4 aggregates: avoids 4 round-trips against the same scan."""
    en_cours, soumis, gagnes, decides = db.query(
        # 1.14 — « en cours » : même définition que les écrans (brouillon, en
        # cours, analysé) ; un AO analysé sans décision est bien en cours.
        func.sum(case((Project.status.in_(["brouillon", "en_cours", "analyzed"]), 1), else_=0)),
        # Audit #11 — « soumis ce mois » = DÉPOSÉ ce mois (depose_at) : un AO
        # gagné/perdu reste compté ; un vieux dépôt encore « soumis » ne l'est pas.
        func.sum(case((Project.depose_at >= debut_du_mois(), 1), else_=0)),
        func.sum(case((Project.status == "gagné", 1), else_=0)),
        func.sum(case((Project.status.in_(["gagné", "perdu"]), 1), else_=0)),
    ).filter(
        Project.organization_id == org_id,
        Project.deleted_at.is_(None),
    ).one()
    return {
        "projects_en_cours": int(en_cours or 0),
        "projects_soumis_ce_mois": int(soumis or 0),
        "projects_gagnes": int(gagnes or 0),
        "taux_succes": round(int(gagnes) / int(decides) * 100) if decides else 0,
    }


def _compteurs_du_coffre(db: Session, org_id: str) -> dict:
    """Statut jugé À LA LECTURE (comme le coffre-fort) : une pièce dont la date passe aujourd'hui compte sans attendre le job
    quotidien (tasks/check_expiry) ; déjà renouvelée, elle ne compte plus. Une requête, colonnes légères."""
    pieces = db.query(
        Document.id, Document.type, Document.category, Document.expiry_date, Document.issued_date, Document.status,
        Document.uploaded_at,
    ).filter(
        Document.organization_id == org_id,
        Document.deleted_at.is_(None),
    ).all()
    anciennes = remplacees(pieces)
    statuts = [current_document_status(p) for p in pieces if p.id not in anciennes]
    return {
        "documents_expires": statuts.count("expired"),
        "documents_expirant_bientot": statuts.count("expiring_soon"),
    }
