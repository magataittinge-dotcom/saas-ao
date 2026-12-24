"""Le tableau de prix n'a plus qu'un emplacement : sa ligne dans la liste des pièces.

Revision ID: 0044
Revises: 0043

L'étape Déposer rangeait la DPGF remplie à part (`projects.dpgf_remplie_url`, `_name`, `_check`), l'étape Pièces sur sa ligne :
déposée aux deux, elle partait deux fois. Celle de l'étape Déposer devient un formulaire rempli (`project_documents`) posé sur la
ligne DPGF du lot ouvert, à défaut la ligne commune, créée si la liste n'en a pas ; les trois colonnes disparaissent.
Déposée aux deux étapes, celle de l'étape Déposer garde la ligne ; l'autre reste en base et sur le disque, hors du dossier envoyé.
Sa taille n'est pas relue : elle compte pour zéro dans l'espace occupé.

Idempotent. SQLite (tests) et PostgreSQL.
Downgrade : les trois colonnes reviennent, vides ; les tableaux restent sur leur ligne de la liste.
"""
import uuid

import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None

AOS = sa.table("projects", sa.column("id", sa.String), sa.column("selected_lot", sa.String), sa.column("updated_at", sa.DateTime),
               sa.column("dpgf_remplie_url", sa.String), sa.column("dpgf_remplie_name", sa.String),
               sa.column("dpgf_remplie_check", sa.JSON))
PIECES = sa.table("project_documents", sa.column("id", sa.String), sa.column("project_id", sa.String), sa.column("type", sa.String),
                  sa.column("file_url", sa.String), sa.column("file_name", sa.String), sa.column("is_user_completed", sa.Boolean),
                  sa.column("controle", sa.JSON(none_as_null=True)), sa.column("uploaded_at", sa.DateTime))
LIGNES = sa.table("checklist_items", sa.column("id", sa.String), sa.column("project_id", sa.String),
                  sa.column("document_type_required", sa.String), sa.column("source_kind", sa.String),
                  sa.column("document_group", sa.String), sa.column("status", sa.String), sa.column("lot", sa.Text),
                  sa.column("completed_project_doc_id", sa.String))
DPGF = "dpgf_template"


def _presentes() -> bool:
    return "dpgf_remplie_url" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("projects")}


def upgrade() -> None:
    if not _presentes():
        return
    db = op.get_bind()
    for ao in db.execute(sa.select(AOS).where(AOS.c.dpgf_remplie_url.isnot(None))).all():
        tableau = ao.dpgf_remplie_check or None
        motif = " · ".join((tableau.get("warnings") or [])[:3]) if tableau and not tableau.get("valid") else None
        piece = str(uuid.uuid4())
        db.execute(PIECES.insert().values(
            id=piece, project_id=ao.id, type=DPGF, file_url=ao.dpgf_remplie_url, file_name=ao.dpgf_remplie_name or "DPGF",
            uploaded_at=ao.updated_at, is_user_completed=True,
            controle={c: v for c, v in (("tableau", tableau), ("motif", motif)) if v} or None))
        lot = None if ao.selected_lot in (None, "", "all") else ao.selected_lot
        depot = {"completed_project_doc_id": piece, "status": "warning" if motif else "present"}
        lignes = db.execute(sa.select(LIGNES.c.id, LIGNES.c.lot).where(
            LIGNES.c.project_id == ao.id, LIGNES.c.document_type_required == DPGF,
            sa.or_(LIGNES.c.lot.is_(None), LIGNES.c.lot == lot)).order_by(LIGNES.c.id)).all()
        if lignes:
            db.execute(LIGNES.update().where(LIGNES.c.id == min(lignes, key=lambda l: l.lot != lot).id).values(**depot))
        else:
            db.execute(LIGNES.insert().values(id=str(uuid.uuid4()), project_id=ao.id, document_type_required=DPGF,
                                              source_kind="dce_template", document_group="workflow", lot=lot, **depot))
    for colonne in ("dpgf_remplie_url", "dpgf_remplie_name", "dpgf_remplie_check"):
        op.drop_column("projects", colonne)


def downgrade() -> None:
    if _presentes():
        return
    op.add_column("projects", sa.Column("dpgf_remplie_url", sa.String(500), nullable=True))
    op.add_column("projects", sa.Column("dpgf_remplie_name", sa.String(255), nullable=True))
    op.add_column("projects", sa.Column("dpgf_remplie_check", sa.JSON(), nullable=True))
