"""Tâche Celery : filet de la suppression du compte programmée (D23).

Planifiée chaque jour par le beat (tasks/check_expiry.py). Une demande de suppression dont la date (fin de la période
payée) est passée est exécutée si le webhook `customer.subscription.deleted` n'est jamais arrivé, après vérification
chez le fournisseur de paiement qu'aucun abonnement payant ne vit encore (services/resiliation_compte.py).

Le même passage entretient le journal des effacements tenu hors de la base (audit de décembre, point 20) : il en
retire les lignes plus vieilles que les sauvegardes, puis vérifie que la base ne le contredit pas (une sauvegarde
restaurée sans rejeu ferait revenir des données effacées : l'exploitant est prévenu, rien n'est refait d'office)."""
import logging

from tasks.check_expiry import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="tasks.suppression_comptes.executer_suppressions_echues")
def executer_suppressions_echues_tache() -> int:
    from database import SessionLocal
    from services.resiliation_compte import executer_suppressions_echues

    db = SessionLocal()
    try:
        faites = executer_suppressions_echues(db)
        entretenir_le_journal(db)
        return faites
    finally:
        db.close()


def entretenir_le_journal(db) -> None:
    """Ne fait jamais échouer le filet des suppressions : un échec ici part à l'exploitant (ligne ERROR, sans aucune
    donnée) et le passage du lendemain réessaie."""
    from services import journal_effacements, rejeu_effacements
    try:
        journal_effacements.elaguer()
        rejeu_effacements.surveiller(db)
    except Exception as exc:
        db.rollback()
        logger.error("ALERTE journal des effacements : entretien quotidien en échec (%s) ; le journal n'a été ni "
                     "élagué ni comparé à la base aujourd'hui", type(exc).__name__)
