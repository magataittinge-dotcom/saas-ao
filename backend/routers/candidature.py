"""
Candidature checklist endpoints.

* GET    /{project_id}/checklist                              — read full checklist
* POST   /{project_id}/checklist/{item_id}/upload-completed   — upload a user-filled template
                                                                (source_kind='dce_template')
* POST   /{project_id}/dpgf-upload                            — add a price table the dossier does not ask for
* PUT    /{project_id}/checklist/{item_id}/link               — link an existing vault doc
                                                                (source_kind='vault')
"""
import asyncio
import logging
import uuid
from pathlib import Path
from typing import List, Optional

from fastapi import (
    APIRouter, Depends, File, HTTPException, Request, UploadFile,
)
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from database import get_db, rendre_connexion
from models.checklist_item import ChecklistItem
from models.document import Document
from models.project import TYPE_DPGF, ProjectDocument
from models.user import User
from routers.auth import get_auth_user
from schemas.compliance import ChecklistItemResponse
from services import formulaires_remplis, stockage
from services.checklist_builder import statut_du_depot
from services.file_storage import _safe_filename, nom_depose
from services.upload_validation import RegleDepot, recevoir_fichier

logger = logging.getLogger(__name__)

UPLOADS_ROOT = Path(__file__).parent.parent / "uploads"

# .xlsm et .ods : lus par le serveur depuis 4152bc1 (tableur OpenDocument et classeur à macros) ; le contenu réel est
# contrôlé comme pour .xlsx (archive ZIP, upload_validation).
_COMPLETED_ALLOWED_EXTENSIONS = frozenset({".pdf", ".docx", ".xlsx", ".xlsm", ".xls", ".ods"})
# B8 — ordre de grandeur : une trame remplie et signée (DC1, DC2, AE, DPGF) est
# souvent un scan PDF de 10 à 20 pages, jusqu'à 20-30 Mo en couleur à 300 dpi :
# 50 Mo (plafond inchangé, désormais appliqué avant toute lecture).
_COMPLETED_MAX_SIZE = 50 * 1024 * 1024
_LIGNE_DISPARUE = "Cette pièce n’est plus dans la liste. Rechargez la page."

router = APIRouter()
from services.rate_limit import limiter  # S1.2 — limiter partagé (org-keyed)


