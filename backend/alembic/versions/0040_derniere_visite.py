"""Comptes que personne n'ouvre plus (durées de conservation, ligne 11 du plan de l'audit de décembre).

Revision ID: 0040
Revises: 0039

Trois dates (UTC, naïves) sur `organizations`, lues par services/comptes_inactifs.py :
- derniere_visite_le : dernière ouverture de l'appli par quelqu'un de l'entreprise, à la journée près. Les comptes déjà
  là partent de la date de la migration : aucun n'est supprimé moins de 24 mois après elle ;
- inactivite_prevenue_le, inactivite_rappelee_le : départ des deux messages d'avertissement ; NULL = pas parti.

Additive seulement. Idempotent (colonnes ajoutées seulement si absentes). SQLite (tests) et PostgreSQL.
Downgrade : les trois colonnes sont retirées.
"""
from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None

TABLE = "organizations"
COLONNES = ("derniere_visite_le", "inactivite_prevenue_le", "inactivite_rappelee_le")


def _presentes() -> list[str]:
    en_base = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}
    return [c for c in COLONNES if c in en_base]


def upgrade() -> None:
    absentes = [c for c in COLONNES if c not in _presentes()]
    if absentes:
        with op.batch_alter_table(TABLE) as batch:
            for colonne in absentes:
                batch.add_column(sa.Column(colonne, sa.DateTime(), nullable=True))
    visite = sa.column("derniere_visite_le", sa.DateTime())
    op.execute(sa.table(TABLE, visite).update().where(visite.is_(None)).values(derniere_visite_le=datetime.utcnow()))


def downgrade() -> None:
    presentes = _presentes()
    if presentes:
        with op.batch_alter_table(TABLE) as batch:
            for colonne in presentes:
                batch.drop_column(colonne)
