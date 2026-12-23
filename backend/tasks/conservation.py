"""Tâche Celery : les durées de conservation annoncées aux clients (politique de confidentialité, § 4), chaque jour.

Planifiée par le beat (tasks/check_expiry.py). Chaque durée est appliquée à part : un échec est écrit au journal (type
et endroit du code, aucune donnée) et n'empêche pas les suivantes ; le passage du lendemain réessaie. Les AO supprimés
ont leur propre tâche (tasks/purge_ao.py)."""
import logging

from tasks.check_expiry import celery_app

logger = logging.getLogger(__name__)


def _corbeille(db) -> dict:
    """Pièces du coffre-fort, références et qualifications supprimées depuis plus de 30 jours."""
    from services import purge_corbeille
    bilan = purge_corbeille.purger_corbeille(db)
    purge_corbeille.signaler_a_l_exploitant(bilan)
    return bilan.en_dict()


def _lignes_anciennes(db) -> dict:
    """Journal d'audit, notifications, registre des AO offerts : par l'âge seul."""
    from services import durees_conservation
    return durees_conservation.appliquer(db)


def _apercus(db) -> int:
    """Images d'aperçu que personne n'a revues."""
    from services import durees_conservation
    return durees_conservation.oublier_les_apercus()


def _comptes_inactifs(db) -> dict:
    """Comptes que personne n'a ouverts depuis 24 mois : deux messages, puis la suppression."""
    from services import comptes_inactifs
    bilan = comptes_inactifs.passer(db)
    comptes_inactifs.signaler_a_l_exploitant(bilan)
    return bilan.en_dict()


_DUREES = {"corbeille": _corbeille, "lignes_anciennes": _lignes_anciennes, "apercus": _apercus,
           "comptes_inactifs": _comptes_inactifs}


@celery_app.task(name="tasks.conservation.appliquer_les_durees")
def appliquer_les_durees_tache() -> dict:
    from database import SessionLocal
    from services.journaux import motif

    resultats: dict = {}
    for duree, appliquer in _DUREES.items():
        db = SessionLocal()
        try:
            resultats[duree] = appliquer(db)
        except Exception as exc:
            resultats[duree] = None
            logger.error("ALERTE durées de conservation : « %s » en échec (%s) ; nouvel essai demain", duree, motif(exc))
        finally:
            db.close()
    return resultats
