import uuid
from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, Float, String

from database import Base


class DepenseIAAnonyme(Base):
    """Dépense d'IA des dernières 24 h d'un compte supprimé (suite des tranches 1d et 2d de l'audit).

    La suppression d'un compte efface ses lignes `couts_ia` : sans cette table, sa dépense sortait des plafonds
    communs du jour (plateforme, essais gratuits), et « utiliser son AO offert puis supprimer son compte » les
    remettait à zéro. Une ligne = un montant, « offre gratuite ou non », une date. Aucun identifiant, aucune clé
    étrangère, ni usage ni modèle : rien ne la relie au compte disparu. Elle compte 24 h, puis est effacée
    (`services/budget_ia.py` : à la suppression suivante ou au passage quotidien, 48 h au plus).
    """

    __tablename__ = "depenses_ia_anonymes"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    cout_eur = Column(Float, nullable=False)
    gratuite = Column(Boolean, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
