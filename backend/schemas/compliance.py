import logging
import re
from datetime import date, datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, BeforeValidator, computed_field, field_serializer, field_validator, model_validator

from schemas.marche import Texte, texte

logger = logging.getLogger(__name__)

# Anciennes notes du logiciel dans le nom d'une pièce : « Pouvoir (2 exigences du RC regroupées) », « Mémoire technique —
# généré par Synorix à l'étape Mémoire » (puis « — rédigé par Synorix à l'étape Rédiger »). Le serveur ne les écrit plus
# (services/checklist_builder.py, 12/11/2026) ; les pièces enregistrées avant les portent encore : elles sont retirées ici,
# au seul endroit où le nom sort, et l'écran n'a plus à les corriger.
_NOTE_REGROUPEMENT = re.compile(r"\s*\(\d+ exigences? du RC regroupées?\)")
_NOTE_SYNORIX = re.compile(r"\s+[—–-]\s+(?:généré|rédigé) par Synorix à l['’]étape \w+\s*$")


def sans_note_regroupement(texte: Optional[str]) -> Optional[str]:
    return _NOTE_SYNORIX.sub("", _NOTE_REGROUPEMENT.sub("", texte)).strip() if texte else texte


def formulaire_a_relire(ligne) -> bool:
    """B7 — règle unique de « À relire » (ligne de checklist en base ou réponse) : un formulaire rempli déposé que le
    contrôle n'a pas pu relier à l'entreprise (PDF sans la raison sociale ni le SIRET du profil, scan sans texte), ou un
    tableau de prix dont une ligne est à revoir ; pourquoi : ``motif``. Jamais bloquant : le fichier part dans le ZIP.
    Lue par GET /checklist, la réponse du dépôt et GET /export/detail : les écrans Pièces et Export disent la même chose."""
    return (ligne.source_kind == "dce_template" and bool(ligne.completed_project_doc_id)
            and ligne.status == "warning")


class ComplianceItemResponse(BaseModel):
    id: str
    project_id: str
    exigence_text: str
    source_document: Optional[str]
    source_page: Optional[int]
    source_excerpt: Optional[str]
    status: str
    category: str
    priority: str
    suggestion_ia: Optional[str]
    lot: Optional[str] = None   # '_commun' | 'lotN' | None (legacy)
    created_at: datetime

    model_config = {"from_attributes": True}


class TableauDePrix(BaseModel):
    """Contrôle de forme d'un tableau de prix rempli (`services/dpgf_checker.check_dpgf`), sans avis sur un prix."""
    valid: bool
    warnings: list[str] = []        # à relire
    notes: list[str] = []           # ce qui n'a pas été vérifié ou compté
    total_ht: Optional[float] = None
    nb_lignes: int = 0              # à chiffrer ; 0 : la forme n'est pas vérifiée
    nb_lignes_remplies: int = 0
    nb_lignes_vides: int = 0


