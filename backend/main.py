import asyncio
import logging
import re
import time as _time_mod
from datetime import datetime
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded
from starlette.datastructures import MutableHeaders
from config import get_settings
from database import Base, engine
from services.journaux import FicheDeRequete, chemin_sans_nom, motif

logger = logging.getLogger(__name__)

# /proc/<pid>/environ de l'API (tous les secrets) illisible par LibreOffice et les autres processus du
# même utilisateur (services/durcissement.py).
from services.durcissement import interdire_lecture_memoire
interdire_lecture_memoire()

# Import routers
from routers import (
    auth,
    organizations,
    qualifications,
    users,
    documents,
    references,
    projects,
    analysis,
    points_eclaircir,
    compliance,
    candidature,
    memoire,
    memoire_config,
    relecture_memoire,
    plan_memoire,
    export,
    dashboard,
    billing,
    notifications,
    stripe_billing,
    progress,
    calculators,
    veille,
    fiches_entreprise,
    depot_entreprise,
)
from routers.file_serve import router as file_serve_router
from routers.sources import du_dossier as passages_router, router as sources_router
from routers.csp_rapport import router as csp_rapport_router
from routers.erreurs_interface import router as erreurs_interface_router
from routers.fonctions_ia import router as fonctions_ia_router  # C1 à C4 : éteintes par défaut (services/fonctions_ia.py)
from routers.controle_depot import router as controle_depot_router
from routers.equipe_dossier import router as equipe_dossier_router

settings = get_settings()

# ── Suivi des erreurs (audit de décembre, point 18) ──────────────────────────
# Allumé si SENTRY_DSN est posé, avant tout le reste : un refus de démarrer part aussi (services/suivi_erreurs.py).
from services import suivi_erreurs  # noqa: E402

suivi_erreurs.initialiser("api")

# ── Modèles d'IA : chaque rôle doit désigner un modèle qui a un tarif (tranche 1-1) ──
# Refus de démarrer, DEBUG compris (un modèle sans tarif échapperait au budget d'IA du jour), avant
# toute préparation du schéma. Message : « MODELE_X désigne « … », qui n'a pas de tarif dans
# config/modeles_ia.py. … » (services/ai/modeles.py).
from services.ai.modeles import verifier_configuration as _verifier_modeles_ia  # noqa: E402

_verifier_modeles_ia()

# ── Schéma : alembic est la source unique (R14) ───────────────────────────────
# Plus de DDL ad hoc au boot. Prod (postgres) : on EXIGE alembic à head
# (fail fast). Dev/test (sqlite ou DEBUG) : create_all de commodité.
from alembic.config import Config as _AlembicConfig
from alembic.script import ScriptDirectory as _ScriptDirectory
from alembic.runtime.migration import MigrationContext as _MigrationContext


def _assert_migrations_current() -> None:
    """Refuse de démarrer si la base n'est pas à la head alembic (R14).
    Le déploiement doit lancer `alembic upgrade head` (base vierge) ou avoir
    migré/stampé une base existante avant le boot — cf. docs/DEPLOYMENT.md."""
    cfg = _AlembicConfig(str(Path(__file__).parent / "alembic.ini"))
    head = _ScriptDirectory.from_config(cfg).get_current_head()
    with engine.connect() as conn:
        current = _MigrationContext.configure(conn).get_current_revision()
    if current != head:
        raise RuntimeError(
            f"Schéma non à jour (alembic à {current!r}, head {head!r}). "
            "Lancez `alembic upgrade head` avant de démarrer l'API."
        )


def _backfill_project_doc_types(version: str):
    """One-shot backfill: re-run _detect_doc_type on every project_documents row
    so that previously merged or unrecognized types get reclassified.
    Idempotent via a per-version marker file in uploads/ (gitignored)."""
    uploads_dir = Path(__file__).parent / "uploads"
    uploads_dir.mkdir(exist_ok=True)
    marker = uploads_dir / f".backfill_doc_types_{version}.done"
    if marker.exists():
        return

    try:
        from sqlalchemy.orm import sessionmaker
        from collections import Counter

        from routers.projects import _detect_doc_type
        from models.project import ProjectDocument

        SessionLocal = sessionmaker(bind=engine)
        db = SessionLocal()
        try:
            docs = db.query(ProjectDocument).all()
            if not docs:
                marker.touch()
                return

            before = Counter(d.type for d in docs)
            transitions: Counter = Counter()

            for d in docs:
                new_type = _detect_doc_type(d.file_name or "", "autre")
                if new_type != d.type:
                    transitions[(d.type, new_type)] += 1
                    d.type = new_type

            if transitions:
                db.commit()

            after = Counter(d.type for d in docs)
            logger.info(
                f"Backfill {version}: {len(docs)} project_documents inspected, "
                f"{sum(transitions.values())} reclassified"
            )
            logger.info(f"  Before: {dict(before)}")
            logger.info(f"  After:  {dict(after)}")
            for (old, new), n in transitions.items():
                logger.info(f"  {old} → {new}: {n}")
        finally:
            db.close()

        marker.touch()
    except Exception as e:
        logger.warning("Backfill %s skipped: %s", version, motif(e))


