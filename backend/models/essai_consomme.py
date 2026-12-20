from datetime import datetime

from sqlalchemy import Column, DateTime, String

from database import Base


class EssaiConsomme(Base):
    """Registre des AO offerts déjà utilisés (tranche 2c de l'audit, point 13 critique) : 1 ligne = 1 entreprise.

    Clé : empreinte HMAC-SHA256 du SIREN (9 chiffres : l'entreprise, pas l'établissement) avec une clé dédiée
    (ESSAI_REGISTRE_CLE), jamais le SIREN en clair. Aucune colonne `organization_id` : la suppression d'un compte
    (services/suppression_compte.py) efface toute table qui en porte une, et ce registre doit lui survivre, sinon
    supprimer son compte rendrait l'essai. Conservation : 3 ans (services/registre_essais.py), base légale : intérêt
    légitime contre la fraude à l'offre d'essai (politique de confidentialité).
    """

    __tablename__ = "essais_consommes"

    empreinte = Column(String(64), primary_key=True)
    consomme_le = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
