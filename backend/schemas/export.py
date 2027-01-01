from pydantic import BaseModel
from typing import Literal, Optional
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
    dossier: str          # 01_Candidature | 02_Offre | 03_Annexes
    nom: str
    genre: str            # coffre | complete | acheteur | cadre | memoire | planning | annexe
    document_projet_id: Optional[str] = None   # formulaire rempli, cahier de l'acheteur : aperçu possible


class ProjectDocumentExportItem(BaseModel):
    id: str
    file_name: str
    type: str
    pdf_preview_url: Optional[str] = None

    model_config = {"from_attributes": True}


class SourceLimite(BaseModel):
    document: Optional[str] = None
    page: Optional[int] = None
    extrait: Optional[str] = None


class ChapitreLimite(BaseModel):
    id: str
    nom: str
    pages: int
    avec: list[str] = []                     # les autres chapitres que cette limite borne ensemble (« Partie limitée à 2 pages »)


class LimiteDuTout(BaseModel):
    pages: int
    conseil: bool
    precision: str
    source: Optional[SourceLimite] = None


class LimitePages(BaseModel):
    """La longueur fixée au mémoire (`services/limite_pages.py`) ; sans source quand c'est l'entreprise qui l'a choisie."""
    pages: int
    conseil: bool
    precision: str
    source: Optional[SourceLimite] = None
    chapitres: list[ChapitreLimite] = []     # l'acheteur limite ceux-ci ; `pages` en fait le total, ou redit celle de `en_tout`
    en_tout: Optional[LimiteDuTout] = None   # celle qu'il fixe aussi à tout le mémoire


class CaracteresImposes(BaseModel):
    """La police et la taille que l'acheteur demande (`services/caracteres.py`), et que le Word du mémoire suit."""
    police: str
    corps: float
    source: SourceLimite


class NoteAPart(BaseModel):
    """Une note que le règlement veut à côté du mémoire, avec sa limite de pages (`services/limite_des_notes.py`)."""
    nom: str
    pages: int
    limite: LimitePages
    depassement: Optional[str] = None        # « « Mémoire environnemental » : 10 pages pour 8 au plus »


class LongueurMemoire(BaseModel):
    """La longueur du Word face à celle qu'il doit tenir : la même pour Rédiger, la relecture et l'export."""
    pages: int                               # toutes celles du Word
    pages_comptees: int                      # celles que l'acheteur compte : sa limite laisse parfois de côté la garde ou le sommaire
    limite_pages: Optional[LimitePages] = None      # celle que le mémoire suit : celle du dossier, sauf choix de l'entreprise
    limite_dossier: Optional[LimitePages] = None
    depassement: Optional[str] = None        # « 25 pages pour 20 au plus » ; None : le mémoire tient dans la limite
    caracteres: Optional[CaracteresImposes] = None      # None : rien n'est demandé, ou le mémoire est écrit dans le cadre de l'acheteur
    notes: list[NoteAPart] = []              # celles que le dossier en tire, quand l'acheteur limite leurs pages
    dessins_retires: list[str] = []          # « la page de garde », « la carte » : ce que le Word laisse de côté quand la limite est très courte


class CadreAcheteur(BaseModel):
    """Le cadre de mémoire que l'acheteur donne à remplir, et si le mémoire remis y est écrit."""
    documents: list[str]                     # un, ou un par critère ; `rempli` faux : ceux qui n'ont pas pu l'être
    rempli: bool
    a_completer: list[str] = []              # ce que l'entreprise y écrira elle-même : les mots de l'acheteur devant la place laissée
    # « choix » : l'entreprise garde la mise en page habituelle ; « format » : ni Word ni texte LibreOffice ; « titres » : le cadre n'a pas
    # tous les chapitres du mémoire ; « ouverture » : le fichier ne s'ouvre pas
    raison: Optional[Literal["choix", "format", "titres", "ouverture"]] = None


class MemoireExportInfo(LongueurMemoire):
    version: int
    generated_at: datetime
    sections_count: int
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
    naming_longueur: Optional[int] = None      # le nombre de caractères que le règlement accorde au nom d'un fichier
    naming_lot: bool = False                   # le règlement veut le numéro du lot dans chaque nom
    naming_archive: bool = False               # le règlement nomme l'archive d'après le SIREN de l'entreprise
    sans_word: Optional[str] = None            # la phrase du règlement pour laquelle une pièce déposée en Word part en PDF
