"""Santé de Synorix hors de la base (audit de décembre, point 23) : Redis et les tâches planifiées.

Hors DEBUG, les deux font partie du produit. Sans eux, plus d'échéances du coffre-fort, de purge des AO supprimés, de
suppression des comptes échus ni de veille, et rien ne le disait : `/api/health` les regarde à chaque appel
(`main.health_check`) et répond 503 quand l'un des deux manque.

- Redis : une lecture, une seconde d'attente au plus (`DELAI_REDIS_S`), sur une connexion ouverte pour la sonde puis
  fermée (une connexion gardée, coupée par un redémarrage de Redis, donnerait une fausse panne).
- Tâches planifiées : un battement. Toutes les `PERIODE_BATTEMENT_S`, le beat envoie une tâche que le worker exécute et
  qui écrit l'heure dans Redis (`tasks/battement.py`). Un battement de moins de `RETARD_MAX_S` prouve toute la chaîne :
  beat, file d'attente, worker. Interroger le worker (`celery inspect ping`) coûterait une seconde par appel et ne
  dirait rien du beat.

`sonder` ne lève jamais. Au journal : une ligne quand Redis ou les tâches planifiées tombent, une quand ils reviennent
(une par changement, pas une par appel de la sonde), sans l'adresse ni le mot de passe de Redis.
"""
from __future__ import annotations

import logging
import math
import time
from typing import NamedTuple, Optional

from config import get_settings

logger = logging.getLogger(__name__)

CLE_BATTEMENT = "synorix:sante:battement"    # heure Unix du dernier battement, sans expiration : son âge se lit là
PERIODE_BATTEMENT_S = 300                    # le beat envoie un battement toutes les 5 minutes
RETARD_MAX_S = 900                           # trois battements manqués : tâches planifiées tenues pour arrêtées
DELAI_REDIS_S = 1.0                          # pour la connexion, puis pour la réponse : la sonde ne reste jamais pendue

_demarrage = time.monotonic()                # chargement du module par `main`, soit le démarrage de l'API
_dernier_battement: Optional[float] = None   # le battement le plus récent lu par ce processus
_en_panne: set[str] = set()                  # ce que la dernière sonde a trouvé en panne (« redis », « celery »)


class Sondes(NamedTuple):
    redis: str                               # « up » ou « down »
    celery: str                              # « up », « starting » ou « down »
    age_battement_s: Optional[int]           # âge du dernier battement connu ; None : aucun


def _ouvrir():
    """Un client Redis pour une sonde ou un battement, à fermer par l'appelant."""
    import redis
    return redis.Redis.from_url(get_settings().REDIS_URL, decode_responses=True,
                                socket_connect_timeout=DELAI_REDIS_S, socket_timeout=DELAI_REDIS_S)


def _fermer(client) -> None:
    try:
        client.close()
    except Exception:                        # une fermeture ratée ne change rien à ce qui a été lu ou écrit
        pass


def _depuis_le_demarrage() -> float:
    """Secondes écoulées depuis le démarrage de l'API, sur l'horloge qui ne recule jamais."""
    return time.monotonic() - _demarrage


def _dire(nom: str, en_panne: bool, tombe: str, revient: str) -> None:
    """Une ligne au journal quand l'état de `nom` change."""
    if en_panne and nom not in _en_panne:
        _en_panne.add(nom)
        logger.error("Santé : %s", tombe)
    elif not en_panne and nom in _en_panne:
        _en_panne.discard(nom)
        logger.warning("Santé : %s", revient)


def _heure(valeur) -> Optional[float]:
    """L'heure écrite par `marquer_battement`, ou None si la valeur n'en est pas une."""
    try:
        heure = float(valeur)
    except (TypeError, ValueError):
        return None
    return heure if math.isfinite(heure) else None


def marquer_battement(maintenant: Optional[float] = None) -> float:
    """Écrit l'heure du battement (`tasks/battement.py`). Lève si Redis refuse : la tâche échoue au journal du worker,
    le battement cesse et la sonde le dit."""
    instant = time.time() if maintenant is None else maintenant
    client = _ouvrir()
    try:
        client.set(CLE_BATTEMENT, repr(instant))
    finally:
        _fermer(client)
    return instant


def sonder(maintenant: Optional[float] = None) -> Sondes:
    """État de Redis et des tâches planifiées, pour `/api/health`.

    `celery` vaut « up » quand le dernier battement connu a moins de `RETARD_MAX_S` ; « starting » quand il n'y en a
    pas de récent mais que l'API a démarré depuis moins longtemps (serveur neuf ou rallumé : le premier battement vient
    une période après le beat) ; « down » sinon.

    Le dernier battement connu est le plus récent de celui de Redis et de celui que ce processus a déjà lu : un Redis
    relancé à vide ou sur une vieille sauvegarde, ou injoignable, ne fait pas dire que le worker est arrêté. Une heure
    en avance de plus d'une période (horloge du serveur reculée) est écartée : le battement suivant la remplace."""
    global _dernier_battement
    instant = time.time() if maintenant is None else maintenant
    redis_etat, lu, client, erreur = "up", None, None, ""
    try:
        client = _ouvrir()
        lu = _heure(client.get(CLE_BATTEMENT))
    except Exception as exc:
        redis_etat, erreur = "down", type(exc).__name__
    finally:
        if client is not None:
            _fermer(client)
    _dire("redis", redis_etat == "down",
          f"Redis ne répond pas ({erreur}) : limites de débit comptées en mémoire, tâches planifiées arrêtées, "
          "/api/health répond 503.", "Redis répond de nouveau.")

    connus = [heure for heure in (lu, _dernier_battement)
              if heure is not None and heure - instant <= PERIODE_BATTEMENT_S]
    _dernier_battement = max(connus, default=None)
    age = None if _dernier_battement is None else max(0, int(instant - _dernier_battement))
    if age is not None and age < RETARD_MAX_S:
        celery = "up"
    elif _depuis_le_demarrage() < RETARD_MAX_S:
        celery = "starting"
    else:
        celery = "down"
    _dire("celery", celery == "down",
          "plus de battement des tâches planifiées depuis "
          + ("le démarrage" if age is None else f"{age // 60} min")
          + " (beat ou worker arrêté, ou file bloquée) : échéances, purge des AO supprimés, suppressions de comptes "
          "et veille ne tournent plus, /api/health répond 503.", "les tâches planifiées battent de nouveau.")
    return Sondes(redis=redis_etat, celery=celery, age_battement_s=age)
