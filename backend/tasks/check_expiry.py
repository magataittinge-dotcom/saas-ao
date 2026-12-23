"""
Celery task: daily check of document expirations for all organizations.
"""
from celery import Celery
from celery.schedules import crontab
from celery.signals import after_setup_logger, after_setup_task_logger, beat_init, celeryd_after_setup
from config import get_settings

from services.durcissement import interdire_lecture_memoire
from services.sante import PERIODE_BATTEMENT_S

interdire_lecture_memoire()   # environ du worker illisible par les processus du même utilisateur (hérité par les enfants prefork)

settings = get_settings()

celery_app = Celery("saas_ao", broker=settings.REDIS_URL, backend=settings.REDIS_URL)


# Suivi des erreurs (services/suivi_erreurs.py) : allumé au démarrage du worker (journal prêt, processus enfants pas
# encore lancés : ils en héritent) et du beat. Ces signaux ne partent pas dans l'API, qui importe aussi ce module.
@celeryd_after_setup.connect
def _suivre_les_erreurs_du_worker(**_):
    from services import suivi_erreurs
    suivi_erreurs.initialiser("worker")


@beat_init.connect
def _suivre_les_erreurs_du_beat(**_):
    from services import suivi_erreurs
    suivi_erreurs.initialiser("beat")


# Journal du worker et du beat : Celery pose ses propres sorties ; elles passent par les masques de l'API
# (services/journaux.py), pour qu'une erreur ne laisse au journal ni adresse e-mail, ni nom de fichier, ni valeur SQL.
@after_setup_logger.connect
@after_setup_task_logger.connect
def _masquer_le_journal(logger, **_):
    from services import journaux
    journaux.proteger(logger)


celery_app.conf.beat_schedule = {
    "check-expiry-daily": {
        "task": "tasks.check_expiry.check_all_expirations",
        "schedule": 86400,  # 24 hours
    },
    # B18 — purge des AO supprimés depuis plus de N jours. Simulation tant que
    # SYNORIX_PURGE_AO_ACTIVE n'est pas à 1 (comptes journalisés, rien supprimé).
    "purge-ao-supprimes-daily": {
        "task": "tasks.purge_ao.purger_ao_supprimes",
        "schedule": 86400,
    },
    # Durées de conservation annoncées aux clients (politique de confidentialité, § 4), hors AO supprimés.
    "durees-de-conservation-daily": {
        "task": "tasks.conservation.appliquer_les_durees",
        "schedule": 86400,
    },
    # D23 — filet de la suppression du compte programmée : demandes échues sans webhook reçu.
    "suppressions-comptes-echues-daily": {
        "task": "tasks.suppression_comptes.executer_suppressions_echues",
        "schedule": 86400,
    },
    # Veille — avis de marché du BOAMP (données publiques), toutes les 6 heures.
    "veille-boamp-6h": {
        "task": "tasks.veille_boamp.synchroniser_veille",
        "schedule": 21600,
    },
    # Dépôt par rubrique — reprise des lectures reportées (plafond du jour / du mois / file pleine), toutes les heures,
    # dans la limite des plafonds de chaque entreprise (services/depot_budget.py).
    "depot-lectures-differees-1h": {
        "task": "tasks.depot_lectures.reprendre_lectures_differees",
        "schedule": 3600,
    },
    # Veille des modèles d'IA — chaque lundi à 6 h UTC (7 h ou 8 h à Paris) : lecture du catalogue des modèles, sans
    # appel payant ; un e-mail à l'exploitant seulement s'il y a du nouveau (services/ai/veille_modeles.py).
    "veille-modeles-ia-lundi": {
        "task": "tasks.veille_modeles_ia.verifier_modeles",
        "schedule": crontab(minute=0, hour=6, day_of_week=1),
    },
    # Sauvegarde de nuit (3 h, hors de Celery) — chaque matin à 6 h 30 UTC : un e-mail à l'exploitant si elle n'est pas
    # allée au bout (services/sauvegardes.py).
    "sauvegarde-de-nuit-chaque-matin": {
        "task": "tasks.sauvegardes.surveiller",
        "schedule": crontab(minute=30, hour=6),
    },
    # Santé — battement des tâches planifiées : la tâche écrit l'heure dans Redis, `/api/health` la relit et répond
    # 503 quand le dernier battement a plus de 15 minutes (services/sante.py).
    "battement-sante-5min": {
        "task": "tasks.battement.battre",
        "schedule": PERIODE_BATTEMENT_S,
    },
}


@celery_app.task
def check_all_expirations():
    from database import SessionLocal
    from models.organization import Organization
    from services.expiry_checker import refresh_organization_statuses
    from services.notifications import run_daily_scan

    db = SessionLocal()
    try:
        orgs = db.query(Organization).all()
        for org in orgs:
            refresh_organization_statuses(org.id, db)
        # C23 — notifications quotidiennes (deadlines J-3/J-1, docs expirants,
        # relance 30 j). Idempotent via dedup_key : peut tourner plusieurs fois.
        run_daily_scan(db)
    finally:
        db.close()
