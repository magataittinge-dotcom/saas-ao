"""La file des e-mails de notification (audit de décembre, point 17).

Un e-mail partait pendant la transaction qui créait sa notification. Une erreur plus loin annulait la notification, et le
passage suivant renvoyait l'e-mail ; un serveur d'e-mails injoignable le perdait pour de bon. `notifications.notify`
écrit maintenant `email_apres` avec la notification, et le worker relit la file toutes les deux minutes (tasks/emails.py) :

1. il réserve les notifications d'une entreprise : `email_apres` repoussé de `DELAI`, validé avant de parler au réseau, sans
   base ouverte ensuite. Un autre passage ne les voit plus ;
2. il envoie UN e-mail à l'entreprise, qui les contient toutes : trois pièces à renouveler le même matin ne font pas trois
   e-mails ;
3. parti, ou refusé pour de bon : `email_apres` redevient NULL. Pas parti : la réservation s'éteint d'elle-même, un passage
   suivant réessaie. Un doublon ne reste possible que si le worker est coupé entre la remise du message et cette écriture.

Une notification de plus de `UTILE` n'est plus envoyée : elle dirait « demain » pour aujourd'hui. Elle reste dans l'appli, et
une ligne d'erreur le dit à l'exploitant."""
from __future__ import annotations

import logging
import smtplib
from datetime import datetime, timedelta
from typing import NamedTuple, Optional

from sqlalchemy import func, update
from sqlalchemy.orm import Session

from config import get_settings
from models.notification import Notification
from models.user import User
from services import notifications
from services.journaux import motif

logger = logging.getLogger(__name__)

DELAI = timedelta(minutes=15)
UTILE = timedelta(hours=12)
PAR_PASSAGE = 50                                             # entreprises servies en un passage
_URGENCE = {"deadline_j1": 0, "deadline_j3": 1}
# Le serveur d'e-mails a répondu, et c'est CE message qu'il refuse ; toute autre panne vaut pour les suivants aussi.
_PROPRE_AU_MESSAGE = (smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError)


def _refuse_pour_de_bon(exc: Exception) -> bool:
    """Le même message serait refusé de nouveau : code 5xx, ou adresse que le protocole ne sait pas écrire."""
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return all(code >= 500 for code, _raison in exc.recipients.values())
    if isinstance(exc, smtplib.SMTPDataError):
        return exc.smtp_code >= 500
    return isinstance(exc, (smtplib.SMTPNotSupportedError, ValueError))


class _Message(NamedTuple):
    id: str
    type: str
    titre: str
    corps: str
    lien: Optional[str]


def _reserver(db: Session, organization_id: str, maintenant: datetime) -> tuple[list[_Message], list[str]]:
    """Les notifications à envoyer à cette entreprise, retirées de la file pour `DELAI`, et les adresses de ses membres."""
    lignes = (db.query(Notification)
              .filter(Notification.organization_id == organization_id, Notification.email_apres <= maintenant)
              .order_by(Notification.created_at).with_for_update(skip_locked=True).all())
    messages = [_Message(n.id, n.type, n.titre, n.corps or "", notifications.lien_de(n.type, n.project_id)) for n in lignes]
    for n in lignes:
        n.email_apres = maintenant + DELAI
    adresses = [a for (a,) in db.query(User.email).filter(User.organization_id == organization_id) if a]
    db.commit()
    return sorted(messages, key=lambda m: _URGENCE.get(m.type, 9)), adresses


def _composer(messages: list[_Message]) -> tuple[str, str]:
    """(sujet, texte) : le plus pressé en sujet, chaque notification avec le lien de sa page."""
    site = get_settings().FRONTEND_URL.rstrip("/")
    autres = len(messages) - 1
    sujet = messages[0].titre + (f" (et {autres} autre{'s' if autres > 1 else ''})" if autres else "")
    blocs = ["\n".join(ligne for ligne in (m.titre if autres else "", m.corps, f"Ouvrir : {site}{m.lien}" if m.lien else "")
                       if ligne) for m in messages]
    return sujet, "\n\n".join(blocs)


def _sortir_de_la_file(db: Session, *conditions) -> int:
    lignes = db.execute(update(Notification).where(*conditions).values(email_apres=None)
                        .execution_options(synchronize_session=False)).rowcount
    db.commit()
    return lignes


def passer(db: Session, maintenant: Optional[datetime] = None) -> dict:
    """Un passage : {"partis": e-mails remis, "remis": notifications à réessayer, "abandonnees": notifications périmées}."""
    maintenant = maintenant or datetime.utcnow()
    bilan = {"partis": 0, "remis": 0, "abandonnees": _sortir_de_la_file(
        db, Notification.email_apres.isnot(None), Notification.created_at < maintenant - UTILE)}
    if bilan["abandonnees"]:
        logger.error("ALERTE e-mails : %d notification(s) jamais envoyée(s) en %d heures ; elles restent dans l'appli",
                     bilan["abandonnees"], UTILE.total_seconds() // 3600)
    if not notifications._smtp_configured():
        return bilan
    entreprises = [o for (o,) in db.query(Notification.organization_id).filter(Notification.email_apres <= maintenant)
                   .group_by(Notification.organization_id).order_by(func.min(Notification.email_apres)).limit(PAR_PASSAGE)]
    for organization_id in entreprises:
        messages, adresses = _reserver(db, organization_id, maintenant)
        if not messages:
            continue
        try:
            if adresses:
                notifications._send_email(adresses, *_composer(messages))
                bilan["partis"] += 1
        except Exception as exc:
            if not _refuse_pour_de_bon(exc):
                bilan["remis"] += len(messages)
                logger.warning("E-mail de notification remis à plus tard (org=%s, %s)", organization_id, motif(exc))
                if isinstance(exc, _PROPRE_AU_MESSAGE):
                    continue
                break                                        # injoignable : inutile d'attendre dix secondes par entreprise
            logger.warning("E-mail de notification refusé, il ne repartira pas (org=%s, %s)", organization_id, motif(exc))
        _sortir_de_la_file(db, Notification.id.in_([m.id for m in messages]))
    return bilan
