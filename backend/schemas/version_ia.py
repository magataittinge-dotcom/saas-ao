"""La fiche d'une version de modèle d'IA : la forme d'une fiche de `config/modeles_ia.py`, écrite par la veille dans la
table `versions_ia` et relue par `services/ai/modeles.py`. Une fiche illisible n'est jamais servie."""
from typing import Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field


class Prix(BaseModel):
    """Dollars par million de jetons ; les facteurs du cache multiplient le prix d'entrée."""
    model_config = ConfigDict(extra="forbid")
    entree: float = Field(gt=0, le=1000)
    sortie: float = Field(gt=0, le=1000)
    facteur_lecture_cache: float = Field(gt=0, le=1)
    facteur_ecriture_cache: float = Field(ge=1, le=3)


class Palier(Prix):
    au_dela_de_jetons: int = Field(gt=0)


class FicheModele(Prix):
    famille: str = Field(min_length=1, max_length=40)
    sorti_le: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    palier: Optional[Palier] = None
    temperature_acceptee: bool = False
    reflexion: Union[Literal["effort"], dict[str, str], None] = "effort"
