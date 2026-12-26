"""
Pytest config: in-memory SQLite DB + dependency overrides for auth.

Must set env vars BEFORE importing backend modules, because database.py
and config.py are evaluated at import time with the current env.
"""
import os
import sys
import tempfile
import time
from pathlib import Path

_BACKEND = Path(__file__).parent
sys.path.insert(0, str(_BACKEND))

# Le produit compte les jours à l'heure de Paris (services/heure_paris.py), les tests avec `date.today()` : sur une machine en
# temps universel (GitHub), ils ne sont pas d'accord entre 23 h et minuit. Le même fuseau pour les deux.
os.environ["TZ"] = "Europe/Paris"
time.tzset()

# R15 — SQLite de test sur FICHIER (plus `:memory:`+StaticPool). Le StaticPool
# partageait UNE seule connexion entre le thread de test et les threads
# détachés (synorix-extract-*) : usage concurrent d'une même connexion SQLite
# → rollback croisé, flaky. Un fichier + pool normal donne une connexion PAR
# thread (comme en prod), + WAL + busy_timeout (cf. database.py).
# Un fichier PAR PROCESSUS : deux suites lancées en même temps dans la même copie (même TMPDIR) partageaient la base
# (« no such table » quand l'une refaisait le schéma de l'autre). Effacé à la fin de la session.
_TEST_DB = Path(tempfile.gettempdir()) / f"synorix_test_suite_{os.getpid()}.db"


def _effacer_base_de_test() -> None:
    for _suffix in ("", "-wal", "-shm", "-journal"):
        try:
            Path(str(_TEST_DB) + _suffix).unlink()
        except FileNotFoundError:
            pass


_effacer_base_de_test()
import atexit  # noqa: E402
atexit.register(_effacer_base_de_test)
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB}"
# LibreOffice : verrou et dossiers jetables dans le dossier temporaire de la session de test
# (jamais backend/cache/libreoffice).
# Landlock désactivé par défaut dans la suite (les faux soffice sont des scripts Python hors du venv autorisé) ;
# les tests dédiés le réactivent (tests/test_landlock_libreoffice.py).
os.environ.setdefault("SYNORIX_LIBREOFFICE_LANDLOCK", "aucun")
os.environ.setdefault("SYNORIX_PDFIUM_LANDLOCK", "aucun")      # les tests dédiés l'activent (tests/test_pdfium_landlock.py)
os.environ.setdefault("SYNORIX_LIBREOFFICE_DIR", str(Path(tempfile.gettempdir()) / "synorix_libreoffice_tests"))
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ANTHROPIC_API_KEY", "test-anthropic-key")
os.environ.setdefault("FRONTEND_URL", "http://localhost:3000")
os.environ.setdefault("CLERK_SECRET_KEY", "test-clerk-secret")
os.environ.setdefault("CLERK_JWKS_URL", "https://example.clerk.accounts.dev/.well-known/jwks.json")
os.environ.setdefault("DEBUG", "true")
# L'extraction des pièces est en processus par défaut (T9) ; la suite reste en threads (rapide, et
# les tests qui simulent l'extracteur) : tests/test_extraction_processus.py active le processus.
os.environ.setdefault("SYNORIX_EXTRACTION_PROCESSUS", "0")
os.environ.setdefault("SYNORIX_OCR", "0")       # Tesseract n'est pas partout ; ses tests l'allument, ou le simulent
# AO offert réservé à un SIRET vérifié : allumé par défaut en production (audit 2a). L'organisation de test est en offre
# gratuite sans SIRET vérifié, donc la suite l'éteint ; les tests de l'essai (test_essai_siret_s05.py,
# test_essai_gratuit.py, les cas gratuits de test_lancement_cout_1a2.py) retirent ce réglage et tournent sur le vrai défaut.
os.environ.setdefault("ESSAI_EXIGE_SIRET", "0")
# Suivi des erreurs éteint dans la suite, quoi que disent l'environnement et le .env local : les erreurs provoquées par
# les tests ne partent jamais vers le vrai projet. Pour lancer la suite exprès avec le suivi allumé (vers un faux
# service d'ingestion) : SYNORIX_TEST_SENTRY_DSN.
os.environ["SENTRY_DSN"] = os.environ.get("SYNORIX_TEST_SENTRY_DSN", "")
# Aucun test n'écrit à l'exploitant : avec un vrai .env, chaque suppression de compte simulée partirait par e-mail.
os.environ["ALERTES_EMAIL"] = ""
# Une veille jouée par un test n'examine ni n'adopte aucune version, sauf ceux qui sont faits pour (test_adoption_modeles.py).
os.environ["MODELES_ADOPTION_AUTO"] = "false"

