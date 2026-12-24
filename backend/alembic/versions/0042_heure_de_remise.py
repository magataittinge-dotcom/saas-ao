"""La date de remise se corrige : l'heure saisie avec elle (audit de décembre, point 17).

Revision ID: 0042
Revises: 0041

Une colonne sur `projects` : deadline_heure, « 14h00 », écrite comme l'heure lue dans le règlement. Vide, l'heure du
règlement vaut quand il donne le même jour, sinon la fin du jour (services/echeance.py).

Additive seulement. Idempotent. SQLite (tests) et PostgreSQL.
Downgrade : colonne retirée ; les dates saisies restent, sans leur heure.
"""
import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None

TABLE = "projects"
COLONNE = "deadline_heure"


def _presente() -> bool:
    return COLONNE in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}


def upgrade() -> None:
    if not _presente():
        op.add_column(TABLE, sa.Column(COLONNE, sa.String(length=5), nullable=True))


def downgrade() -> None:
    if _presente():
        with op.batch_alter_table(TABLE) as batch:
            batch.drop_column(COLONNE)
