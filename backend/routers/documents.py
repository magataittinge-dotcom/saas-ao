import asyncio
from datetime import date, datetime, timedelta
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File, Form
from services.rate_limit import limiter
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import get_db
from models.user import User
from models.document import Document, DOCUMENT_TYPES, VAULT_CATEGORIES
from models.project import Project, ProjectDocument
from schemas.document import DocumentResponse, DocumentUpdateRequest
from routers.auth import get_auth_user
from services.audit_logger import log_action
from services.file_storage import FileStorage, nom_depose
from services.heure_paris import aujourdhui
from services import depot_cases, depot_controles, journal_effacements, stockage, upload_validation
from services.vault_classifier import (
    category_for_type,
    compute_document_status,
    detect_vault_type,
    effective_expiry_date,
    remplacees,
)

router = APIRouter()
storage = FileStorage()


def _verifier_dates(emise: Optional[date], fin: Optional[date]) -> None:
    """Une année mal tapée (2062) rendrait une pièce prête pour des dizaines d'années. Un jour de marge : il est déjà demain à Nouméa."""
    if emise and emise > aujourdhui() + timedelta(days=1):
        raise HTTPException(status_code=422, detail="La date d’émission de la pièce est dans le futur. Vérifiez l’année.")
    if emise and fin and fin < emise:
        raise HTTPException(status_code=422, detail="La date de fin de la pièce vient avant sa date d’émission.")


