import json

from pydantic import AfterValidator, BaseModel, Field, StringConstraints, field_validator, model_validator
from schemas.organization import MAX_TEXTE_PROFIL
from services.visuels.limites import GANTT_DUREE_MAX, GANTT_MAX_PHASES, GANTT_TOTAL_MAX
from typing import Annotated, List, Optional, Any, Literal
from datetime import date, datetime

# Champs de profil éditables au pre-flight (C9a), avec leur longueur maximale — alignés sur les clés du
# company_block du générateur. Toute autre clé est rejetée (422). Les quatre premiers ont une colonne à leur taille,
# où la case « mettre à jour mon profil » les range ; tous partent dans le prompt (S-17).
PROFILE_OVERRIDE_FIELDS = {
    "nom": 255, "gerant_nom": 255, "gerant_titre": 255, "zone_intervention": 500,
    **dict.fromkeys(("historique", "activites", "organigramme_description", "moyens_informatiques", "vehicules",
                     "materiel"), MAX_TEXTE_PROFIL),
}
MEMOIRE_MAX = 1_000_000          # caractères : plus de 300 pages. Le relire, en compter les pages et l'écrire en Word se fait dans l'API.
_Identifiant = Annotated[str, StringConstraints(max_length=64)]
_Nom = Annotated[Optional[str], Field(max_length=255)]
_Texte = Annotated[Optional[str], Field(max_length=MAX_TEXTE_PROFIL)]


class GanttPhase(BaseModel):
    """Phase du planning des travaux, bornée (voir services.visuels.limites). Sans semaine de début, elle suit la précédente."""
    nom: str = Field(min_length=1, max_length=200)
    duree_semaines: int = Field(ge=1, le=GANTT_DUREE_MAX)
    debut_semaine: Optional[int] = Field(default=None, ge=1, le=GANTT_TOTAL_MAX)


def _total_gantt_borne(phases: Optional[List[GanttPhase]]) -> Optional[List[GanttPhase]]:
    fin = 0
    for p in phases or ():
        fin = (p.debut_semaine or fin + 1) + p.duree_semaines - 1
        if fin > GANTT_TOTAL_MAX:
            raise ValueError(f"Le planning ne peut pas dépasser {GANTT_TOTAL_MAX} semaines au total.")
    return phases


PhasesGantt = Annotated[List[GanttPhase], Field(max_length=GANTT_MAX_PHASES), AfterValidator(_total_gantt_borne)]


class MemoireGenerateRequest(BaseModel):
    nb_ouvriers: Optional[int] = None
    delai: _Nom = None
    interlocuteur_id: Optional[_Identifiant] = None
    particularites: _Texte = None
    chef_chantier_nom: _Nom = None
    chef_chantier_qualification: _Nom = None
    conducteur_travaux_nom: _Nom = None
    conducteur_travaux_qualification: _Nom = None
    materiel_specifique: _Texte = None
    visite_le: Optional[str] = Field(default=None, max_length=10)       # AAAA-MM-JJ : la visite du site, si l'entreprise l'a faite
    # C9a — pre-flight : overrides locaux + sélection de références + propagation
    profile_overrides: Optional[dict] = None
    reference_ids: Optional[List[_Identifiant]] = Field(default=None, max_length=1000)
    update_profile: bool = False
    # C8a — option « inclure un organigramme du chantier » (rangée dans
    # variables → relue par l'export DOCX)
    include_organigramme: bool = False
    # BONUS — phases du Gantt [{nom, duree_semaines, debut_semaine}]
    # et annexes du coffre à joindre au ZIP (les deux rangés dans variables)
    gantt_phases: Optional[PhasesGantt] = None
    annexe_document_ids: Optional[List[_Identifiant]] = Field(default=None, max_length=1000)

    @field_validator("visite_le")
    @classmethod
    def _un_jour(cls, v):
        try:
            return v and date.fromisoformat(v).isoformat()
        except ValueError:
            raise ValueError("La date de la visite du site s'écrit AAAA-MM-JJ.") from None

    @field_validator("profile_overrides")
    @classmethod
    def _validate_override_keys(cls, v):
        if v is None:
            return v
        unknown = v.keys() - PROFILE_OVERRIDE_FIELDS.keys()
        if unknown:
            raise ValueError(
                f"Champs de profil inconnus : {', '.join(sorted(unknown))}. "
                f"Autorisés : {', '.join(sorted(PROFILE_OVERRIDE_FIELDS))}"
            )
        for champ, valeur in v.items():
            if valeur is not None and not isinstance(valeur, str):
                raise ValueError(f"« {champ} » doit être un texte.")
            if valeur and len(valeur) > PROFILE_OVERRIDE_FIELDS[champ]:
                raise ValueError(f"« {champ} » dépasse {PROFILE_OVERRIDE_FIELDS[champ]} caractères.")
        return v


