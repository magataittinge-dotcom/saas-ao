"""La couche de choix des modèles d'IA : seule à lire `config/modeles_ia.py`.

- `modele_pour(role)` : le modèle d'un rôle (variable d'environnement du même nom, sinon le plus récent de sa famille).
- `parametres(role, …)` : les arguments à passer au SDK pour ce rôle (modèle, `temperature` si le modèle l'accepte,
  réflexion dosée ou coupée par `extra_body`, place de la réponse) ; `secours=True` : ceux du modèle qui prend le relais
  (`a_un_secours`). Lu par `services/ai/appels.py`, qui fait tous les appels.
- `tarif(modele, jetons_requete=None)` : les quatre valeurs du tarif, palier de longueur compris.
- `roles_anthropic()` et `palier(modele)` : ce que lit la veille des modèles (`services/ai/veille_modeles.py`).
- `verifier_configuration()` : appelée au démarrage de l'API (`main.py`) ; un modèle sans tarif refuse le démarrage.

Un modèle Anthropic sans tarif n'est jamais accepté : sa dépense échapperait au budget d'IA du jour.
"""
from __future__ import annotations

import copy
import logging
import os
from typing import NamedTuple, Optional

from config import modeles_ia

logger = logging.getLogger(__name__)

ROLE_REDACTION = "MODELE_REDACTION"


class ModeleSansTarif(RuntimeError):
    """Une variable de rôle (ou le fichier lui-même) désigne un modèle absent de `MODELES`."""

    def __init__(self, modele: str, variable: Optional[str] = None):
        self.modele = modele
        self.variable = variable
        if variable:
            message = (f"{variable} désigne « {modele} », qui n'a pas de tarif dans config/modeles_ia.py. "
                       "Ajoutez son tarif ou corrigez la variable.")
        else:
            message = f"Le modèle « {modele} » n'a pas de tarif dans config/modeles_ia.py. Ajoutez son tarif."
        super().__init__(message)


class RoleInconnu(ValueError):
    """Erreur de programmation : le rôle demandé n'existe pas dans `config/modeles_ia.py`."""


class Tarif(NamedTuple):
    """Dollars par million de jetons ; les facteurs du cache multiplient le prix d'entrée."""
    entree: float
    sortie: float
    facteur_lecture_cache: float
    facteur_ecriture_cache: float


def _fiche_role(role: str) -> dict:
    try:
        return modeles_ia.ROLES[role]
    except KeyError:
        raise RoleInconnu(
            f"Rôle de modèle inconnu : {role!r}. Rôles connus : {', '.join(sorted(modeles_ia.ROLES))}."
        ) from None


def _ancien_nom_redaction() -> str:
    """La valeur de `MEMOIRE_MODELE` (réglage Pydantic : lu aussi dans `.env`, posé par les tests sur l'objet)."""
    from config import get_settings
    return (getattr(get_settings(), modeles_ia.ANCIEN_NOM_REDACTION, "") or "").strip()


def _resoudre(role: str) -> tuple[str, str]:
    """(modèle, nom de la variable qui l'a fourni, ou le rôle si aucune ne le force), sans contrôle du tarif."""
    fiche = _fiche_role(role)
    valeur = (os.environ.get(role) or "").strip()
    if valeur:
        return valeur, role
    if role == ROLE_REDACTION:
        ancien = _ancien_nom_redaction()
        if ancien:
            return ancien, modeles_ia.ANCIEN_NOM_REDACTION
    return fiche.get("defaut") or modeles_ia.FAMILLES[fiche["famille"]][0], role


def modele_pour(role: str) -> str:
    """Le modèle du rôle. Lève `RoleInconnu` (rôle absent) ou `ModeleSansTarif` (modèle Anthropic sans tarif)."""
    modele, variable = _resoudre(role)
    if modeles_ia.ROLES[role]["tarif_compte"] and modele not in modeles_ia.MODELES:
        raise ModeleSansTarif(modele, variable)
    return modele


def _releve_de(modele: str) -> Optional[str]:
    """Le modèle qui prend le relais de `modele` : le précédent de sa famille, ou le plus récent s'il était le plus
    ancien (une version forcée par variable, que le fournisseur a retirée). None s'il est seul ou hors des familles."""
    versions = next((v for v in modeles_ia.FAMILLES.values() if modele in v), (modele,))
    releve = [*versions, versions[0]][versions.index(modele) + 1]
    return releve if releve != modele else None


def a_un_secours(role: str) -> bool:
    return _releve_de(modele_pour(role)) is not None


