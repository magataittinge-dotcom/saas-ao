"""Les versions de modèles d'IA adoptées ou écartées en service.

Revision ID: 0050
Revises: 0049

Table `versions_ia` : une ligne par version que la veille du lundi (ou l'exploitant) a examinée, avec sa fiche (tarifs,
réglages) et la raison de la décision. Volontairement SANS `organization_id` : elle vaut pour toute l'installation.

Additive seulement, table vide à la création : les versions de `config/modeles_ia.py` servent, comme avant.
Downgrade : la table est retirée, les mêmes versions reprennent.
"""
import sqlalchemy as sa
from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None

TABLE = "versions_ia"


def upgrade() -> None:
    if TABLE in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
            "versions_ia",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("famille", sa.String(), nullable=False),
            sa.Column("etat", sa.String(), nullable=False),
            sa.Column("fiche", sa.JSON(), nullable=True),
            sa.Column("examen", sa.JSON(), nullable=True),
            sa.Column("motif", sa.Text(), nullable=False),
            sa.Column("decide_le", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    if TABLE in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table(TABLE)
