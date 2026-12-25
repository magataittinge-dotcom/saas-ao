"""La pièce que demande chaque exigence, lue par l'analyse.

Revision ID: 0052
Revises: 0051

`compliance_items.piece` : quelle pièce, à quel moment, à quelle condition (services/pieces_demandees.py). `checklist_items.quand` et
`checklist_items.condition` : les mêmes, sur la ligne de la liste. Vides pour une analyse d'avant : les mots-clés et l'extrait du
règlement en décident, comme avant.

Idempotent. SQLite (tests) et PostgreSQL.
Downgrade : les colonnes disparaissent ; les listes suivantes se font aux mots-clés.
"""
import sqlalchemy as sa
from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None

_COLONNES = (("compliance_items", "piece", sa.JSON()), ("checklist_items", "quand", sa.String(12)), ("checklist_items", "condition", sa.String(20)))


def _presente(table: str, colonne: str) -> bool:
    return colonne in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    for table, colonne, genre in _COLONNES:
        if not _presente(table, colonne):
            op.add_column(table, sa.Column(colonne, genre, nullable=True))


def downgrade() -> None:
    for table, colonne, _genre in reversed(_COLONNES):
        if _presente(table, colonne):
            op.drop_column(table, colonne)
