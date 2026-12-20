"""Dépense d'IA des comptes supprimés, sans identifiant (suite des tranches 1d et 2d de l'audit de décembre).

Revision ID: 0039
Revises: 0038

Table `depenses_ia_anonymes` : à la suppression d'un compte, ses lignes `couts_ia` des dernières 24 h y sont
recopiées sans identifiant (montant en euros, « offre gratuite ou non », date), pour qu'elles continuent de compter
dans les plafonds communs du jour (`BUDGET_IA_PLATEFORME_JOUR_EUR`, `BUDGET_IA_ESSAIS_JOUR_EUR`). Date indexée :
somme des 24 dernières heures et effacement de ce qui ne compte plus. Volontairement SANS `organization_id` ni clé
étrangère.

Additive seulement, table vide à la création. Downgrade : la table est retirée (les dépenses des comptes supprimés
depuis moins de 24 h sortent des plafonds, comme avant).
"""
import sqlalchemy as sa
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None

TABLE = "depenses_ia_anonymes"
INDEX = "ix_depenses_ia_anonymes_created_at"


def upgrade() -> None:
    if TABLE in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
            "depenses_ia_anonymes",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("cout_eur", sa.Float(), nullable=False),
            sa.Column("gratuite", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index(INDEX, TABLE, ["created_at"])


def downgrade() -> None:
    if TABLE not in sa.inspect(op.get_bind()).get_table_names():
        return
    op.drop_index(INDEX, table_name=TABLE)
    op.drop_table(TABLE)
