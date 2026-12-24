import logging
from typing import List, Optional
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field

from database import get_db
from models.user import User
from models.team_member import TeamMember
from routers.auth import get_auth_user
from services import export_donnees
from services.audit_logger import log_action
from services.file_storage import UPLOADS_ROOT
from services.rate_limit import limiter

logger = logging.getLogger(__name__)
router = APIRouter()


class TeamMemberCreate(BaseModel):
    # S-17 — mêmes bornes que TeamMemberUpdate (colonnes de team_members) : 422, jamais 500.
    name: str = Field(max_length=255)
    role: str = Field(max_length=255)
    specialite: Optional[str] = Field(default=None, max_length=255)
    experience_years: Optional[int] = Field(default=None, ge=0, le=80)
    certifications: Optional[str] = Field(default=None, max_length=500)
    experience_resume: Optional[str] = Field(default=None, max_length=1000)  # migration 0029


class TeamMemberUpdate(BaseModel):
    """Modification d'une personne clé : seuls les champs envoyés changent."""
    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    role: Optional[str] = Field(default=None, min_length=1, max_length=255)
    specialite: Optional[str] = Field(default=None, max_length=255)
    experience_years: Optional[int] = Field(default=None, ge=0, le=80)
    certifications: Optional[str] = Field(default=None, max_length=500)
    experience_resume: Optional[str] = Field(default=None, max_length=1000)


class TeamMemberResponse(BaseModel):
    id: str
    organization_id: str
    name: str
    role: str
    specialite: Optional[str]
    experience_years: Optional[int]
    certifications: Optional[str]
    cv_url: Optional[str]
    experience_resume: Optional[str] = None

    model_config = {"from_attributes": True}


@router.get("/team", response_model=List[TeamMemberResponse])
def list_team(user: User = Depends(get_auth_user), db: Session = Depends(get_db)):
    return db.query(TeamMember).filter(TeamMember.organization_id == user.organization_id).all()


