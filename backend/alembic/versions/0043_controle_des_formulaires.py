"""Ce que le contrôle d'un formulaire rempli relève suit le fichier, plus le nom de la pièce.

Revision ID: 0043
Revises: 0042

Une colonne sur `project_documents` : controle (JSON, services/formulaires_remplis.py). Le motif « À relire » s'écrivait à la
place du nom de la pièce (`checklist_items.details`) : il y est déplacé. Le nom revient à la prochaine liste refaite
(« Actualiser », nouvelle analyse) ; d'ici là, l'écran dit celui du type de la pièce.

Idempotent. SQLite (tests) et PostgreSQL.
Downgrade : le motif revient sur la ligne, la colonne est retirée (avec le rapport des tableaux de prix).
"""
import sqlalchemy as sa
from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None

PIECES = sa.table("project_documents", sa.column("id", sa.String), sa.column("controle", sa.JSON(none_as_null=True)))
LIGNES = sa.table("checklist_items", sa.column("id", sa.String), sa.column("completed_project_doc_id", sa.String),
                  sa.column("status", sa.String), sa.column("details", sa.Text))
A_RELIRE = sa.and_(LIGNES.c.completed_project_doc_id.isnot(None), sa.cast(LIGNES.c.status, sa.String) == "warning")
# écrits par le dépôt à la place du nom de la pièce
ECRITS_PAR_LE_DEPOT = sa.or_(LIGNES.c.details.like("Template complété : %"), LIGNES.c.details.like("DPGF vérifiée : %"))


def _presente() -> bool:
    return "controle" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("project_documents")}


def upgrade() -> None:
    if _presente():
        return
    op.add_column("project_documents", sa.Column("controle", sa.JSON(none_as_null=True), nullable=True))
    db = op.get_bind()
    for piece, motif in db.execute(sa.select(LIGNES.c.completed_project_doc_id, LIGNES.c.details).where(A_RELIRE)).all():
        if motif:
            db.execute(PIECES.update().where(PIECES.c.id == piece).values(controle={"motif": motif}))
    db.execute(LIGNES.update().where(LIGNES.c.completed_project_doc_id.isnot(None), sa.or_(A_RELIRE, ECRITS_PAR_LE_DEPOT))
               .values(details=None))


def downgrade() -> None:
    if not _presente():
        return
    db = op.get_bind()
    for piece, controle in db.execute(sa.select(PIECES.c.id, PIECES.c.controle).where(PIECES.c.controle.isnot(None))).all():
        if (controle or {}).get("motif"):
            db.execute(LIGNES.update().where(LIGNES.c.completed_project_doc_id == piece).values(details=controle["motif"]))
    op.drop_column("project_documents", "controle")
