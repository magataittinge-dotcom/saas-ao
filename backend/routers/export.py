import io
import json
import logging
import os
import re
import tempfile
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional
from pathlib import Path as FilePath
from urllib.parse import quote
import mimetypes
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse, FileResponse
from services.rate_limit import limiter
from sqlalchemy.orm import Session, defer, joinedload

from database import get_db, rendre_connexion
from models.user import User
from models.project import TYPE_AE, TYPE_DPGF, TYPES_GRILLES_DE_PRIX, ProjectDocument
from models.compliance_item import ComplianceItem, STATUT_CONFIRMEE
from models.checklist_item import ChecklistItem
from models.memoire import MemoireTechnique
from services.chrono import chronometre, lot_du_projet
from services.docx_exporter import compter_passages_a_completer
from services.raison_sociale import nom_entreprise_effectif
from schemas.compliance import ChecklistItemResponse
from schemas.export import ExportSummary, ExportDetail, ComplianceExportItem, MemoireExportInfo, PieceZipExport, ProjectDocumentExportItem
from routers.auth import get_auth_user
from services.checklist_builder import lignes_du_dossier, recaler_lignes_coffre
from services.heure_paris import aujourdhui
from services.pdf_export import PdfConversionError, docx_to_pdf, soffice_available
from services.sans_accents import sans_accents

logger = logging.getLogger(__name__)

# R27 (recette du 2/11) — pages annoncées à l'export. Mesuré sur les deux mémoires réels de Gueux (43 et 46 pages
# de PDF) : ~450 mots de texte par page de corps, plus la page de garde et le sommaire. On compte les mots des
# seuls textes (ni les noms de clés, ni les clés internes « _… »).
_MOTS_PAR_PAGE = 450
_PAGES_GARDE_ET_SOMMAIRE = 2


def _textes_memoire(valeur):
    if isinstance(valeur, str):
        yield valeur
    elif isinstance(valeur, dict):
        for cle, v in valeur.items():
            if not str(cle).startswith("_"):
                yield from _textes_memoire(v)
    elif isinstance(valeur, list):
        for v in valeur:
            yield from _textes_memoire(v)


def pages_estimees(content_json: dict) -> int:
    mots = sum(len(t.split()) for t in _textes_memoire(content_json or {}))
    return _PAGES_GARDE_ET_SOMMAIRE + round(mots / _MOTS_PAR_PAGE)


UPLOADS_ROOT = FilePath(__file__).parent.parent / "uploads"

router = APIRouter()


def _memoire_info(db: Session, memoire: Optional[MemoireTechnique], organization_id: str) -> Optional[MemoireExportInfo]:
    """Les comptes du mémoire (sections, pages, passages à compléter) : UNE source pour le détail d'export et pour Rédiger."""
    if not memoire:
        return None
    from models.organization import Organization
    org_obj = db.query(Organization).filter(Organization.id == organization_id).first()
    cj = memoire.content_json or {}
    sections = 1  # preambule
    for part_key in ("partie_a", "partie_b", "partie_c"):
        part = cj.get(part_key, {})
        if isinstance(part, dict):
            sections += sum(1 for v in part.values() if v)
    return MemoireExportInfo(
        version=memoire.version,
        generated_at=memoire.generated_at,
        sections_count=sections,
        estimated_pages=pages_estimees(cj),
        passages_a_completer=compter_passages_a_completer(
            cj, raison_sociale_vide=not nom_entreprise_effectif(org_obj, db)),
    )


@router.get("/{project_id}/export/memoire-info", response_model=Optional[MemoireExportInfo])
def get_export_memoire_info(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Les seuls comptes du mémoire que lit Rédiger (« N passages à compléter », le nombre de pages) : les mêmes que
    `memoire_info` du détail d'export, sans les exigences, la checklist ni les pièces (Rédiger lisait 194 Ko de détail
    pour deux nombres). `null` sans mémoire. Projet d'une autre organisation : 404."""
    _get_project_or_404(project_id, user.organization_id, db)
    memoire = db.query(MemoireTechnique).filter(MemoireTechnique.project_id == project_id).first()
    return _memoire_info(db, memoire, user.organization_id)


