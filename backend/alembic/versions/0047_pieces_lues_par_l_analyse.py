"""Les pièces que l'analyse a lues.

Revision ID: 0047
Revises: 0046

`project_documents.empreinte_texte` est l'empreinte du texte d'une pièce ; `projects.lectures` garde celles que l'analyse a lues, lot par
lot (services/pieces_lues.py). Une pièce remplacée par l'acheteur se voit alors, et la partie commune du dossier est relue. Les pièces
déjà lues reçoivent leur empreinte. Une analyse d'avant n'a pas laissé de trace : la suivante relit tout.

Idempotent. SQLite (tests) et PostgreSQL.
Downgrade : les deux colonnes disparaissent ; une pièce remplacée ne se voit plus.
"""
import hashlib

import sqlalchemy as sa
from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None

PIECES = sa.table("project_documents", sa.column("id", sa.String), sa.column("extracted_text", sa.Text),
                  sa.column("empreinte_texte", sa.String))


def _colonnes(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "lectures" not in _colonnes("projects"):
        op.add_column("projects", sa.Column("lectures", sa.JSON(), nullable=True))
    if "empreinte_texte" in _colonnes("project_documents"):
        return
    op.add_column("project_documents", sa.Column("empreinte_texte", sa.String(32), nullable=True))
    db = op.get_bind()
    lisibles = sa.select(PIECES.c.id).where(PIECES.c.extracted_text != "",
                                            PIECES.c.extracted_text.not_like("[document volumineux%"))
    for id_ in db.scalars(lisibles).all():          # un texte à la fois : un dossier en compte des millions de caractères
        texte = db.scalar(sa.select(PIECES.c.extracted_text).where(PIECES.c.id == id_))
        empreinte = hashlib.md5(texte.encode(), usedforsecurity=False).hexdigest()
        db.execute(PIECES.update().where(PIECES.c.id == id_).values(empreinte_texte=empreinte))


def downgrade() -> None:
    if "empreinte_texte" in _colonnes("project_documents"):
        op.drop_column("project_documents", "empreinte_texte")
    if "lectures" in _colonnes("projects"):
        op.drop_column("projects", "lectures")
