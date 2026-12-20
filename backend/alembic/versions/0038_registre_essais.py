"""Registre des AO offerts déjà utilisés (audit de décembre, tranche 2c, point 13 critique).

Revision ID: 0038
Revises: 0037

Table `essais_consommes` : une ligne par entreprise qui a utilisé son AO offert. Clé = empreinte HMAC-SHA256 du
SIREN (64 caractères hexadécimaux, clé ESSAI_REGISTRE_CLE), jamais le SIREN en clair ; date de consommation indexée
pour l'oubli à 3 ans. Volontairement SANS `organization_id` : la suppression d'un compte efface toute table qui en
porte une, et ce registre doit lui survivre.

Additive seulement, table vide à la création : aucun essai passé n'est rétro-inscrit (les comptes existants gardent
leur état). Downgrade : la table est retirée (le registre est perdu).
"""
import sqlalchemy as sa
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None

TABLE = "essais_consommes"
INDEX = "ix_essais_consommes_consomme_le"


def upgrade() -> None:
    if TABLE in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
            "essais_consommes",
            sa.Column("empreinte", sa.String(length=64), primary_key=True),
            sa.Column("consomme_le", sa.DateTime(), nullable=False),
    )
    op.create_index(INDEX, TABLE, ["consomme_le"])


def downgrade() -> None:
    if TABLE not in sa.inspect(op.get_bind()).get_table_names():
        return
    op.drop_index(INDEX, table_name=TABLE)
    op.drop_table(TABLE)