class ChecklistItemResponse(BaseModel):
    id: str
    project_id: str
    document_type_required: str
    source_kind: str = "vault"
    linked_document_id: Optional[str] = None
    template_project_doc_id: Optional[str] = None
    completed_project_doc_id: Optional[str] = None
    status: str
    details: Optional[str]
    source_in_rc: Optional[str]
    signature_confirmed: bool = False
    lot: Optional[str] = None   # NULL = pièce commune ; 'lotN' = pièce du lot

    @field_validator("lot")
    @classmethod
    def _dossier_entier(cls, v: Optional[str]) -> Optional[str]:
        return None if v == "all" else v    # lue dans le dossier entier : aucun lot à dire

    @field_validator("details")
    @classmethod
    def _details_sans_note(cls, v: Optional[str]) -> Optional[str]:
        return sans_note_regroupement(v)

    document_group: str = "fournir"  # fournir | completer | synorix | workflow
    # « Jointe » : FAIT vérifié sur le plan du ZIP (routers/export._etat_piece),
    # renseigné par GET /checklist — le fichier part dans le dossier, avec son nom
    # et sa date de fin. « Prêt » demande aussi un statut conforme (rien à
    # confirmer ni à relire) : c'est l'écran qui le dit (lib/statutPiece.ts).
    jointe: bool = False
    piece_nom: Optional[str] = None
    valable_jusqu_au: Optional[date] = None
    # Le formulaire (ou le tableau de prix) rempli déposé sur la ligne, « À relire » compris : son nom de fichier.
    depot_nom: Optional[str] = None
    # Pourquoi il est « À relire » (`ChecklistItem.motif`) ; `details` est le nom de la pièce, que le dépôt ne change pas.
    motif: Optional[str] = None
    tableau: Optional[TableauDePrix] = None     # le tableau de prix déposé : ses lignes, son total, ce qui est à relire
    # « Déposé le … par … » : instant UTC (sérialisé avec « Z ») et nom de l'auteur.
    depose_le: Optional[datetime] = None
    depose_par: Optional[str] = None
    # D'où la ligne a été lue dans le RC : document, page, article, exigence d'origine.
    source_document: Optional[str] = None
    source_page: Optional[int] = None
    source_article: Optional[str] = None
    source_exigence_id: Optional[str] = None

    model_config = {"from_attributes": True}

    @field_serializer("depose_le")
    def _depose_le_utc(self, v: Optional[datetime]) -> Optional[str]:
        # colonne naïve = UTC ; le « Z » laisse l'écran dater dans le fuseau de Paris
        return None if v is None else v.replace(tzinfo=None).isoformat() + "Z"

    @computed_field
    @property
    def obligation(self) -> str:
        """« obligatoire » | « si_concerne » | « facultatif » (lecture du RC,
        checklist_matcher.lire_obligation)."""
        from services.ai.checklist_matcher import lire_obligation
        return lire_obligation(self)

    @computed_field
    @property
    def phase(self) -> str:
        """« depot » | « attribution » (checklist_matcher.lire_phase)."""
        from services.ai.checklist_matcher import lire_phase
        return lire_phase(self)

    @computed_field
    @property
    def signature_required(self) -> bool:
        """« Je confirme avoir signé » demandé pour cette pièce ? Règle unique
        côté serveur (checklist_matcher.signature_requise) : DC1, DC2, DUME et
        AE seulement si l'extrait du RC l'exige."""
        from services.ai.checklist_matcher import signature_requise
        return signature_requise(self)

    @computed_field
    @property
    def a_relire(self) -> bool:
        """B7 — formulaire rempli déposé mais à relire avant le dépôt (PDF sans la raison sociale ni le SIRET du
        profil, scan sans texte, tableau de prix à relire) : pourquoi, dans ``motif``. Jamais bloquant."""
        return formulaire_a_relire(self)


SourceKind = Literal["vault", "dce_template"]
ExpectedTemplateType = Literal[
    "dc1_template",
    "dc2_template",
    "acte_engagement_template",
    "dpgf_template",
    "bpu_template",
    "dqe_template",
    "cadre_reponse",
    "attestation_visite_template",
]
RequirementCategory = Literal[
    "candidature", "offre", "technique", "planning", "criteres_notation"
]
RequirementPriority = Literal["obligatoire", "souhaitée"]
_EnMinuscules = BeforeValidator(lambda v: v.strip().lower() if isinstance(v, str) else v)


class RequirementFromAI(BaseModel):
    """A single requirement extracted by the IA from a DCE document. A field outside this schema takes its default value
    (`DCEAnalyzer._validate_requirements`): only a requirement without a text is dropped."""

    exigence: Annotated[str, BeforeValidator(texte)]
    source_document: Texte = None
    source_page: Optional[int] = None
    source_excerpt: Texte = None
    category: Annotated[RequirementCategory, _EnMinuscules] = "offre"
    priority: Annotated[RequirementPriority, _EnMinuscules] = "obligatoire"
    source_kind: SourceKind = "vault"
    expected_template_type: Optional[ExpectedTemplateType] = None

    model_config = {
        # Tolerate extra keys if the AI sends them — we just ignore them.
        "extra": "ignore",
    }

    @model_validator(mode="after")
    def _coherence_check(self) -> "RequirementFromAI":
        # Mismatch warnings — don't fail, just log so we can spot bad outputs.
        if self.source_kind == "dce_template" and self.expected_template_type is None:
            logger.warning("RequirementFromAI: source_kind='dce_template' but expected_template_type is null — "
                           "keeping dce_template, downstream matcher will warn")
        elif self.source_kind == "vault" and self.expected_template_type is not None:
            logger.warning("RequirementFromAI: source_kind='vault' but expected_template_type=%r — "
                           "clearing expected_template_type", self.expected_template_type)
            object.__setattr__(self, "expected_template_type", None)
        return self
