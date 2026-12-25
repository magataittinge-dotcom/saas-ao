"""Tâche Celery : veille des modèles d'IA, chaque lundi (planifiée par le beat de tasks/check_expiry.py).

Une version plus récente, pas plus chère, passe un examen payant et sert si elle le réussit (services/ai/adoption.py), sauf si
`MODELES_ADOPTION_AUTO=false`. Un e-mail à l'exploitant (`ALERTES_EMAIL`) seulement s'il y a du nouveau :
services/ai/veille_modeles.py."""
from tasks.check_expiry import celery_app


@celery_app.task(name="tasks.veille_modeles_ia.verifier_modeles")
def verifier_modeles_tache() -> dict:
    from services.ai.veille_modeles import passage_hebdomadaire

    return passage_hebdomadaire()
