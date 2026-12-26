from pydantic import BaseModel, Field, model_validator
from typing import List, Literal, Optional
from datetime import date, datetime

from schemas.project import RemplacementPropose


class DocumentResponse(BaseModel):
    id: str
    organization_id: str
    type: str
    category: str
    file_url: str
    file_name: str
    issued_date: Optional[date]
    expiry_date: Optional[date]
    status: str
    # La date de fin que Synorix surveille : celle qui est saisie, sinon celle que donne la date d'émission (Kbis : 3 mois).
    valable_jusqu_au: Optional[date] = None
    # La suivante est déjà au coffre-fort (vault_classifier.remplacees) : dite par GET /documents, qui les lit toutes.
    remplacee: bool = False
    uploaded_at: datetime

    model_config = {"from_attributes": True}

    @model_validator(mode="after")
    def _statut_du_jour(self):
        """Statut jugé à la LECTURE : une pièce passe « expirée » (« À renouveler »)
        le jour où sa date de fin passe, sans attendre le job quotidien
        (tasks/check_expiry) — même règle que lui (current_document_status)."""
        from services.vault_classifier import current_document_status, effective_expiry_date
        self.status = current_document_status(self)
        self.valable_jusqu_au = effective_expiry_date(self.type, self.expiry_date, self.issued_date)
        return self


class DocumentUpdateRequest(BaseModel):
    """Re-classement manuel d'un document du coffre-fort (PATCH) : ce qui n'est pas envoyé ne change pas."""
    type: Optional[str] = Field(default=None, max_length=64)
    category: Optional[str] = Field(default=None, max_length=40)
    issued_date: Optional[date] = None
    expiry_date: Optional[date] = None


class ProjectDocumentResponse(BaseModel):
    id: str
    project_id: str
    type: str
    file_url: str
    file_name: str
    file_size: Optional[int] = None
    page_count: Optional[int] = None
    # Audit écart #3 — warning d'extraction par fichier (scanné/corrompu/.doc).
    extraction_warning: Optional[str] = None
    pdf_preview_url: Optional[str] = None
    related_lots: Optional[List[str]] = None
    uploaded_at: datetime
    # C16 — renseigné uniquement dans la réponse d'upload quand le fichier
    # ressemble à un document perso (URSSAF, KBIS…) : {type, category}.
    vault_suggestion: Optional[dict] = None

    model_config = {"from_attributes": True}


class PieceDuDossierResponse(ProjectDocumentResponse):
    en_lecture: bool                    # pas encore lue : son type n'est encore que celui de son nom


class FichierEcarte(BaseModel):
    """Un fichier d'une archive qui n'entre pas au dossier."""
    nom: str
    raison: Literal["format", "vide", "illisible"]      # un format qui n'est pas lu, aucun octet, ou l'ouverture a échoué


class ConstatDepot(BaseModel):
    """Ce qu'un dépôt a trouvé déjà au dossier, et ce qu'il a laissé dehors."""
    deja_presentes: List[str] = []              # noms reçus à l'identique, non ajoutés une seconde fois
    remplacements: List[RemplacementPropose] = []       # même nom et autre contenu, ou un nom qui se dit nouvelle version : l'écran demande
    ecartes: List[FichierEcarte] = []


class PieceDeposeeResponse(ProjectDocumentResponse, ConstatDepot):
    pass
