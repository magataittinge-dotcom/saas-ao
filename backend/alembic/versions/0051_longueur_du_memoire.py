"""La longueur que l'entreprise donne à un mémoire.

Revision ID: 0051
Revises: 0050

`plans_memoire.longueur` : les pages choisies pour le mémoire d'un lot, à la place de la limite lue dans le dossier, et ce que le dossier
disait alors (services/limite_pages.py). Vide : le mémoire suit le dossier, comme avant.

Idempotent. SQLite (tests) et PostgreSQL.
Downgrade : la colonne disparaît ; chaque mémoire suit de nouveau son dossier.
"""
import sqlalchemy as sa
from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None


def _presente() -> bool:
    return "longueur" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("plans_memoire")}


def upgrade() -> None:
    if not _presente():
        op.add_column("plans_memoire", sa.Column("longueur", sa.JSON(), nullable=True))


def downgrade() -> None:
    if _presente():
        op.drop_column("plans_memoire", "longueur")
