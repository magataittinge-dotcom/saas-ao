"""Réponse HTTP d'une demande qui a attendu trop longtemps un verrou de la base (``database.ATTENTE_VERROU_S``).

503 avec une phrase et ``Retry-After``, comme un travail PDF impossible (``services/pdfium_http.py``) : la même demande passe
en général l'instant d'après. Inscrite au journal en ERROR : un verrou gardé si longtemps est un défaut à corriger."""
from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError

from services.journaux import chemin_sans_nom

logger = logging.getLogger(__name__)

_VERROU_INDISPONIBLE = "55P03"      # PostgreSQL : lock_not_available
MESSAGE = "Une autre opération est en cours sur ce dossier. Réessayez dans un instant."
_RETRY_S = 5


def est_un_verrou_refuse(exc: Exception) -> bool:
    return getattr(getattr(exc, "orig", None), "pgcode", None) == _VERROU_INDISPONIBLE


async def _gestionnaire(request: Request, exc: OperationalError) -> JSONResponse:
    if not est_un_verrou_refuse(exc):
        raise exc                   # base injoignable, etc. : le gestionnaire général s'en charge
    logger.error("Verrou de la base attendu trop longtemps sur %s %s", request.method, chemin_sans_nom(request.url.path),
                 exc_info=exc)
    return JSONResponse(status_code=503, content={"detail": MESSAGE}, headers={"Retry-After": str(_RETRY_S)})


def installer_gestionnaire(app: FastAPI) -> None:
    app.add_exception_handler(OperationalError, _gestionnaire)
