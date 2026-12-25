"""La couche de choix des modèles d'IA : seule à lire `config/modeles_ia.py` et la table `versions_ia`.

- `modele_pour(role)` : le modèle d'un rôle (variable d'environnement du même nom, sinon le plus récent de sa famille).
- `versions(famille)` : les versions qui peuvent servir, de la plus récente à la plus ancienne : celles du fichier et celles
  que la veille a adoptées (`services/ai/adoption.py`), moins celles qui ont été écartées.
- `rafraichir()` : relit la table, au plus une fois par minute ; `figer()` : la même version du premier au dernier appel d'un
  travail ; `imposer(modele, fiche)` : une seule version pour tous les rôles, le temps de son examen.
- `parametres(role, …)` : les arguments à passer au SDK pour ce rôle (modèle, `temperature` si le modèle l'accepte,
  réflexion dosée ou coupée par `extra_body`, place de la réponse) ; `secours=True` : ceux du modèle qui prend le relais
  (`a_un_secours`). Lu par `services/ai/appels.py`, qui fait tous les appels.
- `tarif(modele, jetons_requete=None)` : les quatre valeurs du tarif, palier de longueur compris.
- `roles_anthropic()`, `familles()`, `roles_de(famille)`, `forcee(role)`, `fiche_de(modele)`… : ce que lisent la veille
  (`veille_modeles.py`), l'examen et la décision (`adoption.py`).
- `verifier_configuration()` : appelée au démarrage de l'API (`main.py`) ; un modèle sans tarif refuse le démarrage.

Un modèle Anthropic sans tarif n'est jamais accepté : sa dépense échapperait au budget d'IA du jour.
"""
from __future__ import annotations

import copy
import logging
import os
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator, Mapping, NamedTuple, Optional

from config import modeles_ia
from services.journaux import motif

logger = logging.getLogger(__name__)

ROLE_REDACTION = "MODELE_REDACTION"
FRAICHEUR_S = 60.0          # une version adoptée ou écartée l'est partout en une minute, sans redémarrage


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


class _EnService(NamedTuple):
    """Ce que la table `versions_ia` ajoute au fichier."""
    fiches: Mapping[str, dict] = {}             # celles des versions écartées aussi : leur tarif reste connu
    ecartees: frozenset[str] = frozenset()
    imposee: Optional[str] = None               # la version qui passe son examen


_dernier_etat = _EnService()
_a_relire_apres = 0.0                           # `time.monotonic()`
_VERROU = threading.Lock()
_DU_TRAVAIL: ContextVar[Optional[_EnService]] = ContextVar("synorix_versions_ia", default=None)


def _etat() -> _EnService:
    return _DU_TRAVAIL.get() or _dernier_etat


def rafraichir(tout_de_suite: bool = False) -> None:
    """Relit la table des versions, au plus une fois par minute. Ne lève jamais : base en panne, le dernier état connu sert.
    Un accès à la base : jamais sur la boucle d'événements (`services/ai/appels.py` est toujours dans un fil)."""
    global _dernier_etat, _a_relire_apres
    if (time.monotonic() < _a_relire_apres and not tout_de_suite) or not _VERROU.acquire(blocking=tout_de_suite):
        return
    try:
        _a_relire_apres = time.monotonic() + FRAICHEUR_S
        _dernier_etat = _lire_la_table()
    except Exception as erreur:
        logger.warning("Versions d'IA adoptées non relues, le dernier état connu sert : %s", motif(erreur))
    finally:
        _VERROU.release()


def _lire_la_table() -> _EnService:
    from database import SessionLocal
    from models.version_ia import ECARTEE, VersionIA
    from schemas.version_ia import FicheModele
    fiches, ecartees = {}, set()
    with SessionLocal() as db:
        lignes = db.query(VersionIA.id, VersionIA.etat, VersionIA.fiche).all()
    for modele, etat, fiche in lignes:
        if etat == ECARTEE:
            ecartees.add(modele)
        if fiche is not None:
            try:
                fiches[modele] = FicheModele.model_validate(fiche).model_dump()
            except ValueError:
                logger.error("Versions d'IA : la fiche de %s est illisible dans la table versions_ia, il ne sert pas.", modele)
    return _EnService(fiches, frozenset(ecartees))


@contextmanager
def figer() -> Iterator[None]:
    """La même version pour tous les appels d'un travail : une version adoptée entre-temps servira au suivant (le cache des
    consignes est propre à chaque modèle, et un mémoire s'écrit d'une seule main)."""
    rafraichir()
    jeton = _DU_TRAVAIL.set(_etat())
    try:
        yield
    finally:
        _DU_TRAVAIL.reset(jeton)


@contextmanager
def imposer(modele: str, fiche: Optional[dict] = None) -> Iterator[None]:
    """`modele` pour tous les rôles, sans modèle de secours ni variable d'environnement : l'examen note une version, pas
    celle qui la remplacerait. `fiche` : celle d'une version qui n'en a pas encore."""
    jeton = _DU_TRAVAIL.set(_EnService({**_etat().fiches, **({modele: fiche} if fiche else {})}, _etat().ecartees, modele))
    try:
        yield
    finally:
        _DU_TRAVAIL.reset(jeton)