@router.get("", response_model=List[DocumentResponse])
def list_documents(
    include_deleted: bool = False,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    q = db.query(Document).filter(Document.organization_id == user.organization_id)
    if not include_deleted:
        q = q.filter(Document.deleted_at.is_(None))
    documents = q.order_by(Document.uploaded_at.desc()).all()
    anciennes = remplacees(documents)
    pieces = [DocumentResponse.model_validate(d) for d in documents]
    for piece in pieces:
        piece.remplacee = piece.id in anciennes
    return pieces


@router.get("/expiring-soon")
def list_expiring_soon(
    days: int = 30,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """List vault documents that are expired or will expire within `days`, once their successor is not in the vault yet.

    Used by the dashboard banner ('3 attestations à renouveler') and by the
    `MARKETING_STRATEGY.md` quick-win 'reminder attestations expirantes'.
    Returns the docs with computed days_left so the UI doesn't have to.
    """
    days = max(1, min(days, 365))
    today = aujourdhui()
    docs = db.query(Document).filter(
        Document.organization_id == user.organization_id,
        Document.deleted_at.is_(None),
    ).all()
    anciennes = remplacees(docs, today)
    datees = [(effective_expiry_date(d.type, d.expiry_date, d.issued_date), d) for d in docs if d.id not in anciennes]
    out = []
    for fin, d in sorted(((fin, d) for fin, d in datees if fin), key=lambda paire: paire[0]):
        days_left = (fin - today).days
        if days_left > days:
            continue
        out.append({
            "id": d.id,
            "type": d.type,
            "file_name": d.file_name,
            "expiry_date": fin.isoformat(),
            "days_left": days_left,
            "status": "expired" if days_left < 0 else "expiring_soon",
            "file_url": d.file_url,
        })
    return {"count": len(out), "items": out}


@router.post("", response_model=DocumentResponse)
@limiter.limit("30/minute")
async def upload_document(
    request: Request,
    file: UploadFile = File(...),
    type: str = Form("autre"),
    issued_date: Optional[str] = Form(None),
    expiry_date: Optional[str] = Form(None),
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    # Dates lues AVANT tout stockage : une date illisible ne laisse plus de
    # fichier orphelin derrière une erreur 500 (B2 §7 n°4, B27).
    try:
        exp_date = date.fromisoformat(expiry_date) if expiry_date else None
        iss_date = date.fromisoformat(issued_date) if issued_date else None
    except ValueError:
        raise HTTPException(status_code=422,
                            detail="Date illisible : format attendu AAAA-MM-JJ.")
    _verifier_dates(iss_date, exp_date)

    # ── Validation d'entrée (S2.4, utilitaire commun B8) : extension →
    # Content-Length et taille reçue → copie plafonnée hors de la boucle →
    # octets magiques. Mauvais type : 415, comme tous les dépôts.
    regle = upload_validation.RegleDepot(
        frozenset(upload_validation.VAULT_ALLOWED_EXTENSIONS),
        upload_validation.VAULT_MAX_UPLOAD_SIZE,
        depot_cases.FORMATS_LISIBLES,
    )
    if upload_validation.extension_of(file.filename or "") in depot_cases.ANCIENS_FORMATS:
        # .doc / .xls : refusés quel que soit leur contenu, comme dans « Mon entreprise » (pas de requalification d'un zip renommé)
        raise HTTPException(status_code=415, detail=depot_cases.MESSAGE_ANCIEN_FORMAT)
    stockage.verifier_avant_depot(db, user.organization_id, request)
    with await upload_validation.recevoir_fichier(request, file, regle) as recu:
        total = recu.taille
        # Mêmes contrôles de contenu que les dépôts de « Mon entreprise » (type réel, macros, ActiveX, modèles externes,
        # anti-bombe) : fonction commune, pas une copie.
        tete = await asyncio.to_thread(lambda: (recu.flux.seek(0), recu.flux.read(1024))[1])
        await asyncio.to_thread(depot_controles.controler_contenu, recu.flux, recu.extension, tete)
        file_url = await storage.upload_stream(
            recu.flux,
            file.filename,
            f"organizations/{user.organization_id}/vault",
            file.content_type,
        )

    # États honnêtes : « valide » = reconnu, et daté s'il doit l'être ; jamais « fichier reçu ».
    # Un type explicite du front prime — traduit s'il vient d'une ligne de
    # checklist (« qualibat_rge » → qualibat / rge) ; sinon classement auto par
    # nom de fichier ; rien de reconnu → unclassified (aucun badge de validité).
    from services.checklist_builder import type_coffre_pour_piece
    nom = nom_depose(file.filename)
    doc_type = type_coffre_pour_piece(type, nom)
    category = "unclassified" if doc_type == "autre" else category_for_type(doc_type)
    status = compute_document_status(doc_type, exp_date, issued_date=iss_date)

    doc = Document(
        organization_id=user.organization_id,
        type=doc_type,
        category=category,
        file_url=file_url,
        file_name=nom,
        issued_date=iss_date,
        expiry_date=exp_date,
        status=status,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    log_action(
        db, user, "vault.upload",
        target_type="document", target_id=doc.id,
        extra={"type": type, "file_name": nom, "size": total},
    )
    return doc


class FromProjectDocRequest(BaseModel):
    project_doc_id: str
    issued_date: Optional[date] = None
    expiry_date: Optional[date] = None


class DismissVaultPromptRequest(BaseModel):
    project_doc_id: str


def _get_owned_project_doc(project_doc_id: str, org_id: str, db: Session) -> ProjectDocument:
    pd = (
        db.query(ProjectDocument)
        .join(Project, Project.id == ProjectDocument.project_id)
        .filter(
            ProjectDocument.id == project_doc_id,
            Project.organization_id == org_id,
        )
        .first()
    )
    if not pd:
        raise HTTPException(status_code=404, detail="Document de projet introuvable")
    return pd


@router.post("/from-project-doc", response_model=DocumentResponse)
@limiter.limit("30/minute")
async def save_project_doc_to_vault(
    request: Request,
    payload: FromProjectDocRequest,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """C16 — coffre-fort progressif : copie un document de projet dans le
    coffre-fort (1 tap depuis le bandeau). Classement auto + statut honnête ;
    le document ne sera plus jamais re-proposé."""
    _verifier_dates(payload.issued_date, payload.expiry_date)
    pd = _get_owned_project_doc(payload.project_doc_id, user.organization_id, db)

    from services.file_storage import UPLOADS_ROOT as _uploads_root
    src = _uploads_root / pd.file_url.removeprefix("/uploads/")
    if not pd.file_url.startswith("/uploads/") or not src.exists():
        raise HTTPException(status_code=404, detail="Fichier source introuvable")

    # B8 — le coffre garde son plafond de documents unitaires ; la pièce est
    # copiée en flux, dans un thread : jamais lue en entier en RAM (un plan de
    # DCE peut peser des centaines de Mo), jamais copiée dans la boucle.
    taille = src.stat().st_size
    if taille > upload_validation.VAULT_MAX_UPLOAD_SIZE:
        raise upload_validation.refus_trop_volumineux(upload_validation.VAULT_MAX_UPLOAD_SIZE)
    stockage.verifier_avant_depot(db, user.organization_id, octets=taille)
    with open(src, "rb") as flux:      # noqa: ASYNC230 (ouverture seule, la copie se fait dans un fil)
        file_url = await storage.upload_stream(
            flux, pd.file_name, f"organizations/{user.organization_id}/vault",
        )

    doc_type = detect_vault_type(pd.file_name)
    category = "unclassified" if doc_type == "autre" else category_for_type(doc_type)
    doc = Document(
        organization_id=user.organization_id,
        type=doc_type,
        category=category,
        file_url=file_url,
        file_name=pd.file_name,
        issued_date=payload.issued_date,
        expiry_date=payload.expiry_date,
        status=compute_document_status(doc_type, payload.expiry_date, issued_date=payload.issued_date),
    )
    db.add(doc)
    pd.vault_prompt_dismissed = True  # enregistré → plus de re-proposition
    db.commit()
    db.refresh(doc)
    log_action(
        db, user, "vault.save_from_project",
        target_type="document", target_id=doc.id,
        extra={"project_doc_id": pd.id, "type": doc_type},
    )
    return doc


@router.post("/vault-prompt/dismiss")
def dismiss_vault_prompt(
    payload: DismissVaultPromptRequest,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """C16 — refus du bandeau : flag no-repropose pour CE document."""
    pd = _get_owned_project_doc(payload.project_doc_id, user.organization_id, db)
    pd.vault_prompt_dismissed = True
    db.commit()
    return {"dismissed": True}


@router.patch("/{doc_id}", response_model=DocumentResponse)
def update_document(
    doc_id: str,
    payload: DocumentUpdateRequest,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Re-classement manuel (catégorie + type + dates) — ownership org vérifié.

    Une date envoyée vide (null) s'efface. Le statut est recalculé honnêtement :
    une date → validité réelle ; pièce à dater sans date → unverified."""
    doc = db.query(Document).filter(
        Document.id == doc_id,
        Document.organization_id == user.organization_id,
        Document.deleted_at.is_(None),
    ).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document introuvable")

    if payload.type is not None:
        if payload.type not in DOCUMENT_TYPES:
            raise HTTPException(status_code=422, detail=f"Type inconnu : {payload.type}")
        doc.type = payload.type
        doc.category = category_for_type(payload.type)
    if payload.category is not None:
        if payload.category not in VAULT_CATEGORIES:
            raise HTTPException(status_code=422, detail=f"Catégorie inconnue : {payload.category}")
        doc.category = payload.category
    dates = {champ: getattr(payload if champ in payload.model_fields_set else doc, champ) for champ in ("issued_date", "expiry_date")}
    if payload.model_fields_set & dates.keys():
        _verifier_dates(dates["issued_date"], dates["expiry_date"])
        doc.issued_date, doc.expiry_date = dates["issued_date"], dates["expiry_date"]

    doc.status = compute_document_status(doc.type, doc.expiry_date, issued_date=doc.issued_date, category=doc.category)
    db.commit()
    db.refresh(doc)
    log_action(
        db, user, "vault.reclassify",
        target_type="document", target_id=doc.id,
        extra={"type": doc.type, "category": doc.category, "status": doc.status},
    )
    return doc


@router.delete("/{doc_id}", status_code=204)
def delete_document(
    doc_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Soft-delete: keep history for compliance/restore."""
    doc = db.query(Document).filter(
        Document.id == doc_id,
        Document.organization_id == user.organization_id,
        Document.deleted_at.is_(None),
    ).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document introuvable")
    doc.deleted_at = datetime.utcnow()
    db.commit()
    journal_effacements.inscrire(journal_effacements.OBJET_SUPPRIME, user.organization_id, type_objet="document",
                                 objet=doc_id, quand=doc.deleted_at)
    log_action(
        db, user, "vault.delete",
        target_type="document", target_id=doc_id,
        extra={"type": doc.type, "file_name": doc.file_name},
    )


@router.post("/{doc_id}/restore", response_model=DocumentResponse)
def restore_document(
    doc_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Restore a soft-deleted vault document."""
    doc = db.query(Document).filter(
        Document.id == doc_id,
        Document.organization_id == user.organization_id,
    ).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document introuvable")
    if not doc.deleted_at:
        raise HTTPException(status_code=400, detail="Document non supprimé")
    doc.deleted_at = None
    db.commit()
    db.refresh(doc)
    journal_effacements.inscrire(journal_effacements.OBJET_RESTAURE, user.organization_id, type_objet="document",
                                 objet=doc_id)
    log_action(
        db, user, "vault.restore",
        target_type="document", target_id=doc_id,
    )
    return doc
