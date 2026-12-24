from urllib.parse import urlparse

from sqlalchemy import JSON, String, Text, create_engine, event, inspect
from sqlalchemy.orm import declarative_base, sessionmaker

from config import get_settings
from services.texte_libre import sans_controles

settings = get_settings()


# Une requête n'attend jamais un verrou plus longtemps : au-delà elle échoue (503, `services/base_occupee.py`). Sans cette
# borne, deux demandes qui s'attendent l'une l'autre par la boucle d'événements figent toute l'API jusqu'au redémarrage
# (tests/test_api_jamais_figee.py). Les migrations n'ont pas cette borne (alembic/env.py crée son propre moteur).
ATTENTE_VERROU_S = 15


def build_engine_kwargs(database_url: str) -> dict:
    """kwargs de create_engine selon le type de base — extrait pour être
    testable sans connexion (O5, audit prod)."""
    scheme = urlparse(database_url).scheme
    is_sqlite = scheme.startswith("sqlite")
    is_sqlite_memory = is_sqlite and (
        ":memory:" in database_url or "mode=memory" in database_url
    )
    # hide_parameters : le texte d'une erreur SQL ne recopie pas les valeurs de la requête (texte d'un mémoire, noms).
    kwargs: dict = {"pool_pre_ping": True, "hide_parameters": True}
    if scheme.startswith("postgres"):
        # O5 : (pool_size + max_overflow) × nb de process ≤ max_connections.
        # 15 conn max/process × (4 workers API + 2 Celery) = 90 < 100 (défaut
        # Postgres, moins ~3 réservées superuser). pool_recycle : ne jamais
        # garder une connexion > 30 min (zombies après restart Postgres).
        kwargs.update({
            "pool_size": 10,
            "max_overflow": 5,
            "pool_recycle": 1800,
            "connect_args": {"options": f"-c client_encoding=utf8 -c lock_timeout={int(ATTENTE_VERROU_S * 1000)}"},
        })
    elif is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False}
        if is_sqlite_memory:
            # `:memory:` n'existe qu'au sein d'UNE connexion → StaticPool obligatoire.
            from sqlalchemy.pool import StaticPool
            kwargs["poolclass"] = StaticPool
        # SQLite sur fichier (tests) : pool par défaut → une connexion par thread,
        # ce qui évite le partage d'une seule connexion entre threads détachés (R15).
    return kwargs


_scheme = urlparse(settings.DATABASE_URL).scheme
_is_sqlite = _scheme.startswith("sqlite")
_is_sqlite_memory = _is_sqlite and (
    ":memory:" in settings.DATABASE_URL or "mode=memory" in settings.DATABASE_URL
)

engine = create_engine(settings.DATABASE_URL, **build_engine_kwargs(settings.DATABASE_URL))

if _is_sqlite and not _is_sqlite_memory:
    # WAL : lecteurs et écrivain ne se bloquent pas. busy_timeout : un verrou
    # transitoire attend au lieu d'échouer immédiatement (« database is locked »).
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record):  # pragma: no cover (tests only)
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


@event.listens_for(Base, "before_insert", propagate=True)
@event.listens_for(Base, "before_update", propagate=True)
def _des_textes_qui_s_ecrivent_partout(mapper, _connexion, objet):
    """Un signe invisible collé dans un champ n'entre pas en base, d'où qu'il vienne : il ferait échouer les exports, et PostgreSQL refuse
    le caractère nul."""
    etat = inspect(objet)
    for attribut in mapper.column_attrs:
        type_ = attribut.columns[0].type
        for valeur in (etat.attrs[attribut.key].history.added or ()) if isinstance(type_, (String, JSON)) else ():
            if isinstance(valeur, (str, dict, list)):
                propre = sans_controles(valeur, "\n" if isinstance(type_, (Text, JSON)) else " ")
                if propre != valeur:
                    setattr(objet, attribut.key, propre)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def rendre_connexion(db) -> None:
    """Rend la connexion au pool avant d'envoyer une réponse longue (fichier, flux).

    Depuis FastAPI 0.118, la session de `get_db` n'est fermée qu'après l'envoi
    complet de la réponse. Derrière nginx sans tampon (`proxy_buffering off`,
    docs/DEPLOYMENT.md), un téléchargement lent garderait sa connexion du pool
    jusqu'au bout ; FastAPI 0.111 la rendait avant l'envoi. Les objets déjà
    chargés restent lisibles ; la fermeture de `get_db` ne fait ensuite rien.
    """
    db.close()
