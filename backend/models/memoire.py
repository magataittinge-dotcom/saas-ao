import uuid
from datetime import datetime
from sqlalchemy import Column, String, Integer, Boolean, DateTime, JSON, ForeignKey, UniqueConstraint
from sqlalchemy.orm import relationship
from database import Base


class MemoireTechnique(Base):
    """Le mémoire d'UN lot (migration 0045) : il se lit et s'écrit par `services/lots_suivis.py`, jamais par le seul projet."""
    __tablename__ = "memoires_techniques"
    __table_args__ = (UniqueConstraint("project_id", "lot", name="uq_memoires_techniques_projet_lot"),)

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id = Column(String, ForeignKey("projects.id"), nullable=False)
    lot = Column(String(64), nullable=False, default="", server_default="")      # « lot1 » ; vide : le dossier entier
    content_json = Column(JSON, nullable=False)
    version = Column(Integer, default=1)
    generated_at = Column(DateTime, default=datetime.utcnow)
    variables = Column(JSON, nullable=True)  # nb_ouvriers, delai, interlocuteur_id, particularites
    # C9a — overrides de profil LOCAUX à ce mémoire (ARCH §3.7) : modifiés au
    # pre-flight, ils ne touchent pas le profil org sauf « mettre à jour mon profil ».
    profile_overrides = Column(JSON, nullable=True)
    is_reference_template = Column(Boolean, default=False)
    docx_export_url = Column(String(500), nullable=True)

    # Relationships
    project = relationship("Project", back_populates="memoires")
