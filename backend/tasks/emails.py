"""Tâche Celery : les e-mails de notification en file, toutes les deux minutes (services/file_emails.py).

Planifiée par le beat (tasks/check_expiry.py). Résultat non gardé : 720 clés par jour pour rien."""
from tasks.check_expiry import celery_app


@celery_app.task(name="tasks.emails.envoyer", ignore_result=True)
def envoyer_tache() -> None:
    from database import SessionLocal
    from services import file_emails

    db = SessionLocal()
    try:
        file_emails.passer(db)
    finally:
        db.close()
