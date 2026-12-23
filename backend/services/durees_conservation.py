"""Durées de conservation qui ne tiennent qu'à l'âge (politique de confidentialité, § 4), appliquées chaque jour par
``tasks/conservation.py`` :
- journal d'audit : 24 mois ;
- notifications de l'appli : 12 mois (l'écran n'en montre que les 50 dernières) ;
- registre des AO offerts déjà utilisés : 3 ans (``registre_essais.CONSERVATION``) ;
- images d'aperçu (pages d'un DCE, fiches de l'entreprise) : 30 jours sans être revues.

Toujours réelles, sans simulation : aucun travail de client n'y est perdu, et leur seule règle est une date. Une durée
annoncée en mois est tenue en jours, sans jamais la dépasser (24 mois = 730 jours).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import NamedTuple

from sqlalchemy import and_, delete, exists, func, not_, select
from sqlalchemy.orm import Session

from models.audit_log import AuditLog
from models.essai_consomme import EssaiConsomme
from models.notification import Notification
from models.project import Project
from services import notifications, registre_essais

logger = logging.getLogger(__name__)

JOURNAL_AUDIT_JOURS = 730
NOTIFICATIONS_JOURS = 365
APERCUS_JOURS = 30
_PAR_LOT = 5_000


# « Avez-vous eu un retour ? » ne part qu'une fois par AO, et c'est sa ligne qui le retient (notifications.run_daily_scan) :
# tant que l'AO existe, l'effacer la ferait repartir, par e-mail, un an plus tard.
_RELANCE_A_RETENIR = and_(
    Notification.type == notifications.RELANCE_30J,
    exists(select(Project.id).where(
        Project.id == func.substr(Notification.dedup_key, len(notifications.RELANCE_30J) + 2))))


class Regle(NamedTuple):
    cle: str
    date: object                     # la colonne qui dit l'âge
    duree: timedelta
    sauf: object = None


REGLES = (
    Regle("journal_d_audit", AuditLog.created_at, timedelta(days=JOURNAL_AUDIT_JOURS)),
    Regle("notifications", Notification.created_at, timedelta(days=NOTIFICATIONS_JOURS), sauf=_RELANCE_A_RETENIR),
    Regle("registre_des_essais", EssaiConsomme.consomme_le, registre_essais.CONSERVATION),
)


def effacer(db: Session, regle: Regle, maintenant: datetime | None = None, par_lot: int = _PAR_LOT) -> int:
    """Efface les lignes plus vieilles que la règle ; rend leur nombre. Par lots validés un à un : le journal d'audit
    peut compter des millions de lignes, jamais une transaction ni un verrou de cette taille."""
    table = regle.date.class_.__table__
    cle, = table.primary_key.columns
    condition = regle.date < (maintenant or datetime.utcnow()) - regle.duree
    if regle.sauf is not None:
        condition = and_(condition, not_(regle.sauf))
    total = 0
    while True:
        lot = db.execute(delete(table).where(cle.in_(select(cle).where(condition).limit(par_lot)))).rowcount
        db.commit()
        total += lot
        if lot < par_lot:
            return total


def appliquer(db: Session, maintenant: datetime | None = None) -> dict:
    """Le passage quotidien : {règle: nombre de lignes effacées}. Lève si la base refuse ; ce qui est déjà validé
    reste effacé, le passage du lendemain reprend."""
    bilan = {regle.cle: effacer(db, regle, maintenant) for regle in REGLES}
    logger.info("Durées de conservation : %s", ", ".join(f"{cle} {n}" for cle, n in bilan.items()))
    return bilan


def oublier_les_apercus() -> int:
    """Images que personne n'a revues depuis ``APERCUS_JOURS`` jours, dans les deux caches. Une image survit au fichier
    qu'elle montre : sans cette limite, une page d'un AO supprimé ou l'équipe d'une entreprise partie resteraient sur
    le disque tant que le cache n'est pas plein."""
    from services import cache_apercus, fiches_rendu
    nombre = sum(cache.oublier(APERCUS_JOURS) for cache in (cache_apercus.cache_par_defaut(),
                                                            fiches_rendu.cache_fiches()))
    logger.info("Images d'aperçu non revues depuis %d jours : %d effacée(s)", APERCUS_JOURS, nombre)
    return nombre
