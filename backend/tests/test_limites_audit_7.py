"""Audit de décembre, point 7 — chaque route coûteuse a sa propre limite de débit, et le refus se lit.

La limite commune (600 par minute et par adresse IP, avant la connexion) ne protège pas ce qui coûte : un seul compte
pouvait occuper l'unique processus de l'API ou épuiser le quota d'appels de Stripe. Le refus, lui, arrivait en anglais
sous une clé qu'aucun écran ne lit : le client voyait « Réessayez dans un instant », et recommençait."""
import inspect
import typing

import pytest
from fastapi import APIRouter, FastAPI, UploadFile
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded

from main import app
from services.budget_ia import exiger_budget_ia
from services.rate_limit import LimiteGlobaleMiddleware, limiter, org_or_ip_key, refus_de_debit

# Ce qu'une route ne fait pas sans limite propre : le nom tel qu'il s'écrit dans son corps, et ce qu'il coûte.
COUTEUX = {
    "get_billing_provider": "appelle le fournisseur de paiement",
    "resiliation_compte": "appelle le fournisseur de paiement",
    "generate_location_map": "appelle le service de cartes",
    "insee_service": "appelle le registre des entreprises",
    "docx_to_pdf": "lance LibreOffice",
    "fabriquer": "lance LibreOffice",
    "demander_apercu": "lance LibreOffice",
    "rendre_page_webp": "dessine une page de PDF",
    "generate_checklist_from_db": "relit tout le dossier",
    "_retirer_pieces": "refait la liste des pièces",
    "Thread": "lance un fil",
    "upload_stream": "écrit un fichier",
}


def _routes() -> list:
    return [r for r in iter_route_contexts(app.routes) if r.methods and getattr(r, "endpoint", None)
            and r.endpoint.__module__.startswith("routers.")]


def _nom(endpoint) -> str:
    return f"{endpoint.__module__}.{endpoint.__name__}"


def _raison(route) -> str:
    """Pourquoi cette route coûte, ou une chaîne vide."""
    corps = inspect.unwrap(route.endpoint)
    types = typing.get_type_hints(corps).values()
    if any(UploadFile in (t, *typing.get_args(t)) for t in types):
        return "reçoit un fichier"
    dependances = getattr(route, "dependant", None) or route.route.dependant
    if any(d.call is exiger_budget_ia for d in dependances.dependencies):
        return "appelle le modèle"
    return next((cout for nom, cout in COUTEUX.items() if nom in corps.__code__.co_names), "")


def test_chaque_route_couteuse_a_sa_propre_limite():
    couteuses = {f"{'/'.join(sorted(r.methods))} {r.path}": (r, raison) for r in _routes() if (raison := _raison(r))}
    assert len(couteuses) >= 30, sorted(couteuses)
    nues = [f"{nom} : {raison}" for nom, (r, raison) in couteuses.items() if _nom(r.endpoint) not in limiter._route_limits]
    assert not nues, f"routes coûteuses sans @limiter.limit : {nues}"


def test_une_limite_posee_du_mauvais_cote_de_la_route_serait_vue():
    """`@limiter.limit` au-dessus de `@router.post` ne limite rien, et retire en plus la limite commune : la route servie
    est la fonction nue."""
    nues = [_nom(r.endpoint) for r in _routes()
            if _nom(r.endpoint) in limiter._route_limits and not hasattr(r.endpoint, "__wrapped__")]
    assert not nues, nues


@pytest.fixture
def limites(client, test_user, db_session):
    """Le limiteur, coupé par défaut dans les tests, avec un simple membre : les gestes réservés à l'administrateur
    répondent 403 sans rien faire, et comptent quand même."""
    test_user.role = "member"
    db_session.commit()
    limiter.enabled = True
    limiter.reset()
    yield client
    limiter.reset()


FICHIER = {"files": {"file": ("programme.exe", b"MZ", "application/octet-stream")}}


