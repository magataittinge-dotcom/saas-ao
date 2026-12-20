"""Tâche Celery : battement des tâches planifiées, toutes les 5 minutes (planifiée par le beat, tasks/check_expiry.py).

Elle écrit l'heure dans Redis ; `/api/health` la relit (services/sante.py). Plus de battement depuis 15 minutes : le
beat, la file ou le worker est arrêté, et la sonde répond 503. Résultat non gardé (288 clés par jour pour rien)."""
from tasks.check_expiry import celery_app


@celery_app.task(name="tasks.battement.battre", ignore_result=True)
def battre_tache() -> None:
    from services import sante

    sante.marquer_battement()