class MemoireUpdateRequest(BaseModel):
    content_json: Any

    @field_validator("content_json")
    @classmethod
    def _memoire_bien_forme(cls, v: Any) -> Any:
        """1.8 — n'enregistre qu'un mémoire complet et bien formé (préambule
        texte, parties A/B/C en objets de textes). Un envoi abîmé ou partiel est
        refusé (422) au lieu d'écraser le mémoire enregistré."""
        if not isinstance(v, dict):
            raise ValueError("Le mémoire doit être un objet.")
        for cle in ("preambule", "partie_a", "partie_b", "partie_c"):
            if cle not in v:
                raise ValueError(f"Le mémoire envoyé ne contient pas « {cle} ».")
        if not isinstance(v["preambule"], str):
            raise ValueError("Le préambule doit être un texte.")
        for partie in ("partie_a", "partie_b", "partie_c"):
            bloc = v[partie]
            if not isinstance(bloc, dict) or not all(isinstance(t, str) for t in bloc.values()):
                raise ValueError(f"« {partie} » doit contenir des textes.")
        if len(json.dumps(v, ensure_ascii=False)) > MEMOIRE_MAX:
            raise ValueError("Le mémoire dépasse un million de caractères.")
        return v


class Information(BaseModel):
    """Une réponse à ce que le mémoire demande : « suppléant du chef de chantier » → « Paul Durand »."""
    model_config = {"extra": "forbid"}
    information: str = Field(min_length=1, max_length=300)
    texte: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class InformationsRequest(BaseModel):
    model_config = {"extra": "forbid"}
    reponses: List[Information] = Field(min_length=1, max_length=100)


class PlanningRequest(BaseModel):
    """Le planning des travaux d'un mémoire déjà rédigé ; aucune phase : il n'en porte plus."""
    model_config = {"extra": "forbid"}
    phases: PhasesGantt


class MiseEnPageRequest(BaseModel):
    """Le mémoire dans le cadre de l'acheteur, ou dans la mise en page habituelle."""
    model_config = {"extra": "forbid"}
    cadre: bool


class EtatSectionRequest(BaseModel):
    """E3 — l'état d'une partie, choisi par le patron : « Rédigée » ou « À refaire ». Rien d'autre."""
    model_config = {"extra": "forbid"}
    etat: Literal["redigee", "a_refaire"]


class PassageRewriteRequest(BaseModel):
    """C9b — réécriture ciblée d'un passage sélectionné dans l'éditeur."""
    passage: str
    action: Any  # validé ci-dessous contre ACTIONS (message d'erreur clair)
    instruction: Optional[str] = Field(default=None, max_length=1000)

    @field_validator("passage")
    @classmethod
    def _passage_not_empty(cls, v):
        from services.ai.passage_rewriter import MAX_PASSAGE_CHARS
        if not (v or "").strip():
            raise ValueError("Le passage sélectionné est vide.")
        if len(v) > MAX_PASSAGE_CHARS:
            raise ValueError(
                f"Passage trop long ({len(v)} caractères, max {MAX_PASSAGE_CHARS}) — "
                "sélectionnez un passage plus court."
            )
        return v

    @field_validator("action")
    @classmethod
    def _action_known(cls, v):
        from services.ai.passage_rewriter import ACTIONS
        if v not in ACTIONS:
            raise ValueError(f"Action inconnue : {v!r}. Actions : {', '.join(sorted(ACTIONS))}")
        return v

    @model_validator(mode="after")
    def _insister_needs_instruction(self):
        if self.action == "insister" and not (self.instruction or "").strip():
            raise ValueError("L'action « insister » nécessite une consigne (champ instruction).")
        return self


class MemoireResponse(BaseModel):
    id: str
    project_id: str
    lot: str                       # « lot1 » ; vide : le dossier entier
    content_json: Any
    version: int
    generated_at: datetime
    variables: Optional[Any]
    is_reference_template: bool
    docx_export_url: Optional[str]
    titre: Optional[str] = None    # celui de la page de garde ; GET seulement

    model_config = {"from_attributes": True}
