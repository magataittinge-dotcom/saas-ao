import uuid
from datetime import datetime
from sqlalchemy import Column, String, Text, Integer, Float, Boolean, DateTime, ForeignKey, Enum as SAEnum
from sqlalchemy.orm import relationship
from database import Base


class Reference(Base):
    __tablename__ = "references"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    organization_id = Column(String, ForeignKey("organizations.id"), nullable=False, index=True)
    intitule = Column(String(500), nullable=False)
    adresse = Column(String(500), nullable=True)
    maitre_ouvrage = Column(String(255), nullable=True)
    maitre_oeuvre = Column(String(255), nullable=True)
    lot = Column(String(255), nullable=True)
    montant_ht = Column(Float, nullable=True)
    annee = Column(Integer, nullable=True)
    statut = Column(
        SAEnum("gagné", "perdu", "en_cours", name="reference_status"),
        nullable=False,
        default="en_cours",
    )
    is_reference = Column(Boolean, default=True)
    # Migration 0029 : `description` est déjà lue par memoire_generator (getattr) — vide, elle reste None.
    description = Column(Text, nullable=True)
    client_type = Column(String(16), nullable=True)          # public | prive_pro | particulier
    client_adresse = Column(String(500), nullable=True)
    mode_intervention = Column(String(16), nullable=True)    # direct | sous_traitance | cotraitance
    # Migration 0031 : un client particulier n'apparaît que par ses initiales, sauf si l'entreprise coche le nom complet.
    client_nom_complet = Column(Boolean, nullable=False, default=False, server_default="false")
    attestation_document_id = Column(String, ForeignKey("documents.id"), nullable=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    deleted_at = Column(DateTime, nullable=True, index=True)  # soft-delete

    # Relationships
    organization = relationship("Organization", back_populates="references")
    attestation_document = relationship("Document", foreign_keys=[attestation_document_id])
