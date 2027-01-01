from pydantic import (
    BaseModel, Field, FieldSerializationInfo, ValidationInfo, computed_field, field_serializer, field_validator, model_validator,
)
from typing import Annotated, Dict, Literal, Optional, List, Any
from datetime import date, datetime

from models.project import STATUTS_OUVERTS

DateDeRemise = Annotated[date, Field(ge=date(2000, 1, 1), le=date(2099, 12, 31))]


# S-17 — longueurs alignées sur les colonnes (projects.name String(500), maitre_ouvrage String(255)) : 422, jamais 500.
class ProjectCreate(BaseModel):
    name: str = Field(max_length=500)
    maitre_ouvrage: Optional[str] = Field(default=None, max_length=255)
    deadline: Optional[DateDeRemise] = None


class ProjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=500)
    status: Optional[Literal[
        "brouillon", "en_cours", "analyzed", "sans_suite", "soumis", "gagné", "perdu",
    ]] = None
    maitre_ouvrage: Optional[str] = Field(default=None, max_length=255)
    # La date de remise et son heure s'envoient ensemble ; une date `null` rend la main au dossier (services/echeance.py).
    deadline: Optional[DateDeRemise] = None
    deadline_heure: Optional[str] = Field(default=None, max_length=5)
    current_step: Optional[int] = Field(default=None, ge=1, le=7)   # R-06 : les étapes du parcours, rien d'autre

    @field_validator("deadline_heure")
    @classmethod
    def _heure_lisible(cls, saisie: Optional[str]) -> Optional[str]:
        from services.critical_fields import parse_heure
        heure = parse_heure(saisie)
        if saisie and saisie.strip() and heure is None:
            raise ValueError("heure illisible")
        return heure

    @model_validator(mode="after")
    def _l_heure_a_sa_date(self):
        if self.deadline_heure and not self.deadline:
            raise ValueError("une heure sans date")
        return self


class UnitesAO(BaseModel):
    """Unités du forfait consommées par cet AO (1 analyse = 1 unité ; 1 mémoire par lot = 1 unité)."""
    analyses: int = 0
    memoires: int = 0


class PiecesAO(BaseModel):
    """Les pièces demandées au dépôt, comptées comme à l'étape Pièces (frontend/src/lib/resumePieces.ts) ; les tableaux de prix à
    part, hors du total. Null pour un AO terminé, ou qui n'a pas encore de liste."""
    total: int
    pretes: int = 0
    a_joindre: int = 0
    a_renouveler: int = 0       # validité passée, ou finie avant la remise
    a_confirmer: int = 0        # date de fin ou signature
    a_relire: int = 0
    tableaux_a_remplir: int = 0
    tableaux_a_relire: int = 0


class AvancementAO(BaseModel):
    """Ce que Mes AO affiche en plus de l'étape : calculé en lot par services/avancement_ao.py, null quand la donnée n'existe pas."""
    unites: UnitesAO
    pieces: Optional[PiecesAO] = None
    plan_valide_le: Optional[datetime] = None
    memoire_ecrit_le: Optional[datetime] = None
    questions: Optional[int] = None         # à poser à l'acheteur pour le lot ouvert ; null tant que rien n'est lu, et une fois déposé


class PieceChangee(BaseModel):
    nom: str
    quoi: Literal["version", "ajout", "type", "retrait"]


class DepuisLAnalyse(BaseModel):
    """Ce qui a changé dans les pièces depuis l'analyse de chaque lot (services/pieces_lues.py) ; un lot à jour n'y est pas."""
    en_lecture: bool            # une pièce que l'analyse lirait est encore à lire : `lots` le dira ensuite
    lots: Dict[str, List[PieceChangee]]


