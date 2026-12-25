"""Le plan du mémoire (B1, migration 0034) : une ligne par dossier et par lot.

``parties`` : liste ordonnée de ``{cle, titre, retiree, attendue, fiche}`` (voir services/plan_memoire.py), plus ``chapitre``
quand le plan suit celui de l'acheteur. La rédaction suit un plan VALIDÉ (``valide_le`` renseigné ; toute modification des parties le
remet à valider) ; même sans validation, celui de l'acheteur, et celui d'un mémoire qui a une limite de pages
(``services/plan_dossier._plan_suivi``).

``longueur`` (migration 0051) : ``{pages, dossier}``, les pages que l'entreprise donne à ce mémoire (0 : aucune limite) et celles que le
dossier disait alors (None : aucune) ; vide, elle suit le dossier. Voir ``services/limite_pages.py``.
"""
import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint

from database import Base


class PlanMemoire(Base):
    __tablename__ = "plans_memoire"
    __table_args__ = (UniqueConstraint("project_id", "lot", name="uq_plans_memoire_projet_lot"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id = Column(String, ForeignKey("projects.id"), nullable=False, index=True)
    organization_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    lot = Column(String(64), nullable=False, default="", server_default="")
    parties = Column(JSON, nullable=False)
    longueur = Column(JSON(none_as_null=True), nullable=True)
    valide_le = Column(DateTime, nullable=True)
    version = Column(Integer, nullable=False, default=1, server_default="1")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
