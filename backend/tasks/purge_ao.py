"""Tâche Celery : purge des AO supprimés depuis plus de N jours (B18).

Planifiée par le beat (tasks/check_expiry.py). Réglages : ``SYNORIX_PURGE_AO_JOURS`` (30) et
``SYNORIX_PURGE_AO_ACTIVE`` (0 = simulation : compte et journalise, ne supprime rien). Un dossier en échec ou laissé
de côté, et, le lundi, une simulation qui laisse des AO sur le serveur, partent à l'exploitant
(``services/purge_ao.signaler_a_l_exploitant``)."""
import logging

from tasks.check_expiry import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="tasks.purge_ao.purger_ao_supprimes")
def purger_ao_supprimes_tache() -> dict:
    from database import SessionLocal
    from services import purge_ao

    db = SessionLocal()
    try:
        bilan = purge_ao.purger_ao_supprimes(db)
    finally:
        db.close()
    try:
        purge_ao.signaler_a_l_exploitant(bilan)
    except Exception as exc:                # le message à l'exploitant ne fait jamais échouer la purge
        logger.warning("Purge AO : message à l'exploitant en échec (%s)", type(exc).__name__)
    return bilan.en_dict()