class ProjectResponse(BaseModel):
    id: str
    organization_id: str
    name: str
    status: str
    deadline: Optional[date]
    deadline_heure: Optional[str] = None
    maitre_ouvrage: Optional[str]
    current_step: int
    completed_steps: Optional[dict] = None
    lots_detectes: Optional[List[Any]] = None
    selected_lot: Optional[str] = None
    selected_lot_name: Optional[str] = None
    criteres_jugement: Optional[List[Any]] = None                       # après le lot ouvert, que lit leur filtre
    infos_marche: Optional[Any] = None
    lots_suivis: Optional[Any] = Field(default=None, exclude=True)       # rendus par `mes_lots`
    activite_lots: Optional[List[str]] = Field(default=None, exclude=True)
    processing_status: Optional[str] = None
    processing_progress: Optional[int] = 0
    processing_detail: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    depose_at: Optional[datetime] = None
    # Rempli par la seule liste (GET /projects) ; null ailleurs.
    avancement: Optional[AvancementAO] = None
    # Rempli par les routes qui rendent UN appel d'offres ; null dans la liste.
    depuis_l_analyse: Optional[DepuisLAnalyse] = None
    plan_valide: Optional[bool] = None           # celui du lot ouvert
    # Lu sur le modèle pour calculer l'échéance, jamais renvoyé tel quel.
    critical_fields: Optional[Any] = Field(default=None, exclude=True)

    model_config = {"from_attributes": True}

    @field_validator("criteres_jugement", mode="after")
    @classmethod
    def _criteres_du_lot_ouvert(cls, criteres, info: ValidationInfo):
        from services.exigences_du_lot import criteres_du_lot
        return criteres_du_lot(criteres, info.data.get("selected_lot"), info.data.get("lots_detectes"))

    @field_validator("infos_marche", mode="after")
    @classmethod
    def _infos_a_la_lecture(cls, infos, info: ValidationInfo):
        """Ce que les additifs ont changé : leurs passages se lisent en entier, sans mot coupé (services/extrait.py).
        « Points à éclaircir » enregistrés : les filtres déterministes (extrait tronqué, fait déjà lu, prix) s'appliquent aussi à la
        LECTURE, pour les questions enregistrées avant eux ; celle qui ne vise qu'un autre lot attend qu'on l'ouvre. La base n'est jamais
        réécrite."""
        from services import additifs, points_eclaircir as pe
        from services.exigences_du_lot import question_du_lot
        from services.extrait import extraits_lisibles
        if not isinstance(infos, dict):
            return infos
        if infos.get(additifs.CLE_INFOS):
            infos = {**infos, additifs.CLE_INFOS: extraits_lisibles(infos[additifs.CLE_INFOS])}
        if not isinstance(infos.get(pe.CLE_INFOS), list):
            return infos
        faits = pe.faits_connus(info.data.get("criteres_jugement"), infos)
        regarde = question_du_lot(info.data.get("selected_lot"), info.data.get("lots_detectes"))
        return {**infos, pe.CLE_INFOS: [p for p in pe.normaliser(infos[pe.CLE_INFOS], faits=faits) if regarde(p["question"])]}

    @computed_field
    @property
    def lots_analyses(self) -> List[str]:
        """Les lots déjà analysés (champs critiques posés par lot à la fin de leur lecture) : l'écran Lots les rouvre sans
        les relire (« Ouvrir ce lot », aucune unité). Le dossier entier (« _all ») n'en est pas un."""
        cache = self.critical_fields if isinstance(self.critical_fields, dict) else {}
        return sorted(k for k in cache if k not in ("_all", "all"))   # « all » : ancienne clé du dossier entier

    @computed_field
    @property
    def dossier_lu(self) -> bool:
        """Le lot ouvert (ou le dossier entier) a été analysé : Plan, Rédiger et Déposer ont quelque chose à montrer. Un fait, pas
        une étape : rédiger sans avoir répondu à « Décider » ne le fait pas oublier."""
        from services.lots_suivis import analyse
        return analyse(self, self.selected_lot)

    @computed_field
    @property
    def mes_lots(self) -> List[dict]:
        """Les lots commencés et où chacun en est : [{"id": "lot1", "nom": "Lot 1 — Gros œuvre", "etape": 6, "activite": null}]."""
        from services.lots_suivis import mes_lots
        return mes_lots(self)

    @field_serializer("processing_status", "processing_detail")
    def _du_lot_ouvert(self, valeur, info: FieldSerializationInfo):
        """L'analyse ou la rédaction d'un autre lot ne se montre pas sur celui-ci : `mes_lots` la dit."""
        from services.lots_suivis import occupe_ailleurs
        if not occupe_ailleurs(self):
            return valeur
        return "ready" if info.field_name == "processing_status" else ""

    @computed_field
    @property
    def echeance(self) -> Optional[dict]:
        """1.14 — L'échéance unique de l'AO, la même pour tous les écrans et pour les alertes (services/echeance.py)."""
        from services.echeance import echeance_de
        return echeance_de(self)

    @computed_field
    @property
    def echeance_dossier(self) -> Optional[dict]:
        """La date que donne le dossier, quand l'échéance en est une autre : l'écran la rappelle et propose de la reprendre."""
        from services.echeance import date_du_dossier
        return date_du_dossier(self)


class ProjetDeLaListe(ProjectResponse):
    """Un AO tel que la liste le rend, relue sur chaque page : ce que montrent Mes AO, l'accueil et la recherche, sans les textes du
    dossier (sept huitièmes du poids d'un AO analysé)."""
    criteres_jugement: Optional[List[Any]] = Field(default=None, exclude=True)

    @field_validator("infos_marche", mode="after")
    @classmethod
    def _infos_a_la_lecture(cls, infos, info: ValidationInfo):
        """Les questions d'un AO déposé ne se posent plus : inutile de les relire."""
        return super()._infos_a_la_lecture(infos, info) if info.data.get("status") in STATUTS_OUVERTS else infos

    @field_serializer("lots_detectes")
    def _le_nom_des_lots(self, lots: Optional[List[Any]]):
        return lots and [{k: lot.get(k) for k in ("id", "nom", "hors_consultation") if k != "hors_consultation" or lot.get(k)} for lot in lots if isinstance(lot, dict)]

    @field_serializer("infos_marche")
    def _la_remise_et_l_avis(self, infos: Optional[Any]):
        """La remise et l'additif qui l'a changée, l'avis d'origine."""
        from services import additifs
        if not isinstance(infos, dict):
            return None
        changes = {champ: {"source": {"document": (fait.get("source") or {}).get("document")}}
                   for champ, fait in (infos.get(additifs.CLE_INFOS) or {}).items() if champ in ("date_limite_reponse", "heure_limite_reponse")}
        return {**{cle: infos[cle] for cle in ("date_limite_reponse", "source_avis") if infos.get(cle)},
                **({additifs.CLE_INFOS: changes} if changes else {})}


class ProjectDocumentUpdate(BaseModel):
    type: str = Field(max_length=64)


IdPiece = Annotated[str, Field(max_length=64)]


class PiecesASupprimer(BaseModel):
    pieces: List[IdPiece] = Field(min_length=1, max_length=5000)


class Remplacement(BaseModel):
    ancienne: IdPiece
    nouvelle: IdPiece


class RemplacementPropose(Remplacement):
    dit_par_le_nom: bool = False        # « RC modifié.pdf » et « RC.pdf » : se propose même quand les deux arrivent ensemble


class PiecesARemplacer(BaseModel):
    remplacements: List[Remplacement] = Field(min_length=1, max_length=5000)