def _backfill_filename_encoding(version: str) -> None:
    """One-shot sanitisation of project_documents.file_name fields polluted by
    earlier broken cp437→latin-1 decoding. The control chars (U+0080-U+009F)
    can't be inverted without the original bytes — we just replace them with
    '_' the same way the new decoder does.
    Idempotent via a per-version marker file in uploads/."""
    import re as _re
    uploads_dir = Path(__file__).parent / "uploads"
    uploads_dir.mkdir(exist_ok=True)
    marker = uploads_dir / f".backfill_filename_encoding_{version}.done"
    if marker.exists():
        return

    try:
        from sqlalchemy.orm import sessionmaker
        from models.project import ProjectDocument

        SessionLocal = sessionmaker(bind=engine)
        db = SessionLocal()
        try:
            # Match any ASCII control or C1 control char (0x00-0x1f, 0x7f-0x9f).
            pat = _re.compile(r'[\x00-\x1f\x7f-\x9f]')
            count = 0
            for d in db.query(ProjectDocument).all():
                if not d.file_name:
                    continue
                if pat.search(d.file_name):
                    cleaned = pat.sub('_', d.file_name)
                    cleaned = _re.sub(r'_+', '_', cleaned).strip('_. ')
                    d.file_name = cleaned or "fichier_sans_nom"
                    count += 1
            if count:
                db.commit()
                logger.info(f"Backfill {version}: sanitized {count} project_document file_names")
        finally:
            db.close()
        marker.touch()
    except Exception as e:
        logger.warning("Backfill %s skipped: %s", version, motif(e))


def _run_data_backfills() -> None:
    """One-shots de DONNÉES (pas du schéma), idempotents via marqueurs :
    re-tag des types de documents + nettoyage d'encodage des noms de fichiers.
    Distincts des migrations de schéma, désormais 100 % alembic (R14)."""
    from sqlalchemy import inspect
    try:
        if inspect(engine).has_table("project_documents"):
            _backfill_project_doc_types(version="v3")
            _backfill_filename_encoding(version="v4")
    except Exception as exc:
        logger.warning("Backfills de données ignorés: %s", motif(exc))


def _prepare_schema() -> None:
    """Boot — R14 : prod (postgres, hors DEBUG) EXIGE alembic à head (fail
    fast) ; dev/test (sqlite ou DEBUG) crée le schéma via create_all. Plus
    aucun DDL ad hoc ici."""
    if engine.dialect.name == "postgresql" and not settings.DEBUG:
        _assert_migrations_current()
    else:
        Base.metadata.create_all(bind=engine)
    _run_data_backfills()


_prepare_schema()


def _reconcile_orphans_at_boot():
    """R5/B6 — au démarrage, rembourse et rouvre les runs laissés 'analyzing'/
    'generating' par un crash process, et reprend (sans appel payant) les dépôts
    coupés en 'extracting_zip'/'extracting_text'/'detecting_lots'. Ne bloque jamais
    le démarrage."""
    try:
        from database import SessionLocal
        from services.run_reconciliation import (
            lancer_extraction_en_fond, reconcile_orphan_runs,
        )
        db = SessionLocal()
        try:
            reconcile_orphan_runs(db, relancer_extraction=lancer_extraction_en_fond)
        finally:
            db.close()
    except Exception as exc:
        logger.warning("Réconciliation des runs orphelins ignorée: %s", motif(exc))


_reconcile_orphans_at_boot()