def parametres(role: str, temperature: Optional[float] = None, *, sortie: Optional[int] = None,
               effort: Optional[str] = None, secours: bool = False) -> dict:
    """Les arguments nommés à passer à `messages.create` / `messages.stream` pour ce rôle (copie neuve).

    `model` toujours ; `temperature` seulement si l'appelant en demande une ET que le modèle l'accepte ; la réflexion par
    `extra_body` : dosée (`output_config.effort`) ou coupée (`thinking`), selon la fiche du modèle.
    `sortie` : les jetons de texte attendus au plus ; la place de la réflexion s'y ajoute. `effort` : celui de l'appel, quand
    il est plus simple que son rôle. `secours` : le modèle qui prend le relais, s'il y en a un."""
    if not _fiche_role(role)["tarif_compte"]:
        raise ValueError(f"{role} n'est pas un rôle de modèle de messages Anthropic (pas de paramètres à envoyer).")
    effort = effort or _fiche_role(role)["effort"]
    modele = modele_pour(role)
    if secours:
        modele = _releve_de(modele) or modele
    fiche = modeles_ia.MODELES[modele]
    se_dose = fiche["reflexion"] == "effort"
    demande: dict = {"model": modele}
    if sortie is not None:
        demande["max_tokens"] = sortie + (modeles_ia.PLACE_DE_LA_REFLEXION[effort] if se_dose else 0)
    if temperature is not None and fiche["temperature_acceptee"]:
        demande["temperature"] = temperature
    if se_dose:
        demande["extra_body"] = {"output_config": {"effort": effort}}
    elif fiche["reflexion"]:
        demande["extra_body"] = {"thinking": copy.deepcopy(fiche["reflexion"])}
    return demande


def tarif(modele: str, jetons_requete: Optional[int] = None) -> Tarif:
    """Le tarif du modèle ; au-delà du palier de longueur (si le modèle en a un et que `jetons_requete` est fourni :
    tous les jetons d'entrée de la requête, lectures et écritures de cache comprises), les prix du palier."""
    fiche = modeles_ia.MODELES.get(modele)
    if fiche is None:
        raise ModeleSansTarif(modele)
    palier = fiche.get("palier")
    source = palier if (palier and jetons_requete is not None and jetons_requete > palier["au_dela_de_jetons"]) \
        else fiche
    return _tarif_de(source)


def _tarif_de(source: dict) -> Tarif:
    return Tarif(source["entree"], source["sortie"], source["facteur_lecture_cache"], source["facteur_ecriture_cache"])


def roles_anthropic() -> tuple[str, ...]:
    """Les rôles servis par un modèle de messages Anthropic (coût inscrit dans `couts_ia`), dans l'ordre du fichier."""
    return tuple(role for role, fiche in modeles_ia.ROLES.items() if fiche["tarif_compte"])


def palier(modele: str) -> Optional[tuple[int, Tarif]]:
    """(longueur de requête en jetons, tarif au-delà) si le modèle a un palier de longueur ; None sinon, ou si le
    modèle n'est pas dans la table."""
    fiche = modeles_ia.MODELES.get(modele) or {}
    source = fiche.get("palier")
    return (int(source["au_dela_de_jetons"]), _tarif_de(source)) if source else None


def tarif_le_plus_cher() -> Tarif:
    """Le tarif le plus élevé de la table (sortie, puis entrée), paliers de longueur compris : le repli d'un modèle sans
    tarif, pour que sa dépense ne soit jamais comptée à 0."""
    candidats = []
    for fiche in modeles_ia.MODELES.values():
        candidats.append(_tarif_de(fiche))
        if fiche.get("palier"):
            candidats.append(_tarif_de(fiche["palier"]))
    return max(candidats, key=lambda t: (t.sortie, t.entree))


def verifier_configuration() -> dict[str, str]:
    """Résout tous les rôles (au démarrage de l'API) et rend {rôle: modèle}. Lève `ModeleSansTarif` au premier modèle
    sans tarif. Avertit (sans valeur) quand c'est l'ancien nom `MEMOIRE_MODELE` qui est lu."""
    resolus: dict[str, str] = {}
    for role in modeles_ia.ROLES:
        _modele, variable = _resoudre(role)
        if variable == modeles_ia.ANCIEN_NOM_REDACTION:
            logger.warning("MEMOIRE_MODELE est l'ancien nom de MODELE_REDACTION : renommez la variable.")
        resolus[role] = modele_pour(role)
    return resolus