@pytest.mark.parametrize("methode, url, envoi, limite", [
    ("POST", "/api/stripe/create-checkout-session", {"json": {"plan": "inconnue"}}, 10),
    ("GET", "/api/stripe/portal", {}, 10),
    ("GET", "/api/users/me/suppression", {}, 20),
    ("DELETE", "/api/users/me", {}, 5),
    ("POST", "/api/users/me/annuler-suppression", {}, 5),
    ("POST", "/api/organizations/me/logo", FICHIER, 10),
    ("POST", "/api/projects/ao-x/dpgf-upload", FICHIER, 10),
    ("POST", "/api/documents/from-project-doc", {"json": {"project_doc_id": "piece-x"}}, 30),
    ("POST", "/api/projects", {"json": {"name": "École"}}, 30),
    ("POST", "/api/projects/ao-x/checklist/regenerate", {}, 10),
    ("DELETE", "/api/projects/ao-x/documents/piece-x", {}, 60),
    ("POST", "/api/projects/ao-x/documents/supprimer", {"json": {"pieces": ["piece-x"]}}, 30),
    ("POST", "/api/projects/ao-x/documents/remplacer", {"json": {"remplacements": [{"ancienne": "x", "nouvelle": "y"}]}}, 30),
    ("GET", "/api/projects/ao-x/lots", {}, 240),
    ("GET", "/api/projects/ao-x/checklist", {}, 240),
])
def test_la_limite_de_chaque_route_s_applique(limites, methode, url, envoi, limite):
    codes = [limites.request(methode, url, **envoi).status_code for _ in range(limite + 1)]
    assert 429 not in codes[:-1] and codes[-1] == 429, codes


def test_le_refus_dit_en_francais_quand_revenir(limites):
    for _ in range(10):
        limites.get("/api/stripe/portal")
    refus = limites.get("/api/stripe/portal")
    assert refus.json() == {"detail": "Trop de demandes à la suite. Réessayez dans une minute."}
    assert 1 <= int(refus.headers["retry-after"]) <= 60


def test_une_limite_par_heure_donne_les_minutes_qui_restent(limites):
    for _ in range(5):
        limites.post("/api/users/me/export")
    refus = limites.post("/api/users/me/export")
    assert refus.json() == {"detail": "Trop de demandes à la suite. Réessayez dans 60 minutes."}
    assert 3540 < int(refus.headers["retry-after"]) <= 3600


def test_sans_le_stockage_le_refus_annonce_la_duree_entiere(limites, monkeypatch):
    for _ in range(10):
        limites.get("/api/stripe/portal")

    def _injoignable(*_a, **_k):
        raise ConnectionError("Redis")
    monkeypatch.setattr(limiter.limiter, "get_window_stats", _injoignable)
    refus = limites.get("/api/stripe/portal")
    assert (refus.status_code, refus.headers["retry-after"]) == (429, "60")


def test_la_limite_commune_refuse_avec_la_meme_phrase():
    """Elle est appliquée par le middleware, avant la route : c'est lui qui appelle le gestionnaire de l'appli."""
    assert app.exception_handlers[RateLimitExceeded] is refus_de_debit
    mini = FastAPI()
    mini.state.limiter = Limiter(key_func=org_or_ip_key, default_limits=["2/minute"])
    mini.add_exception_handler(RateLimitExceeded, refus_de_debit)
    mini.add_middleware(LimiteGlobaleMiddleware)
    routeur = APIRouter()
    routeur.get("/resume")(lambda: {"ok": True})
    mini.include_router(routeur, prefix="/api")
    client = TestClient(mini)
    reponses = [client.get("/api/resume") for _ in range(3)]
    assert [r.status_code for r in reponses] == [200, 200, 429]
    assert reponses[2].json()["detail"].startswith("Trop de demandes à la suite.")
    assert int(reponses[2].headers["retry-after"]) >= 1
