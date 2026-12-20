"""Tâche Celery : veille des modèles d'IA, chaque lundi (planifiée par le beat de tasks/check_expiry.py).

Lecture du catalogue des modèles seulement : aucun appel payant, aucun modèle changé. Un e-mail à l'exploitant
(`ALERTES_EMAIL`) seulement s'il y a du nouveau : services/ai/veille_modeles.py."""
from tasks.check_expiry import celery_app


@celery_app.task(name="tasks.veille_modeles_ia.verifier_modeles")
def verifier_modeles_tache() -> dict:
    from services.ai.veille_modeles import passage_hebdomadaire

    return passage_hebdomadaire()
