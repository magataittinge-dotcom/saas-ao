"""Tâche Celery : la sauvegarde de nuit est-elle allée au bout ? Chaque matin (planifiée par le beat de
tasks/check_expiry.py) ; un e-mail à l'exploitant seulement si non : services/sauvegardes.py."""
from tasks.check_expiry import celery_app


@celery_app.task(name="tasks.sauvegardes.surveiller")
def surveiller_sauvegardes_tache() -> list:
    from services import sauvegardes

    return sauvegardes.surveiller()
