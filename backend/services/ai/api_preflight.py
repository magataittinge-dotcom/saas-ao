"""
Garde pré-vol du service IA (audit risque #4).

Un run condamné d'avance (API Claude injoignable, crédit épuisé) ne démarre
JAMAIS : ping minimal (1 jeton du petit modèle, coût négligeable) AVANT tout lancement
d'analyse ou de génération — donc AVANT toute consommation de quota.

Un ping OK est mis en cache (_CACHE_TTL_OK) : pas de latence ni de coût par
run en régime nominal. Un KO n'est jamais mis en cache : le prochain run
re-vérifie et se rétablit aussitôt que le service revient.
"""
import logging
import threading
import time

from fastapi import HTTPException
from sqlalchemy.orm import Session

from services.journaux import motif

logger = logging.getLogger(__name__)

_ROLE = "MODELE_PETIT"   # modèle résolu à l'appel (services/ai/modeles.py)
_CACHE_TTL_OK = 120.0  # un ping OK vaut 2 minutes

_cache = {"ts": 0.0, "ok": False}
_lock = threading.Lock()


MSG_INDISPONIBLE = "Service IA momentanément indisponible — réessayez dans quelques minutes."


class AIServiceUnavailable(Exception):
    """L'API Claude ne peut pas servir un run (panne, crédit épuisé...)."""


def _ping() -> None:
    """Appel minimal — lève l'erreur SDK réelle si le service ne peut pas servir (auth, crédit, 5xx, réseau). Un modèle que le
    fournisseur vient de retirer n'est pas une panne du service : celui qui prend son relais est essayé."""
    import anthropic
    from config import get_settings
    from services.ai import appels, modeles

    client = anthropic.Anthropic(
        api_key=get_settings().ANTHROPIC_API_KEY,
        max_retries=1,
        timeout=15.0,
    )
    for secours in (False, True):
        try:
            client.messages.create(**modeles.parametres(_ROLE, secours=secours), max_tokens=1,
                                   messages=[{"role": "user", "content": "ping"}])
            return
        except Exception as erreur:
            if secours or appels.nature(erreur) != appels.MODELE or not modeles.a_un_secours(_ROLE):
                raise


def ensure_ai_service_available() -> None:
    """Lève AIServiceUnavailable si l'API Claude ne peut pas servir un run.

    Appel BLOQUANT (réseau) — côté endpoint async, l'envelopper dans
    asyncio.to_thread (règle WSL2 : jamais de SDK dans l'event-loop)."""
    now = time.monotonic()
    with _lock:
        if _cache["ok"] and now - _cache["ts"] < _CACHE_TTL_OK:
            return
    try:
        _ping()
    except Exception as exc:
        logger.error("Pré-vol IA KO : %s", motif(exc))
        with _lock:
            _cache.update(ts=now, ok=False)
        raise AIServiceUnavailable(str(exc)) from exc
    with _lock:
        _cache.update(ts=now, ok=True)


def exiger_service_ia(db: Session) -> None:
    """503 si l'API Claude ne peut pas servir le travail demandé. Pour une route `def` (jouée dans un fil), AVANT de prendre le
    créneau : un appel réseau, donc la connexion est rendue d'abord et aucun verrou de la base n'est gardé pendant."""
    db.rollback()
    try:
        ensure_ai_service_available()
    except AIServiceUnavailable:
        raise HTTPException(status_code=503, detail=MSG_INDISPONIBLE)
