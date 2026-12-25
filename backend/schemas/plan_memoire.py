"""Plan du mémoire : formes acceptées en entrée (Pydantic strict, longueurs bornées).

Les sources, les sous-critères, les exigences et les propositions ne sont JAMAIS acceptés du client : le serveur les
recalcule à chaque lecture."""
from typing import Annotated, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from services.limite_pages import PAGES_MAX
from services.plan_memoire import MAX_PARTIES, MAX_TEXTE_LIBRE, MAX_TITRE

_Identifiant = Annotated[str, StringConstraints(min_length=1, max_length=64)]
_Designation = Annotated[str, StringConstraints(min_length=1, max_length=160)]


class FichePartieIn(BaseModel):
    """La fiche d'une partie. ``None`` = pas touchée : ce que l'écran coche d'avance s'applique, à l'écran comme dans la rédaction ; une
    liste, même vide, est le choix de l'entreprise."""
    model_config = ConfigDict(extra="forbid")
    references: Optional[list[_Identifiant]] = Field(default=None, max_length=50)
    personnes: Optional[list[_Identifiant]] = Field(default=None, max_length=50)
    materiel: Optional[list[_Designation]] = Field(default=None, max_length=50)
    voulu: str = Field(default="", max_length=MAX_TEXTE_LIBRE)


class ChapitrePlanIn(BaseModel):
    """Le chapitre d'une partie, dans un plan qui suit celui de l'acheteur : une de ses rubriques (``att_…``), ou un chapitre que
    l'entreprise a ajouté (``chap_<n>``)."""
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^(?:att_[0-9a-f]{10}|chap_[1-9]\d{0,2})$")
    titre: str = Field(max_length=MAX_TITRE)


class PartiePlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cle: str = Field(min_length=1, max_length=40)
    titre: str = Field(default="", max_length=MAX_TITRE)
    retiree: bool = False
    attendue: Optional[str] = Field(default=None, pattern=r"^att_[0-9a-f]{10}$")
    chapitre: Optional[ChapitrePlanIn] = None
    fiche: FichePartieIn = Field(default_factory=FichePartieIn)


class LongueurIn(BaseModel):
    """La longueur que l'entreprise choisit : ``pages`` au plus (0 : aucune limite). ``dossier`` : la limite du dossier que l'écran montrait
    alors (None : aucune) ; le choix ne vaut que tant que le dossier la dit encore."""
    model_config = ConfigDict(extra="forbid")
    pages: int = Field(ge=0, le=PAGES_MAX)
    dossier: Optional[int] = Field(ge=1, le=PAGES_MAX)


class PlanMemoireIn(BaseModel):
    """``longueur`` absente : elle ne change pas ; None : celle du dossier."""
    model_config = ConfigDict(extra="forbid")
    parties: list[PartiePlanIn] = Field(min_length=1, max_length=MAX_PARTIES)
    longueur: Optional[LongueurIn] = None
