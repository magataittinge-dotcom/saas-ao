import re
from datetime import date, datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, BeforeValidator, Field, computed_field, field_serializer, field_validator

from schemas.marche import Texte, texte
from services.pieces_demandees import OU_DEVIS, modele_de_l_acheteur, piece_lue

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


class CadreDeReponse(BaseModel):
    """Le cadre de réponse en tableur, une fois le mémoire écrit (`services/cadre_tableur.py`)."""
    remplies: int                   # les questions qui renvoient au mémoire
    restantes: list[str] = []       # celles auxquelles l'entreprise répond elle-même


class FormulairePrerempli(BaseModel):
    """Ce que Synorix écrit d'avance dans un formulaire Word de l'acheteur (`services/formulaires_preremplis.py`)."""
    remplis: list[str] = []             # « raison sociale », « adresse »… ; vide : la trame se télécharge telle quelle
    a_renseigner: list[str] = []        # les champs de « Mon entreprise » à remplir pour en écrire davantage
    lot_a_ecrire: Optional[str] = None  # le lot ouvert, quand l'acte d'engagement de l'acheteur n'a aucune place pour lui
    avance_a_cocher: Optional[bool] = None      # sans réponse à la case de l'avance, l'acheteur écrit qu'il y lira une renonciation


class TotauxAVerifier(BaseModel):
    """Les lignes que le total du tableau vierge de l'acheteur oublie, ou compte deux fois (`services/additions_des_prix.py`)."""
    phrases: list[str] = []


class TableauPropose(BaseModel):
    """Ce que porte le tableau de prix que Synorix prépare quand le dossier n'a pas de trame (`services/tableau_vierge.py`)."""
    ouvrages: int = 0         # lignes lues dans le cahier des charges ; 0 : le tableau sort avec des lignes vides
    quantites: int = 0        # celles dont le cahier des charges dit la quantité
    options: int = 0


class MontantOffre(BaseModel):
    """Le total des tableaux de prix déposés, et s'il est écrit dans l'acte d'engagement (`services/montant_offre.py`)."""
    total_ht: float
    tableaux: list[str]
    ecrit: bool


class FormatDemande(BaseModel):
    """Le format que l'acheteur demande pour un tableau de prix (`services/format_des_prix.py`), et ce qui reste à joindre."""
    formats: list[Literal["tableur", "pdf"]] = []               # demandés, tous
    souhaite: Optional[Literal["tableur", "pdf"]] = None        # apprécié en plus
    exclu: Optional[Literal["tableur", "pdf"]] = None           # refusé en toutes lettres
    document: Optional[str] = None
    page: Optional[int] = None
    reste: Optional[Literal["tableur", "pdf"]] = None           # l'autre version, une fois la première déposée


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
    # Ce que l'analyse a lu du moment et de la condition : dit à l'écran par `phase` et `obligation`.
    quand: Optional[str] = Field(default=None, exclude=True)
    condition: Optional[str] = Field(default=None, exclude=True)

    @field_validator("lot")
    @classmethod
    def _dossier_entier(cls, v: Optional[str]) -> Optional[str]:
        return None if v == "all" else v    # lue dans le dossier entier : aucun lot à dire

    @field_validator("details")
    @classmethod
    def _details_sans_note(cls, v: Optional[str]) -> Optional[str]:
        return sans_note_regroupement(v)

    document_group: str = "fournir"  # fournir | completer | synorix | workflow
    avec_l_offre: bool = False       # rangée dans 02_Offre, et non avec la candidature (routers/export.PlanZip)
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
    modele_annexe: Optional[str] = None         # la pièce de l'acheteur dont une annexe est ce formulaire (GET /checklist/{id}/modele)
    cadre: Optional[CadreDeReponse] = None      # le cadre de réponse de l'acheteur, rempli de renvois au mémoire
    cadres: list[str] = []                      # les fichiers Word de l'acheteur où s'écrit le mémoire, sur sa ligne (GET /checklist)
    tableau: Optional[TableauDePrix] = None     # le tableau de prix déposé : ses lignes, son total, ce qui est à relire
    montants: Optional[dict] = Field(None, exclude=True)        # les nombres de l'acte d'engagement déposé : jamais envoyés
    montants_en_lettres: list[float] = []                       # ceux qu'aucun nombre n'y redit (`services/montant_en_lettres.py`)
    montant_offre: Optional[MontantOffre] = None                # sur l'acte d'engagement (GET /checklist, GET /export/detail)
    format_demande: Optional[FormatDemande] = None              # celui du tableau de prix (GET /checklist, GET /export/detail)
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
    def attestation_preparee(self) -> bool:
        """L'acheteur demande d'attester qu'on accepte son dossier, sans donner de modèle : Synorix en prépare la page."""
        from services.attestation_acceptation import demandee
        return (self.document_group, self.document_type_required) == ("completer", "autre") and not (
            self.template_project_doc_id or self.modele_annexe) and demandee(self.details)

    @computed_field
    @property
    def modele_acheteur(self) -> bool:
        """Le règlement impose le modèle de l'acheteur : le formulaire national ne se propose pas à sa place."""
        return self.source_kind == "dce_template" and modele_de_l_acheteur(self.source_in_rc) and not (self.details or "").endswith(OU_DEVIS)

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
    def signature_demandee(self) -> bool:
        """Le règlement veut signé ce tableau de prix, ce mémoire ou ce pouvoir : dit sur sa ligne, sans case à cocher."""
        from services.signature_demandee import a_rendre_signee
        return a_rendre_signee(self.document_type_required, self.source_in_rc)

    @computed_field
    @property
    def a_relire(self) -> bool:
        """B7 — formulaire rempli déposé mais à relire avant le dépôt (PDF sans la raison sociale ni le SIRET du
        profil, scan sans texte, tableau de prix à relire) : pourquoi, dans ``motif``. Jamais bloquant."""
        return formulaire_a_relire(self)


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
    piece: Annotated[Optional[dict], BeforeValidator(piece_lue)] = None      # None : l'IA n'en a rien dit (passe 2, oubli)

    model_config = {
        # Tolerate extra keys if the AI sends them — we just ignore them.
        "extra": "ignore",
    }
