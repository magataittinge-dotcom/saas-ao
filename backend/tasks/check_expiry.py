"""
Celery task: daily check of document expirations for all organizations.
"""
import logging

from celery import Celery
from celery.schedules import crontab
from celery.signals import after_setup_logger, after_setup_task_logger, beat_init, celeryd_after_setup
from config import get_settings

from services.durcissement import interdire_lecture_memoire
from services.sante import PERIODE_BATTEMENT_S

logger = logging.getLogger(__name__)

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


# Une tâche coupée par un redémarrage n'est plus perdue : elle n'est acquittée qu'à sa fin, et Redis la rend au bout de
# `visibility_timeout`. Toutes sont rejouables. La limite de temps reste sous ce délai : sans elle, une tâche plus longue
# serait rendue pendant qu'elle tourne encore, et une tâche pendue garderait l'un des deux processus pour toujours. Un
# processus tué (mémoire) n'est PAS rejoué : la tâche qui l'a tué le tuerait de nouveau, sans fin.
celery_app.conf.update(
    task_acks_late=True,
    worker_prefetch_multiplier=1,        # une tâche longue n'en retient pas d'autres derrière elle
    task_soft_time_limit=45 * 60,
    task_time_limit=50 * 60,
    broker_transport_options={"visibility_timeout": 60 * 60},
)

# Les passages quotidiens ont une heure fixe (UTC) : « toutes les 24 heures » suivait l'heure du dernier déploiement, et
# une alerte « remise demain » pouvait partir le soir. Les effacements passent après la sauvegarde de 3 h.
celery_app.conf.beat_schedule = {
    # Expirations du coffre-fort, puis alertes de remise : 6 h à Paris l'hiver, 7 h l'été.
    "check-expiry-daily": {
        "task": "tasks.check_expiry.check_all_expirations",
        "schedule": crontab(minute=0, hour=5),
    },
    # E-mails des notifications, en file (services/file_emails.py). Un passage en retard est inutile : le suivant fait tout.
    "emails-en-file-2min": {
        "task": "tasks.emails.envoyer",
        "schedule": 120,
        "options": {"expires": 110},
    },
    # B18 — purge des AO supprimés depuis plus de N jours. Simulation tant que
    # SYNORIX_PURGE_AO_ACTIVE n'est pas à 1 (comptes journalisés, rien supprimé).
    "purge-ao-supprimes-daily": {
        "task": "tasks.purge_ao.purger_ao_supprimes",
        "schedule": crontab(minute=0, hour=4),
    },
    # Durées de conservation annoncées aux clients (politique de confidentialité, § 4), hors AO supprimés.
    "durees-de-conservation-daily": {
        "task": "tasks.conservation.appliquer_les_durees",
        "schedule": crontab(minute=20, hour=4),
    },
    # D23 — filet de la suppression du compte programmée : demandes échues sans webhook reçu.
    "suppressions-comptes-echues-daily": {
        "task": "tasks.suppression_comptes.executer_suppressions_echues",
        "schedule": crontab(minute=40, hour=4),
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
    from services.journaux import motif
    from services.notifications import run_daily_scan

    db = SessionLocal()
    try:
        for (org_id,) in db.query(Organization.id).all():
            try:
                refresh_organization_statuses(org_id, db)
            except Exception as exc:     # une entreprise en échec ne prive pas les autres de leurs alertes
                db.rollback()
                logger.error("ALERTE coffre-fort : statuts non relus (org=%s, %s)", org_id, motif(exc))
        # C23 — remises proches, pièces qui expirent, relance 30 j. Rejouable : une notification n'est émise qu'une fois.
        run_daily_scan(db)
    finally:
        db.close()