@router.post("/{project_id}/checklist/regenerate")
@limiter.limit("10/minute")
def regenerate_checklist(
    request: Request,
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """(Re)génère la checklist depuis les exigences en base — déterministe,
    0 € API. Rétro-compatible : répare les projets analysés avant le
    multi-lots ou dont la génération de fin d'analyse a échoué."""
    _get_project_or_404(project_id, user.organization_id, db)
    from services.checklist_builder import generate_checklist_from_db
    n = generate_checklist_from_db(db, project_id, user.organization_id)
    return {"items": n}


@router.get("/{project_id}/checklist/score")
def get_checklist_score(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """C10 — score de conformité « X/Y pièces conformes » de la checklist.

    Les ⚠️ (warning : présente mais problème) et les expirées ne comptent
    pas conformes ; les non_applicable sortent du dénominateur."""
    from services.ai.checklist_matcher import conformity_score
    from services.checklist_builder import lignes_du_dossier, sync_vault_lines_safe
    _get_project_or_404(project_id, user.organization_id, db)
    sync_vault_lines_safe(db, project_id, user.organization_id)  # B1 : état du jour
    return conformity_score(lignes_du_dossier(db, project_id).all())


@router.get("/{project_id}/checklist", response_model=List[ChecklistItemResponse])
@limiter.limit("240/minute")     # relue après chaque geste de l'écran des pièces
def get_checklist(
    request: Request,
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Checklist typée du dossier ouvert. Filet paresseux : si le projet est analysé
    (des exigences existent) mais qu'aucune checklist n'a
    encore été matérialisée — cas des projets antérieurs au builder ou dont la
    génération de fin d'analyse a échoué — on la génère à la volée (déterministe,
    0 € API) pour que l'utilisateur n'ait JAMAIS à cliquer sur « Générer »."""
    from models.compliance_item import ComplianceItem

    project = _get_project_or_404(project_id, user.organization_id, db)

    has_checklist = db.query(ChecklistItem.id).filter(
        ChecklistItem.project_id == project_id).first() is not None
    if not has_checklist:
        analyzed = db.query(ComplianceItem.id).filter(ComplianceItem.project_id == project_id).first() is not None
        if analyzed:
            from services.checklist_builder import generate_checklist_from_db
            try:
                generate_checklist_from_db(db, project_id, user.organization_id, si_absente=True)
            except Exception:
                logger.exception("Génération paresseuse de la checklist échouée (%s)", project_id)
                db.rollback()

    # B1 — une pièce expirée ou retirée du coffre depuis la génération ne
    # reste pas « Conforme » à l'écran (le ZIP l'écarte).
    from services.checklist_builder import lignes_du_dossier, sync_vault_lines_safe
    sync_vault_lines_safe(db, project_id, user.organization_id)

    return _avec_le_fait_jointe(db, project, lignes_du_dossier(db, project_id).all(), user.organization_id)


def _avec_le_fait_jointe(db: Session, project, items, org_id: str) -> list:
    """« Jointe » à l'écran Vérification, avec la même règle que l'Export : le
    plan du ZIP dit ce qui part (routers/export._plan_du_zip, lignes_lues)."""
    from sqlalchemy.orm import defer
    from models.memoire import MemoireTechnique
    from routers.export import _plan_du_zip, lignes_lues
    project_docs = (db.query(ProjectDocument)
                    .options(defer(ProjectDocument.extracted_text))
                    .filter(ProjectDocument.project_id == project.id).all())
    memoire = db.query(MemoireTechnique).filter(MemoireTechnique.project_id == project.id).first()
    lies = {i.linked_document_id for i in items if i.linked_document_id}
    docs_lies = {d.id: d for d in db.query(Document).filter(
        Document.id.in_(lies), Document.organization_id == org_id,
        Document.deleted_at.is_(None)).all()} if lies else {}
    plan = _plan_du_zip(db, project, org_id, checklist_items=items, project_docs=project_docs,
                        memoire=memoire, docs_par_id=docs_lies, nommer=False)
    return lignes_lues(items, docs_lies, project_docs, plan)


@router.post(
    "/{project_id}/checklist/{item_id}/upload-completed",
    response_model=ChecklistItemResponse,
)
@limiter.limit("10/minute")
async def upload_completed_template(
    request: Request,
    project_id: str,
    item_id: str,
    file: UploadFile = File(...),
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Dépôt d'un formulaire rempli (DC1 signé, acte d'engagement, tableau de prix) sur sa ligne : il remplace le précédent."""
    _get_project_or_404(project_id, user.organization_id, db)
    item = _get_checklist_item_or_404(item_id, project_id, db)

    if item.source_kind != "dce_template":
        raise HTTPException(
            status_code=400,
            detail="Cette pièce ne se remplit pas à partir d’un modèle du dossier : joignez-la depuis le coffre-fort.",
        )

    reponse = await _recevoir_rempli(request, project_id, file, formulaires_remplis.type_de(item), item_id, user, db)
    if reponse is None:
        raise HTTPException(status_code=404, detail=_LIGNE_DISPARUE)
    return reponse


@router.post("/{project_id}/dpgf-upload", response_model=ChecklistItemResponse)
@limiter.limit("10/minute")
async def upload_filled_dpgf(
    request: Request,
    project_id: str,
    file: UploadFile = File(...),
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Dépôt d'un tableau de prix quand le dossier n'en demande pas : il prend sa ligne dans la liste, comme les autres."""
    _get_project_or_404(project_id, user.organization_id, db)
    reponse = await _recevoir_rempli(request, project_id, file, TYPE_DPGF, None, user, db)
    if reponse is None:
        raise HTTPException(status_code=409, detail="Un tableau de prix est déjà déposé dans ce dossier. Rechargez la page pour le voir.")
    return reponse


async def _recevoir_rempli(request: Request, project_id: str, file: UploadFile, type_: str, ligne_id: Optional[str],
                           user: User, db: Session) -> Optional[ChecklistItemResponse]:
    """Reçoit, contrôle et range un formulaire rempli (`formulaires_remplis.deposer`). None : aucune ligne ne l'a pris."""
    from models.organization import Organization
    from services.raison_sociale import raison_sociale_de

    safe_name = nom_depose(Path(file.filename or "").name)  # strip any path components → defeats traversal
    if not safe_name or ".." in safe_name:
        raise HTTPException(status_code=400, detail="Ce nom de fichier n’est pas accepté. Renommez le fichier, puis déposez-le de nouveau.")

    stockage.verifier_avant_depot(db, user.organization_id, request)
    regle = RegleDepot(_COMPLETED_ALLOWED_EXTENSIONS, _COMPLETED_MAX_SIZE, "PDF, DOCX, XLSX, XLSM, XLS ou ODS")
    with await recevoir_fichier(request, file, regle) as recu:
        file_size = recu.taille
        # Store under projects/<id>/completed so file_serve._authorize_path accepts it
        # (it scopes access by reading the second path segment as the project_id).
        stored_name = f"{uuid.uuid4()}_{_safe_filename(safe_name)}"
        rel_path = Path("projects") / project_id / "completed" / stored_name
        abs_path = UPLOADS_ROOT / rel_path
        await recu.enregistrer_sous(abs_path)   # copie hors de la boucle

    org = db.get(Organization, user.organization_id)
    raison_sociale, siret = raison_sociale_de(org, db), getattr(org, "siret", None)

    def ranger() -> Optional[ChecklistItemResponse]:    # dans un fil : lecture du fichier, puis verrou de la liste
        rendre_connexion(db)                            # la lecture peut durer : la connexion ne l'attend pas
        controle = formulaires_remplis.controler(abs_path, type_, raison_sociale=raison_sociale, siret=siret)
        ligne = formulaires_remplis.deposer(db, project_id, ligne_id, user, url=f"/uploads/{rel_path.as_posix()}",
                                            nom=safe_name, taille=file_size, controle=controle)
        return ChecklistItemResponse.model_validate(ligne) if ligne is not None else None

    reponse = None
    try:
        reponse = await asyncio.to_thread(ranger)
    finally:
        if reponse is None:     # rien n'est rangé : le fichier ne reste pas seul sur le disque
            abs_path.unlink(missing_ok=True)
    return reponse


class ReluBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relu: bool


@router.post("/{project_id}/documents/{doc_id}/relu", status_code=204)
def marquer_relu(
    project_id: str,
    doc_id: str,
    body: ReluBody,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """« Je l'ai relu » : la personne a relu elle-même un formulaire rempli que son contrôle laisse « À relire » (un acte
    d'engagement signé puis scanné n'a pas de texte). Réversible, journalisé ; vise le fichier, jamais celui qui l'a remplacé."""
    from services.audit_logger import log_action
    _get_project_or_404(project_id, user.organization_id, db)
    if not formulaires_remplis.marquer_relu(db, project_id, doc_id, body.relu):
        raise HTTPException(status_code=404, detail="Ce fichier n’est plus dans le dossier : la liste des pièces a changé.")
    log_action(db, user, "formulaire.relu" if body.relu else "formulaire.a_relire",
               target_type="project_document", target_id=doc_id, extra={"project_id": project_id})


class LinkVaultDocBody(BaseModel):
    document_id: str


@router.put(
    "/{project_id}/checklist/{item_id}/link",
    response_model=ChecklistItemResponse,
)
def link_vault_document(
    project_id: str,
    item_id: str,
    body: LinkVaultDocBody,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Link a vault Document to a checklist item (source_kind='vault')."""
    _get_project_or_404(project_id, user.organization_id, db)
    item = _get_checklist_item_or_404(item_id, project_id, db)

    if item.source_kind != "vault":
        raise HTTPException(
            status_code=400,
            detail="Cette pièce se remplit à partir du modèle fourni dans le dossier, pas d’un document du coffre-fort.",
        )

    # B1 — un document supprimé du coffre ne se lie plus (il ne partirait pas
    # dans le ZIP alors que la ligne le dirait présent).
    doc = db.query(Document).filter(
        Document.id == body.document_id,
        Document.organization_id == user.organization_id,
        Document.deleted_at.is_(None),
    ).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document du coffre-fort introuvable.")

    if item.linked_document_id not in (None, doc.id):
        item.effacer_depot()        # la signature confirmée était celle de l'autre pièce
    item.linked_document_id = doc.id
    item.marquer_depose(user)
    item.status = _vault_doc_status(doc, item.document_type_required)
    db.commit()
    db.refresh(item)
    return item


class ChecklistItemPatch(BaseModel):
    """Manual overrides on a checklist item.

    `status='non_applicable'` lets the user mark an exigence as N/A without
    having to attach a doc — useful when the IA is over-zealous. `details`
    receives the user's free-form comment (kept for export traceability)."""
    status: Optional[str] = None  # one of CHECKLIST_STATUSES + 'non_applicable'
    details: Optional[str] = None
    unlink: Optional[bool] = False  # pièce du coffre seulement ; un formulaire rempli se retire par DELETE /documents/{id}
    # C12 — « Je confirme avoir signé » : demandé seulement quand
    # checklist_matcher.signature_requise le dit (RC qui l'exige, DSH)
    signature_confirmed: Optional[bool] = None


@router.patch(
    "/{project_id}/checklist/{item_id}",
    response_model=ChecklistItemResponse,
)
def patch_checklist_item(
    project_id: str,
    item_id: str,
    payload: ChecklistItemPatch,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Manual overrides: mark N/A, edit comment, or detach a linked doc."""
    _get_project_or_404(project_id, user.organization_id, db)
    item = _get_checklist_item_or_404(item_id, project_id, db)

    allowed_statuses = {
        "present", "manquant", "expire", "expiration_proche", "warning", "non_applicable",
    }
    if payload.signature_confirmed is not None:
        item.signature_confirmed = payload.signature_confirmed
    if payload.status is not None:
        if payload.status not in allowed_statuses:
            raise HTTPException(
                status_code=400,
                detail="Ce statut n’est pas reconnu. Rechargez la page, puis choisissez-en un dans la liste.",
            )
        item.status = payload.status

    if payload.details is not None:
        item.details = payload.details[:500]

    if payload.unlink and item.linked_document_id:
        item.linked_document_id = None
        item.effacer_depot()
        if item.status == "present":
            item.status = "manquant"

    db.commit()
    db.refresh(item)
    return item


class NonConcerneBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    non_concerne: bool


@router.post(
    "/{project_id}/checklist/{item_id}/non-concerne",
    response_model=ChecklistItemResponse,
)
def marquer_non_concerne(
    project_id: str,
    item_id: str,
    body: NonConcerneBody,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """B2 §7 n°8 — « Non concerné » (pièce conditionnelle : DC4 « le cas
    échéant », habilitation « si groupement »…) : persisté, exclu du score,
    réversible, journalisé comme la confirmation des exigences. Repris, le
    statut revient aux faits : pièce du coffre liée, ou trame déposée."""
    _get_project_or_404(project_id, user.organization_id, db)
    item = _get_checklist_item_or_404(item_id, project_id, db)
    if item.document_group == "synorix":
        raise HTTPException(status_code=400,
                            detail="Pièce rédigée par Synorix à l’étape Rédiger.")
    if body.non_concerne:
        item.status = "non_applicable"
    elif item.status == "non_applicable":
        item.status = _statut_des_faits(item, user.organization_id, db)
    db.commit()
    from services.audit_logger import log_action
    log_action(db, user, "checklist.non_concerne" if body.non_concerne else "checklist.concerne",
               target_type="checklist_item", target_id=item_id,
               extra={"project_id": project_id, "piece": item.document_type_required})
    db.refresh(item)
    return item


def _statut_des_faits(item: ChecklistItem, org_id: str, db: Session) -> str:
    """Statut d'une pièce d'après ce qui existe vraiment : document du coffre
    lié (de l'org, non supprimé, jugé à la date du jour) ou trame déposée."""
    if item.source_kind == "vault":
        doc = db.query(Document).filter(
            Document.id == item.linked_document_id,
            Document.organization_id == org_id,
            Document.deleted_at.is_(None),
        ).first() if item.linked_document_id else None
        return _vault_doc_status(doc, item.document_type_required) if doc else "manquant"
    depose = item.completed_project_doc
    return statut_du_depot(depose) if depose is not None else "manquant"


# ── Helpers ──────────────────────────────────────────────────────────────────

# R11 — source UNIQUE (filtre org + soft-delete) ; fini les 7 copies.
from services.project_access import get_owned_project as _get_project_or_404


def _get_checklist_item_or_404(item_id: str, project_id: str, db: Session) -> ChecklistItem:
    item = db.query(ChecklistItem).filter(
        ChecklistItem.id == item_id,
        ChecklistItem.project_id == project_id,
    ).first()
    if not item:
        raise HTTPException(status_code=404, detail=_LIGNE_DISPARUE)
    return item


# Source unique du mapping statut coffre → statut checklist (C10 compris) :
# services/ai/checklist_matcher._vault_doc_status
from services.ai.checklist_matcher import _vault_doc_status  # noqa: E402