import pytest  # noqa: E402
from fastapi import Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import Enum, String, event, exc  # noqa: E402
from sqlalchemy.orm import Mapper  # noqa: E402

# Importing main triggers Base.metadata.create_all against the test SQLite engine.
import models  # noqa: E402,F401 — ensure all model classes register with Base
from database import Base, SessionLocal, engine, get_db  # noqa: E402
from main import app  # noqa: E402
from models.organization import Organization  # noqa: E402
from models.user import User  # noqa: E402
from routers.auth import get_auth_user  # noqa: E402


@event.listens_for(Mapper, "before_insert")
@event.listens_for(Mapper, "before_update")
def _refuser_les_textes_trop_longs(mapper, _connexion, objet):
    """PostgreSQL refuse un texte plus long que sa colonne, et toute la transaction avec lui ; SQLite le range sans rien
    dire. Un mémoire rédigé se perdait ainsi (AO au nom de 480 caractères) : la suite refuse comme la production."""
    for attribut in mapper.column_attrs:
        colonne = attribut.columns[0]
        limite = isinstance(colonne.type, String) and not isinstance(colonne.type, Enum) and colonne.type.length
        valeur = objet.__dict__.get(attribut.key) if limite else None
        if isinstance(valeur, str) and len(valeur) > limite:
            raise exc.DataError(f"{colonne.table.name}.{colonne.name}", None, ValueError(
                f"value too long for type character varying({limite}) : {len(valeur)} caractères"))


@pytest.fixture(autouse=True)
def _rate_limit_off():
    """Désactive le rate limiting par défaut en test (S1.2) — sinon les tests
    qui enchaînent beaucoup d'appels (uploads multiples, boucles) heurteraient
    les nouvelles limites. Le test dédié (test_s1_rate_limit) le réactive."""
    from services.rate_limit import limiter
    prev = limiter.enabled
    limiter.enabled = False
    yield
    limiter.enabled = prev


@pytest.fixture(autouse=True)
def _ai_preflight_no_network(monkeypatch):
    """La garde pré-vol IA ne fait JAMAIS de vrai appel réseau en test :
    ping no-op + cache remis à zéro (les tests qui simulent une panne
    re-patchent _ping pour lever)."""
    from services.ai import api_preflight
    monkeypatch.setattr(api_preflight, "_ping", lambda: None)
    api_preflight._cache.update(ts=0.0, ok=False)


@pytest.fixture(autouse=True)
def _versions_ia_du_fichier(monkeypatch):
    """Les versions de modèles de `config/modeles_ia.py`, seules : la table des versions adoptées n'est pas relue (son état vit
    dans le processus). Un test qui en adopte une appelle `modeles.rafraichir(tout_de_suite=True)`."""
    from services.ai import modeles
    monkeypatch.setattr(modeles, "_dernier_etat", modeles._EnService())
    monkeypatch.setattr(modeles, "_a_relire_apres", float("inf"))


