from pydantic import BaseModel
from typing import Optional
from datetime import datetime

from schemas.compliance import ChecklistItemResponse


class ExportSummary(BaseModel):
    # Export « 0/N » (décision du 25/10) : exigences relevées, avec leur extrait
    # retrouvé, confirmées par l'utilisateur — jamais « couvertes ».
    compliance_total: int
    compliance_confirmed: int
    compliance_with_source: int
    checklist_total: int
    checklist_present: int
    has_memoire: bool


class ComplianceExportItem(BaseModel):
    id: str
    exigence_text: str
    category: str
    priority: str
    status: str   # « couvert » = confirmée par l'utilisateur (STATUT_CONFIRMEE)
    groupe: str   # candidature | offre_technique | execution (services/exigences)
    source_document: Optional[str] = None
    source_page: Optional[int] = None
    source_verifiee: bool = False   # extrait retrouvé mot pour mot dans le DCE

    model_config = {"from_attributes": True}


class PieceZipExport(BaseModel):
    """Une pièce du ZIP, telle qu'elle y part (même plan que l'archive)."""
    dossier: str          # 01_Candidature | 02_Offre | 3_ANNEXES
    nom: str
    genre: str            # coffre | complete | memoire | annexe
    document_projet_id: Optional[str] = None   # formulaire rempli : aperçu possible


class ProjectDocumentExportItem(BaseModel):
    id: str
    file_name: str
    type: str
    pdf_preview_url: Optional[str] = None

    model_config = {"from_attributes": True}


class MemoireExportInfo(BaseModel):
    version: int
    generated_at: datetime
    sections_count: int
    estimated_pages: int
    # Passages « [À COMPLÉTER : … ] » restant dans le texte : l'écran dit « N passages à compléter ».
    passages_a_completer: int = 0


class ExportDetail(BaseModel):
    # Summary counts — voir ExportSummary
    compliance_total: int
    compliance_confirmed: int
    compliance_with_source: int
    checklist_total: int
    checklist_present: int
    has_memoire: bool

    # Detailed items
    compliance_items: list[ComplianceExportItem]
    checklist_items: list[ChecklistItemResponse]
    project_documents: list[ProjectDocumentExportItem] = []
    pieces_zip: list[PieceZipExport] = []   # exactement ce que le ZIP contient
    memoire_info: Optional[MemoireExportInfo] = None
    # C13b — convention de nommage détectée dans le RC (template), sinon None
    naming_convention: Optional[str] = None