def _fiches() -> dict[str, dict]:
    return {**_etat().fiches, **modeles_ia.MODELES}


def versions(famille: str) -> tuple[str, ...]:
    """Les versions de la famille qui peuvent servir, de la plus récente à la plus ancienne. Toutes écartées : toutes."""
    fiches = _fiches()
    toutes = sorted((m for m, fiche in fiches.items() if fiche["famille"] == famille),
                    key=lambda m: fiches[m]["sorti_le"], reverse=True)
    return tuple(m for m in toutes if m not in _etat().ecartees) or tuple(toutes)


def roles_de(famille: str) -> tuple[str, ...]:
    """Les rôles que la famille sert, dans l'ordre du fichier."""
    return tuple(role for role, fiche in modeles_ia.ROLES.items() if fiche.get("famille") == famille)


def familles() -> tuple[str, ...]:
    return tuple(dict.fromkeys(fiche["famille"] for fiche in modeles_ia.ROLES.values() if fiche.get("famille")))


def fiche_de(modele: str) -> Optional[dict]:
    """La fiche du modèle (du fichier, sinon de la table), en copie ; None s'il n'en a pas."""
    return copy.deepcopy(_fiches().get(modele))


def du_fichier(modele: str) -> bool:
    return modele in modeles_ia.MODELES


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


def forcee(role: str) -> Optional[tuple[str, str]]:
    """(modèle, variable d'environnement) quand une variable épingle le rôle : une version adoptée ne l'y remplace pas."""
    valeur = (os.environ.get(role) or "").strip()
    if valeur:
        return valeur, role
    ancien = _ancien_nom_redaction() if role == ROLE_REDACTION else ""
    return (ancien, modeles_ia.ANCIEN_NOM_REDACTION) if ancien else None


def _resoudre(role: str) -> tuple[str, str]:
    """(modèle, nom de la variable qui l'a fourni, ou le rôle si aucune ne le force), sans contrôle du tarif."""
    fiche = _fiche_role(role)
    if _etat().imposee and fiche["tarif_compte"]:
        return _etat().imposee, role
    return forcee(role) or (fiche.get("defaut") or versions(fiche["famille"])[0], role)


def modele_pour(role: str) -> str:
    """Le modèle du rôle. Lève `RoleInconnu` (rôle absent) ou `ModeleSansTarif` (modèle Anthropic sans tarif)."""
    modele, variable = _resoudre(role)
    if modeles_ia.ROLES[role]["tarif_compte"] and modele not in _fiches():
        raise ModeleSansTarif(modele, variable)
    return modele


def _releve(role: str, modele: str) -> Optional[str]:
    """Le modèle qui prend le relais de `modele` dans ce rôle : le plus récent de la famille de secours du rôle ; sans elle, le
    précédent de sa propre famille, ou le plus récent s'il était le plus ancien (une version forcée par variable, que le
    fournisseur a retirée). None s'il est seul, ou à l'examen."""
    if _etat().imposee:
        return None
    fiches = _fiches()
    famille, plus_forte = fiches[modele]["famille"], _fiche_role(role).get("secours")
    if plus_forte and plus_forte != famille:
        return versions(plus_forte)[0]
    autres = [m for m in versions(famille) if m != modele]
    precedents = [m for m in autres if fiches[m]["sorti_le"] <= fiches[modele]["sorti_le"]]
    return next(iter(precedents or autres), None)


def a_un_secours(role: str) -> bool:
    return _releve(role, modele_pour(role)) is not None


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
        modele = _releve(role, modele) or modele
    fiche = _fiches()[modele]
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
    fiche = _fiches().get(modele)
    if fiche is None:
        raise ModeleSansTarif(modele)
    return tarif_d_une_fiche(fiche, jetons_requete)


def tarif_d_une_fiche(fiche: dict, jetons_requete: Optional[int] = None) -> Tarif:
    """Le même, pour une version qui ne sert pas encore."""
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
    source = _fiches().get(modele, {}).get("palier")
    return (int(source["au_dela_de_jetons"]), _tarif_de(source)) if source else None


def tarif_le_plus_cher() -> Tarif:
    """Le tarif le plus élevé connu (sortie, puis entrée), paliers de longueur compris : le repli d'un modèle sans
    tarif, pour que sa dépense ne soit jamais comptée à 0."""
    candidats = []
    for fiche in _fiches().values():
        candidats.append(_tarif_de(fiche))
        if fiche.get("palier"):
            candidats.append(_tarif_de(fiche["palier"]))
    return max(candidats, key=lambda t: (t.sortie, t.entree))


def verifier_configuration() -> dict[str, str]:
    """Résout tous les rôles (au démarrage de l'API) et rend {rôle: modèle}. Lève `ModeleSansTarif` au premier modèle
    sans tarif. Avertit (sans valeur) quand c'est l'ancien nom `MEMOIRE_MODELE` qui est lu."""
    rafraichir()
    resolus: dict[str, str] = {}
    for role in modeles_ia.ROLES:
        _modele, variable = _resoudre(role)
        if variable == modeles_ia.ANCIEN_NOM_REDACTION:
            logger.warning("MEMOIRE_MODELE est l'ancien nom de MODELE_REDACTION : renommez la variable.")
        resolus[role] = modele_pour(role)
    return resolus
