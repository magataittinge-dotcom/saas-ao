"""Rate limiting partagé (S1.2 — audit sécurité passe 2).

UN SEUL Limiter pour toute l'app. Avant, chaque router créait le sien
(`Limiter(key_func=get_remote_address)`), et main.py posait un
`default_limits` JAMAIS appliqué (pas de SlowAPIMiddleware) → protection
quasi nulle sur les routes chères, compteurs in-memory fragmentés par worker,
et clé = IP (spoofable via X-Forwarded-For derrière un proxy).

Corrections :
- **Clé = org** quand la requête est authentifiée (posée dans `request.state.
  rl_key` par `get_auth_user`), sinon IP. L'org est liée à un JWT validé →
  non spoofable, contrairement au X-Forwarded-For.
- **Stockage Redis en prod** (`storage_uri=REDIS_URL`) → compteurs partagés
  entre les workers gunicorn. En test/DEBUG → mémoire (pas de Redis requis).
- **swallow_errors** : une panne du backend de limitage (Redis down) ne doit
  jamais faire tomber l'app en 5xx — on laisse passer plutôt que bloquer.
"""
import logging
import math
import threading
import time

from fastapi.responses import JSONResponse
from fastapi.routing import iter_route_contexts
from slowapi import Limiter
from slowapi.middleware import (
    SlowAPIMiddleware,
    _find_route_handler,
    _should_exempt,
    sync_check_limits,
)
from slowapi.util import get_remote_address
from starlette.requests import Request

from config import get_settings

settings = get_settings()
logger = logging.getLogger(__name__)
_alerte_garde = threading.Lock()


def org_or_ip_key(request) -> str:
    """Clé de limitage : org authentifiée si dispo, sinon IP.

    `request.state.rl_key` est posée par `routers.auth.get_auth_user(_short)`
    (= ``org:<organization_id>``). Pour les routes publiques (health, webhook
    Stripe), rl_key est absent → repli sur l'adresse IP."""
    key = getattr(getattr(request, "state", None), "rl_key", None)
    if key:
        return key
    return get_remote_address(request)


def _resolve_storage_uri() -> str | None:
    """Redis en prod (compteurs cross-worker) ; mémoire en test/DEBUG."""
    if settings.DEBUG:
        return None
    return settings.REDIS_URL or None


class LimiteurResilient(Limiter):
    """`Limiter` de slowapi qui survit à une panne de son stockage.

    `swallow_errors=True` laisse passer la requête quand Redis est injoignable
    ou refuse le mot de passe, mais slowapi ne pose `request.state.
    view_rate_limit` qu'à la fin d'une vérification réussie ; son middleware
    et son décorateur le lisent ensuite sans condition : `'State' object has no
    attribute 'view_rate_limit'`, soit une 500 sur presque toute l'API (constat
    de la répétition du 3/11). On le pose donc à `None` avant chaque
    vérification : `_inject_headers(…, None)` ne fait rien."""

    def _check_request_limit(self, request, endpoint_func, in_middleware=True):
        request.state.view_rate_limit = None
        mort_avant = self._storage_dead
        try:
            super()._check_request_limit(request, endpoint_func, in_middleware)
        finally:
            self._signaler_stockage(mort_avant)

    def _signaler_stockage(self, mort_avant: bool) -> None:
        """R-05 — une alerte au journal (niveau ERROR) quand le stockage tombe, une ligne quand il revient ; une seule
        par transition, sans aucune donnée de la requête (ni IP, ni organisation, ni chemin). Le journal `slowapi` le
        disait seulement en avertissement, dans un gestionnaire muet."""
        mort = self._storage_dead
        if mort == mort_avant:
            return
        with _alerte_garde:
            if mort == getattr(self, "_mort_signale", False):
                return
            self._mort_signale = mort
        if mort:
            logger.error("Limiteur de débit : stockage (Redis) injoignable, repli sur un compteur en mémoire du "
                         "processus. Les limites tiennent par processus ; si Redis sert aussi Celery, ses tâches sont arrêtées.")
        else:
            logger.warning("Limiteur de débit : stockage (Redis) rétabli, compteurs partagés de nouveau.")


limiter = LimiteurResilient(
    key_func=org_or_ip_key,
    default_limits=["600/minute"],
    storage_uri=_resolve_storage_uri(),
    swallow_errors=True,
    # S-10 (audit de sécurité) : Redis injoignable -> repli sur un compteur en mémoire au lieu de ne plus rien
    # limiter (l'API tourne avec un seul processus : le repli local suffit).
    in_memory_fallback_enabled=True,
    # headers_enabled=False : les endpoints renvoient des dicts (pas des
    # Response) ; avec l'injection d'en-têtes activée sur le décorateur,
    # slowapi lèverait. Le 429 sur dépassement suffit à la protection.
    headers_enabled=False,
)


def refus_de_debit(request: Request, _exc: Exception) -> JSONResponse:
    """429 d'une limite de débit : la phrase que les écrans affichent (`detail`, comme tout autre refus) et l'attente
    réelle dans `Retry-After`, que les lectures anticipées des sources respectent. Celle de slowapi (« Rate limit
    exceeded: 10 per 1 minute », sous une autre clé) n'était lue par aucun écran. Fonction synchrone : le middleware
    de slowapi écarte un gestionnaire asynchrone."""
    attente = _attente_en_secondes(request)
    minutes = math.ceil(attente / 60)
    return JSONResponse(
        {"detail": f"Trop de demandes à la suite. Réessayez dans {'une minute' if minutes == 1 else f'{minutes} minutes'}."},
        status_code=429, headers={"Retry-After": str(attente)})


def _attente_en_secondes(request: Request) -> int:
    """Jusqu'à la remise à zéro de la limite atteinte ; toute sa durée si le stockage ne répond plus."""
    limite, cles = request.state.view_rate_limit
    try:
        fin = request.app.state.limiter.limiter.get_window_stats(limite, *cles)[0]
    except Exception:
        return limite.get_expiry()
    return max(1, math.ceil(fin - time.time()))


def endpoint_de_la_requete(app, scope):
    """Endpoint de la route qui servira la requête, routeurs inclus compris.

    slowapi 0.1.9 cherche la route dans `app.routes`. Depuis FastAPI 0.137,
    `app.routes` est un arbre : chaque routeur inclus y figure comme un seul
    objet, sans `endpoint`. slowapi ne trouvait plus 87 des 93 routes, et une
    route non trouvée est exemptée : la limite globale ne s'appliquait plus à
    aucune route des routeurs. `iter_route_contexts` (API publique de FastAPI
    depuis 0.137.2) rend la liste aplatie, avec `matches()` et `endpoint`."""
    return _find_route_handler(iter_route_contexts(app.routes), scope)


class LimiteGlobaleMiddleware(SlowAPIMiddleware):
    """`SlowAPIMiddleware` (slowapi 0.1.9), avec la recherche de route
    ci-dessus, et en ASGI pur (raison : `SecurityHeadersMiddleware`, main.py).
    Le reste est identique : route exemptée ou décorée → laissée au
    décorateur ; sinon limite globale (`default_limits`). Aucun en-tête à
    ajouter à la réponse : `headers_enabled=False`."""

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and (limiteur := scope["app"].state.limiter).enabled:
            handler = endpoint_de_la_requete(scope["app"], scope)
            if not _should_exempt(limiteur, handler):
                refus, _ = sync_check_limits(limiteur, Request(scope, receive), handler, scope["app"])
                if refus is not None:
                    await refus(scope, receive, send)
                    return
        await self.app(scope, receive, send)