# ── Rate limiter ─────────────────────────────────────────────────────────────
# Limiter PARTAGÉ (S1.2) : clé par org (non spoofable), stockage Redis en prod
# (cross-worker), et SlowAPIMiddleware installé plus bas — sans lui les limites
# globales ne s'appliquent JAMAIS (l'ancien default_limits était mort).
from services.rate_limit import LimiteGlobaleMiddleware, limiter, refus_de_debit

def urls_documentation(debug: bool) -> dict:
    """Pages de documentation de l'API : ouvertes en DEBUG seulement.

    `/openapi.json` rend le schéma complet de l'API : il se ferme avec `/docs`
    et `/redoc` (répétition du 3/11 : il restait ouvert hors DEBUG)."""
    return {
        "docs_url": "/docs" if debug else None,
        "redoc_url": "/redoc" if debug else None,
        "openapi_url": "/openapi.json" if debug else None,
    }


# R-04 — exécuteur de `asyncio.to_thread` nommé et borné (SYNORIX_FILS_TO_THREAD, 16) posé au démarrage :
# l'exécuteur par défaut n'a que 5 fils sur 1 vCPU (services/executeur.py).
from services.executeur import cycle_de_vie  # noqa: E402

app = FastAPI(
    title="SaaS AO BTP API",
    description="API for automating BTP tender responses",
    version="1.0.0",
    lifespan=cycle_de_vie,
    **urls_documentation(settings.DEBUG),
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, refus_de_debit)
# Travail PDF impossible (processus occupé, délai, plafond de mémoire) : 503 + Retry-After.
from services.pdfium_http import installer_gestionnaire as _installer_gestionnaire_pdf  # noqa: E402
_installer_gestionnaire_pdf(app)
# Verrou de la base tenu trop longtemps par une autre demande (database.ATTENTE_VERROU_S) : 503 + Retry-After.
from services.base_occupee import installer_gestionnaire as _installer_gestionnaire_base  # noqa: E402
_installer_gestionnaire_base(app)
# Sans ce middleware, `default_limits` ne s'applique à aucune route (S1.2).
# SlowAPIMiddleware dont la recherche de route voit les routeurs inclus
# (FastAPI ≥ 0.137, cf. services/rate_limit.py).
app.add_middleware(LimiteGlobaleMiddleware)


# ── Global exception handler — never leak stack traces in prod ───────────────
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error("Unhandled exception on %s %s", request.method, chemin_sans_nom(request.url.path), exc_info=exc)
    if settings.DEBUG:
        return JSONResponse(status_code=500, content={"detail": str(exc)})
    return JSONResponse(status_code=500, content={"detail": "Erreur interne du serveur"})


# ── Security headers middleware ──────────────────────────────────────────────
# CSP — strict in prod, relaxed in DEBUG (Vite needs unsafe-inline for HMR).
# 'self' covers same-origin XHR (the SPA hits the API at the same host in prod
# via the reverse proxy). Stripe.js is whitelisted because the front loads it
# for the checkout / portal flows.
_CSP_PROD = (
    "default-src 'self'; "
    "script-src 'self' https://js.stripe.com; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "img-src 'self' data: blob: "
    "https://img.clerk.com; "  # photo du compte (barre latérale)
    "connect-src 'self' https://api.stripe.com https://*.clerk.accounts.dev "
    "https://clerk.synorix.tech https://*.synorix.tech; "
    "frame-src 'self' https://js.stripe.com https://hooks.stripe.com; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; "
    "frame-ancestors 'none'; upgrade-insecure-requests"
)
_PERMISSIONS_POLICY = (
    "accelerometer=(), camera=(), geolocation=(), gyroscope=(), "
    "magnetometer=(), microphone=(), payment=(self), usb=()"
)


