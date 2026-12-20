"""Tâche Celery : essai du suivi des erreurs dans le worker (envoyée par `POST /api/ops/erreur-volontaire?ou=worker`,
jamais planifiée). Elle lève une erreur exprès : la voir arriver chez le service de suivi prouve que le worker y est
branché (services/suivi_erreurs.py)."""
from tasks.check_expiry import celery_app

NOM = "tasks.essai_suivi.lever"


@celery_app.task(name=NOM, ignore_result=True)
def lever_tache() -> None:
    from services.suivi_erreurs import ErreurVolontaire

    raise ErreurVolontaire("Essai du suivi des erreurs : erreur levée exprès dans le worker")