@router.post("/team", response_model=TeamMemberResponse)
def create_team_member(
    payload: TeamMemberCreate,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    member = TeamMember(organization_id=user.organization_id, **payload.model_dump())
    db.add(member)
    db.commit()
    db.refresh(member)
    return member


@router.patch("/team/{member_id}", response_model=TeamMemberResponse)
def update_team_member(
    member_id: str,
    payload: TeamMemberUpdate,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    member = db.query(TeamMember).filter(
        TeamMember.id == member_id,
        TeamMember.organization_id == user.organization_id,
    ).first()
    if not member:
        raise HTTPException(status_code=404, detail="Membre introuvable")
    for champ, valeur in payload.model_dump(exclude_unset=True).items():
        if valeur is None and champ in {"name", "role"}:
            continue  # colonnes obligatoires : un null n'efface pas
        setattr(member, champ, valeur)
    db.commit()
    db.refresh(member)
    return member


def _date_iso(valeur) -> str | None:
    return valeur.isoformat() if valeur else None


RESERVE_ADMIN = ("La suppression du compte est réservée à l’administrateur de votre entreprise : "
                 "demandez-lui de la faire depuis Paramètres.")
RESERVE_EXPORT = ("L’export des données est réservé à l’administrateur de votre entreprise : "
                  "demandez-lui de le faire depuis Paramètres.")


def _exiger_admin(user: User, refus: str = RESERVE_ADMIN) -> None:
    """Point 74 de DECISIONS.md — supprimer le compte efface TOUTE l'organisation : le geste (et son aperçu, et son
    annulation) est réservé à l'administrateur. Un membre reçoit un 403 qui dit à qui s'adresser."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail=refus)


@router.post("/me/export")
@limiter.limit("5/hour")
def prepare_data_export(
    request: Request,
    taches: BackgroundTasks,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """CGV § 7.3 et 7.4 — l'adresse d'où le navigateur télécharge toutes les données de l'entreprise, valable deux
    minutes. Ouvert à toutes les offres, abonnement terminé compris. L'entreprise en est avertie dans l'appli et par
    e-mail."""
    _exiger_admin(user, RESERVE_EXPORT)
    contenu = export_donnees.preparer(db, user.organization_id)
    log_action(db, user, "compte.export", target_type="organization", target_id=user.organization_id,
               extra={"fichiers": contenu.nombre, "octets": contenu.octets})
    taches.add_task(export_donnees.prevenir, user.organization_id, user.name)
    return {"url": export_donnees.lien(user.organization_id, user.id), "fichiers": contenu.nombre,
            "octets": contenu.octets}


@router.get("/me/suppression")
@limiter.limit("20/minute")
def account_deletion_preview(
    request: Request,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """D23 — ce que le dialogue « Supprimer mon compte » annonce (lu à son ouverture, jamais à chaque page) : immédiate
    sans abonnement payant ; sinon la date de fin de la période payée. Et la demande déjà posée, s'il y en a une."""
    _exiger_admin(user)
    from models.organization import Organization
    from services import resiliation_compte

    org = db.query(Organization).filter(Organization.id == user.organization_id).first()
    if org is None:
        raise HTTPException(status_code=404, detail="Organisation introuvable")
    try:
        fin = resiliation_compte.apercu_fin_de_periode(org)
    except resiliation_compte.ResiliationImpossible:
        raise HTTPException(status_code=502, detail="Le service de paiement n’a pas répondu. Réessayez dans un instant.")
    # P1-3 — demande faite : ce que « Annuler la suppression » reprendrait (un abonnement, et la date du prochain
    # prélèvement), pour que la confirmation le dise.
    reprise = {"abonnement_repris": False, "prochain_prelevement": None}
    if org.suppression_prevue_le is not None:
        try:
            reprise = resiliation_compte.apercu_reprise(
                org, resiliation_compte.abonnements_arretes_par_la_demande(db, org))
        except resiliation_compte.ResiliationImpossible:
            raise HTTPException(status_code=502, detail="Le service de paiement n’a pas répondu. Réessayez dans un instant.")
    return {"immediate": fin is None, "fin_de_periode": _date_iso(fin),
            "suppression_prevue_le": _date_iso(org.suppression_prevue_le),
            "abonnement_repris": reprise["abonnement_repris"],
            "prochain_prelevement": _date_iso(reprise["prochain_prelevement"])}


@router.delete("/me", status_code=200)
@limiter.limit("5/minute")
def delete_my_account(
    request: Request,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """RGPD droit à l'oubli — supprime le compte utilisateur et TOUTES ses données.

    D23 — avec un abonnement payant vivant, la suppression est PROGRAMMÉE à la fin de la période payée (l'abonnement
    s'arrête à l'échéance, l'accès reste ouvert, rien n'est effacé) : `{"deleted": false, "suppression_prevue_le": …}`.
    Sans abonnement payant : immédiate. S-02 — toutes les lignes de l'organisation (services/suppression_compte.py),
    dans une seule transaction ; les fichiers déposés sont effacés du disque après le commit. Détail :
    services/resiliation_compte.py."""
    _exiger_admin(user)
    from models.organization import Organization
    from services import journal_effacements, resiliation_compte

    org_id = user.organization_id
    # S-03 — le fournisseur de paiement d'abord : un échec ne change rien.
    org = db.query(Organization).filter(Organization.id == org_id).first()
    # REVUE-2 P1-1 — une demande déjà enregistrée (2e onglet, double clic, réponse perdue puis « Réessayez ») rend la
    # même réponse sans toucher au fournisseur ni réécrire sa trace.
    if org is not None and org.suppression_prevue_le is not None:
        return {"deleted": False, "suppression_prevue_le": _date_iso(org.suppression_prevue_le)}
    arretes: list[str] = []
    try:
        fin = (resiliation_compte.programmer_ou_resilier(org, arretes, resiliation_compte.abonnements_tentes(db, org))
               if org is not None else None)
    except resiliation_compte.ResiliationImpossible as exc:
        # REVUE-2 P1-1 — l'arrêt a pu être appliqué malgré l'erreur : un réessai saura qu'il vient de cette demande.
        if exc.tentes and org is not None:
            resiliation_compte.noter_tentative(db, org, user.id, exc.tentes)
            db.commit()
        raise HTTPException(status_code=502, detail="L’abonnement n’a pas pu être résilié : rien n’a été supprimé. "
                                                    "Réessayez dans quelques minutes ou écrivez-nous.")
    if fin is not None:
        org.suppression_prevue_le = fin
        # P1-3 — la demande se souvient de ce qu'elle a arrêté (même transaction) : l'annulation ne reprendra que cela.
        resiliation_compte.noter_demande(db, org, user.id, arretes)
        db.commit()
        journal_effacements.inscrire(journal_effacements.COMPTE_DEMANDE, org_id, echeance=fin, abonnements=arretes)
        logger.info("RGPD: suppression du compte programmée — org=%s, le %s", org_id, fin.date().isoformat())
        return {"deleted": False, "suppression_prevue_le": _date_iso(fin)}

    try:
        bilan = resiliation_compte.executer_suppression(db, org_id, racine=UPLOADS_ROOT)
    except Exception:
        logger.exception("RGPD : suppression du compte impossible (org=%s)", org_id)
        raise HTTPException(status_code=500, detail="Le compte n’a pas pu être supprimé. Rien n’a été effacé ; "
                                                    "réessayez dans un instant ou écrivez-nous.")
    return {"deleted": True, "projects_deleted": len(bilan["project_ids"])}


@router.post("/me/annuler-suppression", status_code=200)
@limiter.limit("5/minute")
def cancel_account_deletion(
    request: Request,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """D23 — retire la demande de suppression tant que l'organisation existe (REVUE-2 P0-1 : même après sa date, si
    rien n'a encore été supprimé : la suppression efface l'organisation d'un seul coup). P1-3 : un seul abonnement
    renouvelle de nouveau, parmi ceux que la demande avait elle-même arrêtés (jamais celui que le client avait arrêté
    avant)."""
    _exiger_admin(user)
    from models.organization import Organization
    from services import journal_effacements, resiliation_compte

    org_id = user.organization_id
    org = db.query(Organization).filter(Organization.id == org_id).first()
    if org is None or org.suppression_prevue_le is None:
        raise HTTPException(status_code=409, detail="Aucune suppression du compte n’est prévue.")
    try:
        reprise = resiliation_compte.reprendre_abonnements(
            org, resiliation_compte.abonnements_arretes_par_la_demande(db, org))
    except resiliation_compte.ResiliationImpossible:
        raise HTTPException(status_code=502, detail="L’abonnement n’a pas pu être repris : la suppression reste prévue. "
                                                    "Réessayez dans quelques minutes ou écrivez-nous.")
    org = resiliation_compte.relire_sous_verrou(db, org_id)
    if org is None:
        raise HTTPException(status_code=409, detail="L’annulation est arrivée trop tard : le compte vient d’être supprimé.")
    resiliation_compte.retirer_demande(db, org, "annulee", user.id)
    db.commit()
    journal_effacements.inscrire(journal_effacements.COMPTE_DEMANDE_RETIREE, org_id)
    logger.info("RGPD: suppression du compte annulée — org=%s", org_id)
    return {"suppression_prevue_le": None, "abonnement_repris": reprise["abonnement_repris"],
            "prochain_prelevement": _date_iso(reprise["prochain_prelevement"])}


@router.delete("/team/{member_id}", status_code=204)
def delete_team_member(
    member_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    member = db.query(TeamMember).filter(
        TeamMember.id == member_id,
        TeamMember.organization_id == user.organization_id,
    ).first()
    if not member:
        raise HTTPException(status_code=404, detail="Membre introuvable")
    db.delete(member)
    db.commit()
    # Pas de corbeille pour l'équipe : sans cette ligne, une restauration ferait revenir la personne.
    from services import journal_effacements
    journal_effacements.inscrire(journal_effacements.OBJET_EFFACE, user.organization_id, type_objet="membre",
                                 objet=member_id)
