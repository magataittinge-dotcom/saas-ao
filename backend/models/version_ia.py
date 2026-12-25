from datetime import datetime

from sqlalchemy import JSON, Column, DateTime, String, Text

from database import Base

ADOPTEE, ECARTEE = "adoptee", "ecartee"


class VersionIA(Base):
    """Ce que la veille (ou l'exploitant) a décidé d'une version de modèle d'IA : une ligne par version (migration 0050).

    « adoptee » : elle sert les étapes de sa famille dès qu'elle en est la plus récente. « ecartee » : elle ne sert plus, ou
    n'a jamais servi ; une version du fichier `config/modeles_ia.py` peut l'être aussi, sans fiche (retour arrière). Lue par
    `services/ai/modeles.py`, écrite par `services/ai/adoption.py`. Commune à toute l'installation : aucune organisation.
    """

    __tablename__ = "versions_ia"

    id = Column(String, primary_key=True)                        # l'identifiant du modèle chez le fournisseur
    famille = Column(String, nullable=False)
    etat = Column(String, nullable=False)                        # ADOPTEE ou ECARTEE
    fiche = Column(JSON(none_as_null=True), nullable=True)       # tarifs et réglages : schemas/version_ia.py (FicheModele)
    examen = Column(JSON(none_as_null=True), nullable=True)      # ce que l'examen a mesuré, pour elle et pour celle qui servait
    motif = Column(Text, nullable=False)                         # la décision en clair, telle que l'e-mail l'a dite
    decide_le = Column(DateTime, default=datetime.utcnow, nullable=False)
