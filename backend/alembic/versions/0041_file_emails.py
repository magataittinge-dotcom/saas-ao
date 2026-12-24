"""Alertes de remise qui ne se perdent ni ne se répètent (audit de décembre, point 17).

Revision ID: 0041
Revises: 0040

Deux colonnes sur `notifications` :
- project_id : l'AO dont parle la notification. La cloche et l'e-mail y mènent, et elle s'efface avec lui ; les
  notifications déjà là n'en ont pas ;
- email_apres : l'e-mail reste à envoyer, pas avant cette heure (UTC) ; NULL = rien à envoyer. Index partiel : la file
  est relue toutes les deux minutes (services/file_emails.py).

Additive seulement. Idempotent. SQLite (tests) et PostgreSQL.
Downgrade : colonnes, clé et index retirés ; les e-mails encore en file ne partent pas.
"""
import sqlalchemy as sa
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None

TABLE = "notifications"
CLE = "fk_notifications_project_id"
INDEX_PROJET = "ix_notifications_project_id"
INDEX_EMAIL = "ix_notifications_email_apres"


def _colonnes() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}


def _index() -> set[str]:
    return {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(TABLE)}


def upgrade() -> None:
    presentes = _colonnes()
    with op.batch_alter_table(TABLE) as batch:
        if "project_id" not in presentes:
            batch.add_column(sa.Column("project_id", sa.String(), nullable=True))
            batch.create_foreign_key(CLE, "projects", ["project_id"], ["id"])
        if "email_apres" not in presentes:
            batch.add_column(sa.Column("email_apres", sa.DateTime(), nullable=True))
    if INDEX_PROJET not in _index():
        op.create_index(INDEX_PROJET, TABLE, ["project_id"])
    if INDEX_EMAIL not in _index():
        en_file = sa.text("email_apres IS NOT NULL")
        op.create_index(INDEX_EMAIL, TABLE, ["email_apres"], postgresql_where=en_file, sqlite_where=en_file)


def downgrade() -> None:
    for nom in (INDEX_EMAIL, INDEX_PROJET):
        if nom in _index():
            op.drop_index(nom, table_name=TABLE)
    presentes = _colonnes()
    with op.batch_alter_table(TABLE) as batch:
        if "email_apres" in presentes:
            batch.drop_column("email_apres")
        if "project_id" in presentes:
            batch.drop_column("project_id")                      # la clé part avec sa colonne
