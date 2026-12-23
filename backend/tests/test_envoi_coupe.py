"""Une erreur pendant l'envoi d'une réponse se voit côté client.

Un flux sans taille annoncée (`Transfer-Encoding: chunked`) se termine par un morceau vide. `BaseHTTPMiddleware` de
Starlette l'envoyait même quand la route venait d'échouer : le navigateur gardait une archive amputée, téléchargement
« réussi ». Seule la vraie pile le montre : uvicorn, tous les middlewares de l'appli, et un client HTTP."""
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi.responses import StreamingResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.routing import Route

from main import app


@pytest.fixture
def serveur():
    serveur = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", log_config=None))
    fil = threading.Thread(target=serveur.run)
    fil.start()
    while not serveur.started:
        assert fil.is_alive()
        time.sleep(0.01)
    with httpx.Client(base_url=f"http://127.0.0.1:{serveur.servers[0].sockets[0].getsockname()[1]}", trust_env=False,
                      timeout=30) as client:
        yield client
    serveur.should_exit = True
    fil.join(30)


def _flux(echoue: bool):
    def morceaux():
        yield b"debut " * 1000
        if echoue:
            raise RuntimeError("panne pendant l'envoi")
        yield b"fin"
    return StreamingResponse(morceaux())


@pytest.fixture
def routes_d_essai():
    ajoutees = [Route("/api/essai-entier", lambda requete: _flux(False)), Route("/api/essai-coupe", lambda requete: _flux(True))]
    app.router.routes[:0] = ajoutees
    yield
    for route in ajoutees:
        app.router.routes.remove(route)


def test_un_envoi_qui_echoue_n_a_pas_l_air_termine(serveur, routes_d_essai):
    entier = serveur.get("/api/essai-entier")
    assert entier.headers["transfer-encoding"] == "chunked" and entier.content.endswith(b"fin")
    with pytest.raises(httpx.RemoteProtocolError, match="incomplete chunked read"):
        serveur.get("/api/essai-coupe")
    assert serveur.get("/api/essai-entier").status_code == 200, "le serveur continue de servir les autres"


def test_aucun_middleware_ne_termine_une_reponse_a_la_place_de_la_route():
    fautifs = [m.cls.__name__ for m in app.user_middleware
               if issubclass(m.cls, BaseHTTPMiddleware) and m.cls.__call__ is BaseHTTPMiddleware.__call__]
    assert not fautifs, f"à écrire en ASGI pur (voir SecurityHeadersMiddleware, main.py) : {fautifs}"