class SecurityHeadersMiddleware:
    """ASGI pur, comme tous les middlewares de l'appli : `BaseHTTPMiddleware` termine proprement une réponse dont l'envoi
    vient d'échouer, et le navigateur garde un fichier amputé qu'il croit complet (tests/test_envoi_coupe.py)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        async def envoyer(message):
            if message["type"] == "http.response.start":
                entetes = MutableHeaders(scope=message)
                entetes["X-Content-Type-Options"] = "nosniff"
                entetes["X-Frame-Options"] = "DENY"
                entetes["X-XSS-Protection"] = "1; mode=block"
                entetes["Referrer-Policy"] = "strict-origin-when-cross-origin"
                entetes["Permissions-Policy"] = _PERMISSIONS_POLICY
                entetes["Cross-Origin-Opener-Policy"] = "same-origin"
                entetes["Cross-Origin-Resource-Policy"] = "same-site"
                if not settings.DEBUG:
                    entetes["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains; preload"
                    entetes["Content-Security-Policy"] = _CSP_PROD
            await send(message)

        await self.app(scope, receive, envoyer)


app.add_middleware(SecurityHeadersMiddleware)


# ── Progression de RÉCEPTION des uploads DCE (fix gel UI à 30 %) ─────────────
# FastAPI lit et spoole TOUT le multipart AVANT d'exécuter l'endpoint : sur un
# gros ZIP, cette fenêtre (~10 s) était muette et la barre restait figée.
# Ce middleware ASGI pur compte les octets réellement reçus et publie la
# progression 0→30 (échelle du pipeline_tracker « uploading ») sur le bus SSE,
# throttlée. Write-only : il ne lit rien, n'expose rien, ne bloque jamais
# (l'auth de l'endpoint s'applique ensuite normalement).
_DOC_UPLOAD_PATH_RE = re.compile(r"^/api/projects/([^/]+)/documents$")


def _appelant_possede_le_projet(authorization: str, project_id: str) -> bool:
    """S-11 — vrai seulement si le jeton porteur est valide et que l'AO appartient à l'organisation de son compte.
    FastAPI lit le corps AVANT les dépendances d'authentification : sans ce contrôle, n'importe qui pouvait publier
    une fausse progression sur le canal d'un AO dont il connaissait l'identifiant. Synchrone (base, JWKS) : appelé
    dans un fil. Ne lève jamais : un doute = pas de progression (le dépôt lui-même suit son cours normal)."""
    if not authorization.lower().startswith("bearer "):
        return False
    try:
        from database import SessionLocal
        from models.user import User
        from routers.auth import _decode_clerk_token
        from services.project_access import get_owned_project
        clerk_id = _decode_clerk_token(authorization[7:].strip()).get("sub")
        if not clerk_id:
            return False
        db = SessionLocal()
        try:
            user = db.query(User).filter(User.clerk_id == clerk_id).first()
            if user is None:
                return False
            get_owned_project(project_id, user.organization_id, db)
            return True
        finally:
            db.close()
    except Exception:
        return False


class UploadReceiveProgressMiddleware:
    def __init__(self, app):  # pure ASGI (BaseHTTPMiddleware bufferise)
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "POST":
            return await self.app(scope, receive, send)
        m = _DOC_UPLOAD_PATH_RE.match(scope.get("path", ""))
        if not m:
            return await self.app(scope, receive, send)

        project_id = m.group(1)
        headers = dict(scope.get("headers") or [])
        try:
            total = int(headers.get(b"content-length", b"0"))
        except (TypeError, ValueError):
            total = 0
        if total <= 0:
            return await self.app(scope, receive, send)
        authorization = headers.get(b"authorization", b"").decode("latin-1")
        if not await asyncio.to_thread(_appelant_possede_le_projet, authorization, project_id):
            return await self.app(scope, receive, send)

        from services import progress_bus

        received = 0
        last_pub = 0.0

        async def receive_with_progress():
            nonlocal received, last_pub
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                now = _time_mod.monotonic()
                if now - last_pub >= 0.4 or not message.get("more_body", False):
                    last_pub = now
                    progress_bus.publish(project_id, "progress", {
                        "status": "uploading",
                        # 0→25 : échelle du pipeline_tracker « uploading »
                        "progress": round(min(received / total, 1.0) * 25, 1),
                        "detail": f"{received / 1e6:.0f} / {total / 1e6:.0f} Mo reçus",
                    })
            return message

        return await self.app(scope, receive_with_progress, send)


app.add_middleware(UploadReceiveProgressMiddleware)

# CORS — strict allowlist. The Vite dev server is only added in DEBUG.
_cors_origins = [settings.FRONTEND_URL]
if settings.DEBUG:
    if "localhost" in settings.FRONTEND_URL and "5173" not in settings.FRONTEND_URL:
        _cors_origins.append("http://localhost:5173")
    if "localhost" in settings.FRONTEND_URL and "3000" not in settings.FRONTEND_URL:
        _cors_origins.append("http://localhost:3000")

# Refuse the catch-all * even if mis-configured.
_cors_origins = [o for o in _cors_origins if o and o != "*"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Requested-With"],
    # Lus par le front même quand l'API est sur une autre origine que l'écran (VITE_API_URL) : les pièces écartées du ZIP
    # (export.py) et le nom du fichier téléchargé, qui porte celui du lot.
    expose_headers=["X-Export-Warnings", "Content-Disposition"],
    max_age=600,
)

# Ligne d'accès du journal : organisation et utilisateur de chaque requête (services/journaux.py). Ajouté en dernier,
# donc le plus à l'extérieur : la fiche est ouverte avant tout autre middleware.
app.add_middleware(FicheDeRequete)

# Routers
app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
app.include_router(organizations.router, prefix="/api/organizations", tags=["organizations"])
app.include_router(users.router, prefix="/api/users", tags=["users"])
app.include_router(documents.router, prefix="/api/documents", tags=["documents"])
app.include_router(references.router, prefix="/api/references", tags=["references"])
app.include_router(qualifications.router, prefix="/api/qualifications", tags=["qualifications"])
app.include_router(projects.router, prefix="/api/projects", tags=["projects"])
app.include_router(analysis.router, prefix="/api/projects", tags=["analysis"])
app.include_router(points_eclaircir.router, prefix="/api/projects", tags=["points-a-eclaircir"])
app.include_router(compliance.router, prefix="/api/projects", tags=["compliance"])
app.include_router(candidature.router, prefix="/api/projects", tags=["candidature"])
app.include_router(memoire.router, prefix="/api/projects", tags=["memoire"])
app.include_router(relecture_memoire.router, prefix="/api/projects", tags=["relecture-memoire"])
app.include_router(plan_memoire.router, prefix="/api/projects", tags=["plan-memoire"])
app.include_router(fonctions_ia_router, prefix="/api", tags=["fonctions-ia"])
app.include_router(memoire_config.router, prefix="/api/memoire-config", tags=["memoire-config"])
# S-07 (audit de sécurité) : GET /api/rag/retrieve déclenchait deux appels Voyage payants pour tout compte connecté ;
# aucun écran ne s'en sert. Retirée de l'API publique (le routeur reste dans routers/rag.py). Le jeton ops
# (METRICS_TOKEN) occupe le même en-tête Authorization que le jeton Clerk : il ne peut pas garder cette route.
app.include_router(export.router, prefix="/api/projects", tags=["export"])
app.include_router(controle_depot_router, prefix="/api/projects", tags=["export"])   # B9 : avant de déposer
app.include_router(equipe_dossier_router, prefix="/api/projects", tags=["equipe"])   # B3 : votre équipe face au dossier
app.include_router(dashboard.router, prefix="/api/dashboard", tags=["dashboard"])
app.include_router(stripe_billing.router, prefix="/api/stripe", tags=["stripe"])
app.include_router(billing.router, prefix="/api/billing", tags=["billing"])
app.include_router(notifications.router, prefix="/api/notifications", tags=["notifications"])
app.include_router(veille.router, prefix="/api/veille", tags=["veille"])
app.include_router(fiches_entreprise.router, prefix="/api/entreprise/fiches", tags=["fiches-entreprise"])
app.include_router(depot_entreprise.router, prefix="/api/entreprise/depots", tags=["depot-entreprise"])
app.include_router(progress.router, prefix="/api/projects", tags=["progress"])
app.include_router(calculators.router, prefix="/api/calculators", tags=["calculators"])
app.include_router(file_serve_router, prefix="/api/files", tags=["files"])
app.include_router(sources_router, prefix="/api/sources", tags=["sources"])
app.include_router(passages_router, prefix="/api/projects", tags=["sources"])        # « Voir dans le dossier » d'un fait
app.include_router(csp_rapport_router, prefix="/api", tags=["csp"])  # publique, plafonnée, limitée par IP
app.include_router(erreurs_interface_router, prefix="/api", tags=["suivi"])  # publique, plafonnée, limitée par IP


_APP_BOOTED_AT = datetime.utcnow()


def _jeton_ops_valide(request: Request) -> bool:
    """Vrai si la requête porte le bearer `METRICS_TOKEN` (comparaison constante).

    Sans `METRICS_TOKEN` configuré, jamais vrai : deux chaînes vides seraient
    égales, un `Authorization: Bearer ` vide ne doit pas ouvrir le détail."""
    import hmac as _hmac

    token = get_settings().METRICS_TOKEN
    if not token:
        return False
    auth = request.headers.get("authorization", "")
    provided = auth[7:] if auth[:7].lower() == "bearer " else ""
    return _hmac.compare_digest(provided, token)


from services import sante  # noqa: E402 — chargé avec l'appli : son horloge de démarrage est celle de l'API


def _base_repond() -> bool:
    from sqlalchemy import text as _text

    try:
        with engine.connect() as conn:
            conn.execute(_text("SELECT 1"))
        return True
    except Exception as exc:
        logger.warning("health: DB check failed: %s", motif(exc))
        return False


@app.get("/api/health")
@app.head("/api/health", include_in_schema=False)  # des services de surveillance interrogent en HEAD
@limiter.exempt  # sonde : jamais limitée (S1.2)
def health_check(request: Request, response: Response):
    """Sonde « prêt » : 200 et `status=ok` quand tout ce dont le produit a besoin répond, 503 et `status=degraded`
    sinon.

    Regardés : la base, toujours ; hors DEBUG, Redis et les tâches planifiées (un battement de moins de 15 minutes,
    `services/sante.py`). Le code HTTP porte l'alerte : une sonde (`curl -f`, service de surveillance) ne lit rien
    d'autre, et avec un 200 une base morte n'alertait personne (audit de décembre, point 23). Un seul serveur, aucun
    répartiteur de charge : un 503 ici ne retire rien du trafic. `/api/health/live` dit si le processus répond.

    Public : `status` et l'état de chaque dépendance regardée. Le reste (version, durée de fonctionnement, disque
    libre, clés configurées, âge du battement) exige le jeton ops `METRICS_TOKEN` (comme `/api/metrics`) ; un mauvais
    jeton ne change rien (pas de 403 : la sonde doit toujours lire `status`).
    """
    from datetime import datetime as _dt
    import shutil as _shutil

    etat = {"db": "up" if _base_repond() else "down"}
    sondes = None
    if not get_settings().DEBUG:  # en développement et en test : ni Redis ni worker (services/rate_limit.py)
        sondes = sante.sonder()
        etat.update(redis=sondes.redis, celery=sondes.celery)
    en_panne = "down" in etat.values()
    reponse = {"status": "degraded" if en_panne else "ok", **etat}
    if en_panne:
        response.status_code = 503
    response.headers["Cache-Control"] = "no-store"
    if not _jeton_ops_valide(request):
        return reponse

    disk_free_gb: float | None = None
    try:
        usage = _shutil.disk_usage(str(_uploads_dir))
        disk_free_gb = round(usage.free / (1024 ** 3), 2)
    except Exception:
        pass

    detail = {
        "version": "1.0.0",
        "uptime_seconds": int((_dt.utcnow() - _APP_BOOTED_AT).total_seconds()),
        "disk_free_gb": disk_free_gb,
        "ai_api_configured": bool(settings.ANTHROPIC_API_KEY),
        "stripe_configured": bool(settings.STRIPE_SECRET_KEY),
    }
    if sondes is not None:
        detail["celery_heartbeat_age_seconds"] = sondes.age_battement_s
    return {**reponse, **detail}


@app.get("/api/health/live")
@app.head("/api/health/live", include_in_schema=False)
@limiter.exempt  # sonde : jamais limitée (S1.2)
def health_live(response: Response):
    """Sonde « vivant » : le processus répond. Rien n'est interrogé, ni la base ni Redis : un 200 ici avec un 503 sur
    `/api/health` dit qu'une dépendance est en panne, pas l'API."""
    response.headers["Cache-Control"] = "no-store"
    return {"status": "ok"}


@app.get("/api/metrics")
@limiter.exempt  # endpoint ops interne, protégé par jeton (S3.5)
def metrics(request: Request):
    """Lightweight metrics endpoint, JSON only (no Prometheus exposition).

    Use it for the night/morning ops report. Wire to Prometheus later by
    placing a sidecar that scrapes this and rewrites to text/exposition.

    Sécurité (S3.5) : agrégats PLATEFORME (cross-org) → jamais public.
      • METRICS_TOKEN configuré → bearer valide exigé (comparaison constante) ;
      • non configuré + prod → 404 (fail-closed) ; + DEBUG → toléré (dev/ops).
    """
    import hmac as _hmac

    # get_settings() (et non le `settings` capté à l'import) : certains tests
    # font get_settings.cache_clear() → l'instance module deviendrait périmée.
    _s = get_settings()
    token = _s.METRICS_TOKEN
    if token:
        auth = request.headers.get("authorization", "")
        provided = auth[7:] if auth[:7].lower() == "bearer " else ""
        if not _hmac.compare_digest(provided, token):
            raise HTTPException(status_code=403, detail="Accès réservé (ops).")
    elif not _s.DEBUG:
        # Aucun jeton en prod → on n'expose rien.
        raise HTTPException(status_code=404, detail="Not found")
    from sqlalchemy import func as _func
    from services.cache import org_cache as _cache
    from models.organization import Organization as _Org
    from models.project import Project as _Project
    from models.document import Document as _Doc
    from models.audit_log import AuditLog as _Audit
    from datetime import timedelta as _td

    from sqlalchemy.orm import sessionmaker
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        now = datetime.utcnow()
        since_24h = now - _td(hours=24)
        m = {
            "uptime_seconds": int((now - _APP_BOOTED_AT).total_seconds()),
            "orgs_total": db.query(_func.count(_Org.id)).scalar() or 0,
            "projects_total": db.query(_func.count(_Project.id)).filter(
                _Project.deleted_at.is_(None)
            ).scalar() or 0,
            "documents_total": db.query(_func.count(_Doc.id)).filter(
                _Doc.deleted_at.is_(None)
            ).scalar() or 0,
            "audit_24h_total": db.query(_func.count(_Audit.id)).filter(
                _Audit.created_at >= since_24h
            ).scalar() or 0,
            "audit_24h_memoire_generate": db.query(_func.count(_Audit.id)).filter(
                _Audit.created_at >= since_24h,
                _Audit.action == "memoire.generate",
            ).scalar() or 0,
            "audit_24h_export_zip": db.query(_func.count(_Audit.id)).filter(
                _Audit.created_at >= since_24h,
                _Audit.action == "export.zip",
            ).scalar() or 0,
            "audit_24h_vault_upload": db.query(_func.count(_Audit.id)).filter(
                _Audit.created_at >= since_24h,
                _Audit.action == "vault.upload",
            ).scalar() or 0,
            "cache_stats": _cache.stats(),
        }
        return m
    finally:
        db.close()


@app.post("/api/ops/erreur-volontaire")
def erreur_volontaire(request: Request, ou: str = "api"):
    """Essai de la chaîne d'alerte, réservé au jeton ops `METRICS_TOKEN` (404 sans lui) : une erreur levée exprès
    dans l'API (`ou=api` : la réponse est alors le 500 de toute erreur imprévue) ou dans le worker (`ou=worker` :
    202, la tâche est en file). La voir arriver chez le service de suivi, e-mail d'alerte compris, prouve que le
    suivi est branché (docs/DEPLOYMENT.md § 12.3). Suivi éteint : 409, rien n'est levé."""
    if not _jeton_ops_valide(request):
        raise HTTPException(status_code=404, detail="Not Found")
    if ou not in ("api", "worker"):          # après le jeton : sans lui, la route ne dit rien d'elle
        raise HTTPException(status_code=422, detail="« ou » vaut « api » ou « worker ».")
    if not suivi_erreurs.actif():
        raise HTTPException(status_code=409, detail="Suivi des erreurs éteint : SENTRY_DSN est vide ou inutilisable.")
    if ou == "worker":
        from tasks import celery_app
        from tasks.essai_suivi import NOM

        try:
            celery_app.send_task(NOM, retry=False, ignore_result=True)
        except Exception as exc:  # noqa: BLE001 — file injoignable : le dire, sans 500
            logger.warning("Essai du suivi des erreurs : file des tâches injoignable (%s)", type(exc).__name__)
            raise HTTPException(status_code=503, detail="La file des tâches ne répond pas.")
        return JSONResponse(status_code=202, content={"detail": "Erreur volontaire envoyée au worker."})
    raise suivi_erreurs.ErreurVolontaire("Essai du suivi des erreurs : erreur levée exprès dans l'API")


# NOTE: We deliberately do NOT mount /uploads as a public StaticFiles route.
# All file access goes through /api/files/view/... (signed time-limited URLs
# minted via /api/files/sign — auth + ownership). See routers/file_serve.py.
_uploads_dir = Path(__file__).parent / "uploads"
_uploads_dir.mkdir(exist_ok=True)
