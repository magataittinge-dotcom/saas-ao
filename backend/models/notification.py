import uuid
from datetime import datetime
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, String, Text, text
from database import Base

# Types de notifications V1 — ton sobre, jamais marketing (CLAUDE.md).
NOTIFICATION_TYPES = [
    "analysis_ready",
    "memoire_ready",
    "analysis_stopped",
    "memoire_stopped",
    "deadline_j3",
    "deadline_j1",
    "doc_expiring",
    "relance_30j",
    "export_donnees",
]


class Notification(Base):
    __tablename__ = "notifications"
    # D-07 (migration 0037) : la liste d'une organisation (les 50 dernières) lit cet index, sans parcourir celles
    # des autres organisations.
    # Migration 0041 : la file des e-mails, quelques lignes parmi toutes, relue toutes les deux minutes.
    __table_args__ = (
        Index("ix_notifications_org_created", "organization_id", "created_at"),
        Index("ix_notifications_email_apres", "email_apres", postgresql_where=text("email_apres IS NOT NULL"),
              sqlite_where=text("email_apres IS NOT NULL")),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    organization_id = Column(
        String, ForeignKey("organizations.id"), nullable=False, index=True,
    )
    # L'AO dont elle parle : le lien de la cloche et de l'e-mail ; elle s'efface avec lui (services/purge_ao.py).
    project_id = Column(String, ForeignKey("projects.id"), nullable=True, index=True)
    type = Column(String(40), nullable=False)
    titre = Column(String(255), nullable=False)
    corps = Column(Text, nullable=True)
    read = Column(Boolean, nullable=False, default=False, server_default="false", index=True)
    # Idempotence : le job quotidien peut tourner N fois — une notification
    # portant une dedup_key déjà émise n'est jamais recréée.
    dedup_key = Column(String(255), nullable=True, unique=True)
    # E-mail à envoyer, pas avant cette heure (UTC) ; NULL : rien à envoyer, ou plus rien (services/file_emails.py).
    email_apres = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