@pytest.fixture(autouse=True)
def _disque_de_la_machine_ignore(monkeypatch):
    """La garde du disque (services/stockage.py) lirait celui de la machine qui lance les tests : sous 15 % d'espace libre,
    tous les dépôts des tests étaient refusés. Les tests de la garde posent leur propre disque."""
    from services import stockage
    monkeypatch.setattr(stockage, "_espace_disque", lambda chemin: (100 * stockage.GO, 50 * stockage.GO))


@pytest.fixture(autouse=True)
def _lectures_champs_critiques_vides():
    """Le petit cache des champs critiques lus (D-05, clé : projet, lot, empreinte des données) vit dans le processus :
    la base est refaite à chaque test, le cache aussi (sinon un projet de même id hérite des champs du test d'avant)."""
    from routers.analysis import _LECTURES_CF
    _LECTURES_CF.clear()


@pytest.fixture(autouse=True)
def _reset_schema():
    """Rebuild a clean schema before each test — avoids cross-test bleed."""
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    # Durcissement anti-flakiness : les endpoints d'upload lancent des threads
    # démons ("synorix-*") qui écrivent en base ; sans join, ils survivent au
    # test et percutent le drop_all du test suivant. Join ASSERTÉ (R15) : un
    # thread encore vivant après le délai est un vrai problème, on le révèle.
    import threading
    _straggler = None
    for t in threading.enumerate():
        if t.name.startswith("synorix-") and t.is_alive():
            t.join(timeout=30)
            if t.is_alive():
                _straggler = t.name
    assert _straggler is None, f"thread de fond non terminé après 30s: {_straggler}"


@pytest.fixture
def db_session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def test_org(db_session):
    org = Organization(id="org-test-1", name="Synorix Test BTP")
    db_session.add(org)
    db_session.commit()
    db_session.refresh(org)
    return org


@pytest.fixture
def test_user(db_session, test_org):
    user = User(
        id="user-test-1",
        email="test@example.com",
        name="Test User",
        organization_id=test_org.id,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture
def client(test_user):
    """FastAPI TestClient with DB + auth dependencies overridden."""

    def _override_get_db():
        session = SessionLocal()
        try:
            yield session
        finally:
            session.close()

    def _override_get_auth_user(request: Request):
        # Pose la clé de rate-limit par org, comme le vrai get_auth_user (S1.2).
        request.state.rl_key = f"org:{test_user.organization_id}"
        return test_user

    from routers.auth import get_auth_user_short
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_auth_user] = _override_get_auth_user
    app.dependency_overrides[get_auth_user_short] = _override_get_auth_user
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _journal_des_effacements_jetable(monkeypatch, tmp_path):
    """Le journal des effacements vit hors de la base (services/journal_effacements.py) : en test il s'écrit dans le
    dossier jetable du test, jamais dans `uploads/`."""
    monkeypatch.setenv("SYNORIX_JOURNAL_EFFACEMENTS", str(tmp_path / "journal" / "effacements.jsonl"))


@pytest.fixture(autouse=True)
def _depot_ia_jamais_reelle(monkeypatch):
    """Aucun appel payant en test : l'extraction du dépôt par rubrique refuse de parler au fournisseur. Les tests du
    dépôt installent un modèle simulé (tests/depot_fabrique.py : `modele`)."""
    from services.ai import depot_extracteur

    def _interdit(systeme, texte):
        raise AssertionError("appel IA réel interdit en test : utilisez la fixture `modele`")

    monkeypatch.setattr(depot_extracteur, "_call_haiku", _interdit)


@pytest.fixture(autouse=True)
def _clerk_jamais_reel(monkeypatch):
    """S-03 — la suppression du compte appelle l'API Backend de Clerk : jamais en test (les tests dédiés installent un
    faux Clerk, tests/test_resiliation_compte_s03.py)."""
    import httpx
    vrai = httpx.delete

    def _garde(url, *a, **kw):
        if "api.clerk.com" in str(url):
            raise AssertionError("appel réel à Clerk interdit en test")
        return vrai(url, *a, **kw)
    monkeypatch.setattr(httpx, "delete", _garde)