@router.get("/{project_id}/export/detail", response_model=ExportDetail)
def get_export_detail(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Detailed export data for the verification dashboard."""
    project = _get_project_or_404(project_id, user.organization_id, db)

    # Exigences du DOSSIER exporté (tronc commun + lot sélectionné), comme
    # l'écran Analyse — avant : celles de tous les lots du projet.
    from services.exigences import groupe_de_categorie, requete_exigences_du_dossier
    compliance_items = (
        requete_exigences_du_dossier(db, project)
        .order_by(ComplianceItem.category, ComplianceItem.created_at)
        .all()
    )
    checklist_items = lignes_du_dossier(db, project_id).options(joinedload(ChecklistItem.deposant)).all()   # sans requête par ligne
    memoire = db.query(MemoireTechnique).filter(MemoireTechnique.project_id == project_id).first()
    # Textes extraits non lus (seul celui du RC sert, chargé à la demande plus bas).
    project_docs = (db.query(ProjectDocument)
                    .options(defer(ProjectDocument.extracted_text))
                    .filter(ProjectDocument.project_id == project_id).all())

    # Une seule requête pour toutes les pièces liées (avant : une par ligne de la liste).
    from models.document import Document
    lies = {i.linked_document_id for i in checklist_items if i.linked_document_id}
    docs_lies = {}
    if lies:
        # Filtre org (S2.3) : ne jamais exposer le nom d'un Document d'une
        # autre org via un linked_document_id périmé/forgé.
        docs_lies = {d.id: d for d in db.query(Document).filter(
            Document.id.in_(lies),
            Document.organization_id == user.organization_id,
            Document.deleted_at.is_(None),
        ).all()}
    # B1 — pièces du coffre jugées à la date du jour, comme dans le ZIP.
    # Recalage en mémoire ; écrit après la construction de la réponse (un
    # commit plus tôt rechargerait chaque ligne une par une).
    recalees = recaler_lignes_coffre(checklist_items, docs_lies)
    # Même plan que le ZIP : « Jointe » et la liste des pièces disent ce qui part.
    plan = _plan_du_zip(db, project, user.organization_id, checklist_items=checklist_items,
                        project_docs=project_docs, memoire=memoire, docs_par_id=docs_lies)
    checklist_export = lignes_lues(checklist_items, docs_lies, project_docs, plan)

    # Mémoire info
    memoire_info = _memoire_info(db, memoire, user.organization_id)

    # Project documents list for preview
    project_docs_export = [
        ProjectDocumentExportItem(
            id=d.id,
            file_name=d.file_name,
            type=d.type or "autre",
            pdf_preview_url=d.pdf_preview_url,
        )
        for d in project_docs
    ]

    # C13b — convention de nommage du RC (signalée dans l'UI d'export)
    from services.export_naming import detect_naming_convention
    rc_doc = next(
        (d for d in project_docs if (d.type or "") == "rc" and d.extracted_text
         and not d.extracted_text.startswith("[document volumineux")),
        None,
    )
    convention = detect_naming_convention(rc_doc.extracted_text) if rc_doc else None

    # Export « 0/N » (décision du 25/10) : N exigences relevées, combien ont
    # leur extrait retrouvé dans le DCE, M confirmées par l'utilisateur — plus
    # de « couvertes » (jamais posé par Synorix).
    detail = ExportDetail(
        compliance_total=len(compliance_items),
        compliance_confirmed=sum(1 for i in compliance_items if i.status == STATUT_CONFIRMEE),
        compliance_with_source=sum(1 for i in compliance_items if i.source_excerpt),
        checklist_total=len(checklist_items),
        checklist_present=sum(1 for i in checklist_items if i.status == "present"),
        has_memoire=memoire is not None,
        compliance_items=[
            ComplianceExportItem(
                id=i.id, exigence_text=i.exigence_text, category=i.category,
                priority=i.priority, status=i.status,
                groupe=groupe_de_categorie(i.category),
                source_document=i.source_document, source_page=i.source_page,
                source_verifiee=bool(i.source_excerpt),
            )
            for i in compliance_items
        ],
        checklist_items=checklist_export,
        project_documents=project_docs_export,
        pieces_zip=[
            PieceZipExport(dossier=e.dossier, nom=e.nom, genre=e.genre,
                           document_projet_id=e.document_projet_id)
            for e in plan.entrees
        ],
        memoire_info=memoire_info,
        naming_convention=convention["template"] if convention else None,
    )
    if recalees:
        try:
            db.commit()
        except Exception:
            logger.exception("Recalage des pièces du coffre non enregistré (%s)", project_id)
            db.rollback()
    return detail


@router.get("/{project_id}/export/summary", response_model=ExportSummary)
def get_export_summary(
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    project = _get_project_or_404(project_id, user.organization_id, db)

    from services.exigences import requete_exigences_du_dossier
    compliance_items = requete_exigences_du_dossier(db, project).all()
    checklist_items = lignes_du_dossier(db, project_id).all()
    memoire = db.query(MemoireTechnique).filter(MemoireTechnique.project_id == project_id).first()

    return ExportSummary(
        compliance_total=len(compliance_items),
        compliance_confirmed=sum(1 for i in compliance_items if i.status == STATUT_CONFIRMEE),
        compliance_with_source=sum(1 for i in compliance_items if i.source_excerpt),
        checklist_total=len(checklist_items),
        checklist_present=sum(1 for i in checklist_items if i.status == "present"),
        has_memoire=memoire is not None,
    )


@router.get("/{project_id}/export/docx")
@limiter.limit("20/minute")
@chronometre("export", lot=lot_du_projet)
def export_docx(
    request: Request,
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    project = _get_project_or_404(project_id, user.organization_id, db)

    memoire = db.query(MemoireTechnique).filter(MemoireTechnique.project_id == project_id).first()
    if not memoire:
        raise HTTPException(status_code=404, detail="Mémoire non généré")

    from models.organization import Organization
    org = db.query(Organization).filter(Organization.id == user.organization_id).first()

    # Point 7 — SOURCE UNIQUE : même builder complet que /memoire/export-docx
    # (page de garde, organigramme, carte, logo). Le builder nu laissait le
    # bouton de l'étape Export produire un docx sans page de garde ni images.
    from routers.memoire import build_project_memoire_docx
    from services.pdf_export import docx_numerote
    docx_bytes = build_project_memoire_docx(project, memoire, org, db)

    filename = f"Memoire_Technique_{project.name.replace(' ', '_')}.docx"
    ascii_name = filename.encode("ascii", errors="replace").decode("ascii")
    utf8_name = quote(filename, safe="")
    rendre_connexion(db)  # avant l'envoi (FastAPI ≥ 0.118, cf. database.py) et avant LibreOffice
    docx_bytes = docx_numerote(docx_bytes)   # sommaire numéroté ; LibreOffice occupé ou absent : tel quel
    return StreamingResponse(
        io.BytesIO(docx_bytes),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{utf8_name}"},
    )


@router.get("/{project_id}/export/zip")
@limiter.limit("10/minute")
@chronometre("export", lot=lot_du_projet)
def export_zip(
    request: Request,
    project_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """
    Export a ZIP containing ONLY the deliverables produced by the company.
    Never includes originals from the DCE (RC, CCAP, CCTP, blank templates).

    Contents:
      - 01_Candidature/ : vault documents linked via checklist (jamais une
                          pièce expirée ou supprimée — B1)
                          + ProjectDocuments flagged is_user_completed=True
      - 02_Offre/       : Memoire_technique.docx
                          + user-completed offer documents (AE complété, tableaux de prix remplis)
    """
    project = _get_project_or_404(project_id, user.organization_id, db)
    from models.document import Document

    memoire = db.query(MemoireTechnique).filter(MemoireTechnique.project_id == project_id).first()
    project_docs = (db.query(ProjectDocument)
                    .options(defer(ProjectDocument.extracted_text))
                    .filter(ProjectDocument.project_id == project_id).all())
    checklist_items = lignes_du_dossier(db, project_id).all()
    linked_doc_ids = {ci.linked_document_id for ci in checklist_items if ci.linked_document_id}
    docs_par_id = {
        # Filtre org (S2.3) : seuls les Documents de l'org appelante entrent
        # dans le ZIP, même si un linked_document_id pointe ailleurs.
        d.id: d for d in db.query(Document).filter(
            Document.id.in_(linked_doc_ids),
            Document.organization_id == user.organization_id,
            Document.deleted_at.is_(None),
        ).all()
    } if linked_doc_ids else {}

    # Même plan que l'écran Export (pieces_zip) : ce qui est listé est ce qui part.
    plan = _plan_du_zip(db, project, user.organization_id, checklist_items=checklist_items,
                        project_docs=project_docs, memoire=memoire, docs_par_id=docs_par_id)
    root = plan.racine
    warnings: list[str] = list(plan.avertissements)

    # T5 — l'archive est assemblée sur DISQUE (fichier temp), pas en RAM :
    # plusieurs livrables volumineux × exports concurrents saturaient la mémoire.
    tmp = tempfile.NamedTemporaryFile(prefix="synorix_zip_", suffix=".zip", delete=False)
    tmp_path = tmp.name

    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            for entree in plan.entrees:
                if entree.genre != "memoire":
                    zf.write(entree.chemin, f"{root}/{entree.dossier}/{entree.nom}")
                    continue
                # C13a — le PDF est la version dépôt par défaut ; conversion
                # impossible → DOCX (jamais de ZIP sans mémoire).
                from routers.memoire import build_project_memoire_docx
                docx_bytes = build_project_memoire_docx(project, memoire, plan.org, db)
                if entree.nom.endswith(".pdf"):
                    try:
                        zf.writestr(f"{root}/{entree.dossier}/{entree.nom}", docx_to_pdf(docx_bytes))
                        continue
                    except PdfConversionError as exc:
                        logger.warning("PDF mémoire indisponible pour le ZIP : %s", exc)
                warnings.append(
                    "Mémoire fourni en Word (conversion PDF indisponible sur ce serveur)"
                )
                zf.writestr(f"{root}/{entree.dossier}/Memoire_technique.docx", docx_bytes)

            # R28 (recette du 2/11) : plus de dossier vide créé d'office ; un dossier n'existe que s'il contient
            # un fichier (l'écran dit déjà quelles pièces ne sont pas dans le dossier).

        tmp.flush()
        tmp.close()
    except BaseException:
        try:
            tmp.close()
        except Exception:
            pass
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise

    zip_filename = f"{root}.zip"
    ascii_zip = zip_filename.encode("ascii", errors="replace").decode("ascii")
    utf8_zip = quote(zip_filename, safe="")
    headers = {
        "Content-Disposition": f"attachment; filename=\"{ascii_zip}\"; filename*=UTF-8''{utf8_zip}",
        "X-Export-Warnings": json.dumps(warnings),
    }

    from services.audit_logger import log_action
    log_action(
        db, user, "export.zip",
        target_type="project", target_id=project_id,
        extra={
            "project_name": project.name,
            "lot": project.selected_lot,
            "warnings_count": len(warnings),
            "size_bytes": os.path.getsize(tmp_path),
        },
    )

    def _stream_and_cleanup():
        """Streame l'archive par blocs depuis le disque puis la supprime."""
        try:
            with open(tmp_path, "rb") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    yield chunk
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

    rendre_connexion(db)  # avant l'envoi (FastAPI ≥ 0.118, cf. database.py)
    return StreamingResponse(_stream_and_cleanup(), media_type="application/zip", headers=headers)


# ── Plan du ZIP : une seule source pour l'archive ET pour l'écran Export ─────
# Décision du 25/10 (point 3) : « Jointe » est un fait vérifiable — le fichier
# part dans le ZIP. Le plan dit exactement ce qui part : l'écran le liste
# (pieces_zip), export_zip l'écrit. Jamais un original du DCE.

@dataclass
class EntreeZip:
    dossier: str                       # 01_Candidature | 02_Offre | 3_ANNEXES
    nom: str                           # nom final dans le dossier
    genre: str                         # coffre | complete | memoire | annexe
    chemin: Optional[FilePath] = None  # fichier sur disque ; None : mémoire généré à l'export
    document_id: Optional[str] = None          # Document.id (coffre, annexe)
    document_projet_id: Optional[str] = None   # ProjectDocument.id (formulaire rempli)


@dataclass
class PlanZip:
    racine: str
    org: object = None
    entrees: list = field(default_factory=list)
    avertissements: list = field(default_factory=list)
    coffre_joint: dict = field(default_factory=dict)   # Document.id → EntreeZip
    projet_joint: dict = field(default_factory=dict)   # ProjectDocument.id → EntreeZip


# Un formulaire rempli se range d'après sa ligne : l'offre (prix, engagement, cadre de réponse), sinon la candidature.
_TYPES_DE_L_OFFRE = TYPES_GRILLES_DE_PRIX | {TYPE_AE, "cadre_reponse"}


def _plan_du_zip(db: Session, project, org_id: str, *, checklist_items, project_docs,
                 memoire, docs_par_id: dict, nommer: bool = True) -> PlanZip:
    """Ce que le ZIP contient, dans l'ordre : ce que porte la liste des pièces (ordre du RC ; pièce du coffre, jamais
    expirée, ou formulaire rempli, chacun UNE fois même lié à deux lignes ; rien pour « Non concerné »), mémoire,
    annexes. Un fichier absent du serveur n'est pas listé : il est signalé « à redéposer »."""
    from models.document import Document
    from models.organization import Organization
    from services.export_naming import apply_convention, detect_naming_convention
    from services.vault_classifier import effective_expiry_date, is_document_expired

    org = db.query(Organization).filter(Organization.id == org_id).first()
    org_name = (nom_entreprise_effectif(org, db) if org else "") or "Entreprise"
    # C13b — convention de nommage du RC ; inutile quand seul le CONTENU du
    # plan compte (écran Vérification : nommer=False, le texte du RC n'est pas lu).
    rc_doc = next(
        (d for d in project_docs if (d.type or "") == "rc" and d.extracted_text
         and not d.extracted_text.startswith("[document volumineux")),
        None,
    ) if nommer else None
    convention = detect_naming_convention(rc_doc.extracted_text) if rc_doc else None
    lot_segment = project.selected_lot or (project.selected_lot_name or "lot").split("—")[0].strip()
    lot_suffix = "_" + _sanitize(project.selected_lot_name) if project.selected_lot_name else ""
    date_str = f"{aujourdhui():%Y%m%d}"
    plan = PlanZip(racine=f"Reponse_AO_{_sanitize(project.name)}{lot_suffix}_{date_str}", org=org)
    vus: dict[str, int] = {}
    signales: set[str] = set()

    def _piece_arcname(counter: int, original_name: str) -> str:
        """Numérotation ordre RC + convention du RC si détectée."""
        stem = FilePath(original_name).stem
        ext = FilePath(original_name).suffix
        if convention:
            named = apply_convention(convention["template"], lot=lot_segment,
                                     entreprise=org_name, piece=stem)
            return f"{counter:02d}_{named}{ext}"
        return f"{counter:02d}_{original_name}"

    def _signaler(cle: str, texte: str) -> None:
        if cle not in signales:
            signales.add(cle)
            plan.avertissements.append(texte)

    def _ajouter(dossier, nom_voulu, file_url, genre, cle, nom_affiche, **ids):
        chemin = _chemin_local(file_url)
        if chemin is None or not chemin.exists():
            _signaler(cle, f"{nom_affiche} : fichier introuvable sur le serveur — à redéposer")
            return None
        entree = EntreeZip(dossier, _nom_dans_zip(dossier, nom_voulu, chemin, vus), genre, chemin, **ids)
        plan.entrees.append(entree)
        return entree

    def _hors_dossier(doc) -> bool:
        """B1 — jamais une pièce du coffre expirée (date de fin jugée aujourd'hui)."""
        if not is_document_expired(doc):
            return False
        fin = effective_expiry_date(doc.type, doc.expiry_date, doc.issued_date)
        quand = f" (fin de validité le {fin.strftime('%d/%m/%Y')})" if fin else ""
        _signaler(doc.id, f"{doc.file_name} : à renouveler{quand} — laissée hors du dossier")
        return True

    # ── Les pièces de la liste, dans l'ordre du RC. Un formulaire que la liste ne porte plus (version remplacée) reste ici.
    formulaires = {d.id: d for d in project_docs if d.is_user_completed}
    compteur = 0
    for ci in sorted(checklist_items,
                     key=lambda c: c.rc_position if c.rc_position is not None else 999_999):
        if ci.status == "non_applicable":
            continue
        doc = docs_par_id.get(ci.linked_document_id)
        rempli = formulaires.get(ci.completed_project_doc_id)
        if doc and doc.id not in plan.coffre_joint and doc.id not in signales and not _hors_dossier(doc):
            entree = _ajouter("01_Candidature", _piece_arcname(compteur + 1, doc.file_name),
                              doc.file_url, "coffre", doc.id, doc.file_name, document_id=doc.id)
            if entree:
                compteur += 1
                plan.coffre_joint[doc.id] = entree
        if rempli and rempli.id not in plan.projet_joint:
            offre = ci.document_type_required in _TYPES_DE_L_OFFRE
            entree = _ajouter("02_Offre" if offre else "01_Candidature",
                              rempli.file_name if offre else _piece_arcname(compteur + 1, rempli.file_name),
                              rempli.file_url, "complete", rempli.id, rempli.file_name, document_projet_id=rempli.id)
            if entree:
                compteur += not offre
                plan.projet_joint[rempli.id] = entree

    # ── 02_Offre : mémoire technique, généré à l'export (PDF ; Word sans LibreOffice)
    if memoire:
        nom = "Memoire_technique.pdf" if soffice_available() else "Memoire_technique.docx"
        plan.entrees.append(EntreeZip("02_Offre", nom, "memoire"))
    else:
        plan.avertissements.append("Mémoire technique : à rédiger à l’étape Rédiger")

    # ── 3_ANNEXES : pièces du coffre cochées au pré-vol (ownership org) ──────
    annexe_ids = list(((memoire.variables if memoire else None) or {}).get(
        "annexe_document_ids") or [])
    if annexe_ids:
        for doc in db.query(Document).filter(
            Document.id.in_(annexe_ids),
            Document.organization_id == org_id,
            Document.deleted_at.is_(None),
        ).all():
            if not _hors_dossier(doc):
                _ajouter("3_ANNEXES", doc.file_name, doc.file_url, "annexe", f"annexe-{doc.id}",
                         doc.file_name, document_id=doc.id)

    # ── Ce que l'acheteur demande de remplir, et qui n'est pas déposé
    plan.avertissements += _a_deposer(checklist_items, {d.id: d.file_name for d in project_docs}, project.selected_lot)
    return plan


# L'acte d'engagement se dépose complété ; sa signature vient à l'attribution (ATTRI1 ; service-public R17445, F23784).
_A_DEPOSER = {TYPE_AE: ("Acte d'engagement complété", "à joindre"), TYPE_DPGF: ("DPGF remplie", "à déposer"),
              "bpu_template": ("BPU rempli", "à déposer"), "dqe_template": ("DQE rempli", "à déposer")}


def _a_deposer(checklist_items, noms: dict, lot_ouvert: Optional[str]) -> list[str]:
    """« DPGF remplie : à déposer », avec son lot si le dossier en couvre plusieurs, avec le nom du tableau si un lot en a plusieurs."""
    lignes = [c for c in checklist_items if c.document_type_required in _A_DEPOSER and c.status != "non_applicable"]
    nombre = Counter((c.document_type_required, c.lot) for c in lignes)
    textes = []
    for c in lignes:
        if c.completed_project_doc_id:
            continue
        quoi, geste = _A_DEPOSER[c.document_type_required]
        lot = c.lot.replace("lot", "lot ") if c.lot not in (None, "all", lot_ouvert) else None
        tableau = noms.get(c.template_project_doc_id) if nombre[c.document_type_required, c.lot] > 1 else None
        precision = ", ".join(p for p in (lot, tableau) if p)
        textes.append(f"{quoi} ({precision}) : {geste}" if precision else f"{quoi} : {geste}")
    return textes


def _etat_piece(item, docs_par_id: dict, docs_projet: dict, plan: PlanZip):
    """(jointe, nom, valable jusqu'au) d'une ligne de checklist — un FAIT : le
    fichier part dans le ZIP, et une pièce du coffre est valable et datée."""
    from services.vault_classifier import current_document_status, effective_expiry_date
    if (item.source_kind or "vault") == "vault":
        doc = docs_par_id.get(item.linked_document_id) if item.linked_document_id else None
        if doc and doc.id in plan.coffre_joint and current_document_status(doc) in ("valid", "expiring_soon"):
            return True, doc.file_name, effective_expiry_date(doc.type, doc.expiry_date, doc.issued_date)
        return False, None, None
    complet = docs_projet.get(item.completed_project_doc_id) if item.completed_project_doc_id else None
    if complet and complet.id in plan.projet_joint and item.status == "present":
        return True, complet.file_name, None
    return False, None, None


def _fin_validite_liee(item, docs_par_id: dict):
    """Date de fin de validité de la pièce du coffre liée, jointe ou non : pour
    dire « À renouveler — fin de validité le … » (jamais un fichier absent)."""
    if (item.source_kind or "vault") != "vault" or not item.linked_document_id:
        return None
    doc = docs_par_id.get(item.linked_document_id)
    if not doc:
        return None
    from services.vault_classifier import effective_expiry_date
    return effective_expiry_date(doc.type, doc.expiry_date, doc.issued_date)


def lignes_lues(checklist_items, docs_par_id: dict, project_docs, plan: PlanZip) -> list[ChecklistItemResponse]:
    """La liste telle que la lisent Pièces et Déposer : chaque ligne avec le FAIT « jointe », sur le plan du ZIP."""
    docs_projet = {d.id: d for d in project_docs}
    lignes = []
    for item in checklist_items:
        ligne = ChecklistItemResponse.model_validate(item)
        ligne.jointe, ligne.piece_nom, ligne.valable_jusqu_au = _etat_piece(item, docs_par_id, docs_projet, plan)
        ligne.valable_jusqu_au = ligne.valable_jusqu_au or _fin_validite_liee(item, docs_par_id)
        lignes.append(ligne)
    return lignes


def _chemin_local(file_url: Optional[str]) -> Optional[FilePath]:
    """Fichier local d'un /uploads/… (S3 : pas encore géré, cf. B22)."""
    if not file_url or not file_url.startswith("/uploads/"):
        return None
    return UPLOADS_ROOT / file_url.removeprefix("/uploads/")


def _nom_dans_zip(dossier: str, nom_voulu: str, chemin: FilePath, vus: dict) -> str:
    """Nom nettoyé (sans accents ni caractères spéciaux), extension du fichier
    réel, doublons du même dossier suffixés _2, _3…"""
    ext = chemin.suffix
    stem = _sanitize(FilePath(nom_voulu).stem)
    nom = f"{stem}{ext}"
    cle = f"{dossier}/{nom}"
    if cle in vus:
        vus[cle] += 1
        nom = f"{stem}_{vus[cle]}{ext}"
    else:
        vus[cle] = 1
    return nom


# ── Helpers ──────────────────────────────────────────────────────────────────

def _sanitize(name: str) -> str:
    """Normalize filename: remove accents, replace spaces/special chars with underscores."""
    # Replace non-alphanumeric (except dot, hyphen) with underscore
    clean = re.sub(r"[^a-zA-Z0-9.\-]", "_", sans_accents(name))
    # Collapse multiple underscores
    clean = re.sub(r"_+", "_", clean).strip("_")
    return clean or "document"


# ── Document download ────────────────────────────────────────────────────────

@router.get("/{project_id}/documents/{doc_id}/download")
def download_document(
    project_id: str,
    doc_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Download a project document (original file)."""
    _get_project_or_404(project_id, user.organization_id, db)
    doc = db.query(ProjectDocument).filter(
        ProjectDocument.id == doc_id,
        ProjectDocument.project_id == project_id,
    ).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document introuvable")

    file_path = _resolve_local_path(doc.file_url)
    if not file_path or not file_path.exists():
        raise HTTPException(status_code=404, detail="Fichier introuvable sur le serveur")

    media_type = mimetypes.guess_type(doc.file_name)[0] or "application/octet-stream"
    reponse = FileResponse(
        path=str(file_path),
        media_type=media_type,
        filename=doc.file_name,
    )
    rendre_connexion(db)  # avant l'envoi (FastAPI ≥ 0.118, cf. database.py)
    return reponse


@router.get("/{project_id}/documents/{doc_id}/preview")
def preview_document(
    project_id: str,
    doc_id: str,
    user: User = Depends(get_auth_user),
    db: Session = Depends(get_db),
):
    """Preview a project document inline (Content-Disposition: inline)."""
    _get_project_or_404(project_id, user.organization_id, db)
    doc = db.query(ProjectDocument).filter(
        ProjectDocument.id == doc_id,
        ProjectDocument.project_id == project_id,
    ).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document introuvable")

    # Prefer PDF preview if available
    preview_url = doc.pdf_preview_url or doc.file_url
    file_path = _resolve_local_path(preview_url)
    if not file_path or not file_path.exists():
        # Fallback to original file
        file_path = _resolve_local_path(doc.file_url)
    if not file_path or not file_path.exists():
        raise HTTPException(status_code=404, detail="Fichier introuvable sur le serveur")

    media_type = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
    reponse = FileResponse(
        path=str(file_path),
        media_type=media_type,
        headers={"Content-Disposition": f"inline; filename=\"{doc.file_name.encode('ascii', errors='replace').decode('ascii')}\"; filename*=UTF-8''{quote(doc.file_name, safe='')}"},
    )
    rendre_connexion(db)  # avant l'envoi (FastAPI ≥ 0.118, cf. database.py)
    return reponse


def _resolve_local_path(file_url: str) -> FilePath | None:
    """Resolve a /uploads/... URL to a local file path."""
    if not file_url or not file_url.startswith("/uploads/"):
        return None
    rel = file_url.removeprefix("/uploads/")
    return UPLOADS_ROOT / rel


# R11 — source UNIQUE (filtre org + soft-delete) ; fini les 7 copies.
from services.project_access import get_owned_project as _get_project_or_404
