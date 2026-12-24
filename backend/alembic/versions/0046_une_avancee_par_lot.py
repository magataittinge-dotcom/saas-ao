"""Une avancée par lot.

Revision ID: 0046
Revises: 0045

`projects.current_step` et `completed_steps` disent l'avancée du lot ouvert ; la nouvelle colonne `lots_suivis` garde celle des
autres lots, et `activite_lots` dit de quels lots parle `processing_status` (services/lots_suivis.py). Un appel d'offres dont le
mémoire est celui d'un autre lot que le lot ouvert : l'avancée revient au lot du mémoire, le lot ouvert reprend à « Décider » s'il
est analysé, sinon au choix des lots.

Idempotent. SQLite (tests) et PostgreSQL.
Downgrade : l'avancée des lots qui ne sont pas ouverts disparaît ; leurs mémoires restent.
"""
import sqlalchemy as sa
from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None

AOS = sa.table("projects", *(sa.column(n, sa.String) for n in ("id", "status", "selected_lot")), sa.column("current_step", sa.Integer),
               *(sa.column(n, sa.JSON) for n in ("completed_steps", "critical_fields", "lots_detectes", "lots_suivis")))
MEMOIRES = sa.table("memoires_techniques", sa.column("project_id", sa.String), sa.column("lot", sa.String))


def _colonnes() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns("projects")}


def upgrade() -> None:
    presentes = _colonnes()
    if "activite_lots" not in presentes:
        op.add_column("projects", sa.Column("activite_lots", sa.JSON(), nullable=True))
    if "lots_suivis" in presentes:
        return
    op.add_column("projects", sa.Column("lots_suivis", sa.JSON(), nullable=True))
    db = op.get_bind()
    lignes = sa.select(AOS, MEMOIRES.c.lot).join(MEMOIRES, MEMOIRES.c.project_id == AOS.c.id).where(AOS.c.current_step >= 3)
    for ao in db.execute(lignes).all():
        ouvert = "" if ao.selected_lot in (None, "", "all") else ao.selected_lot
        if ao.lot == ouvert:
            continue
        noms = {l["id"]: l.get("user_label") or l.get("nom") for l in ao.lots_detectes or [] if isinstance(l, dict) and l.get("id")}
        faites = sorted(e for e, faite in (ao.completed_steps or {}).items() if faite and e not in ("1", "2"))
        analyses = ao.critical_fields or {}
        analyse = ouvert in analyses if ouvert else "_all" in analyses or "all" in analyses
        valeurs = {"lots_suivis": {ao.lot: {"nom": noms.get(ao.lot), "etape": ao.current_step, "faites": faites}},
                   "current_step": 3 if analyse else 2, "completed_steps": {"1": True, "2": True} if analyse else {"1": True}}
        if ao.status in ("brouillon", "en_cours", "analyzed"):
            valeurs["status"] = "analyzed" if analyse else "en_cours"
        db.execute(AOS.update().where(AOS.c.id == ao.id).values(**valeurs))


def downgrade() -> None:
    for colonne in _colonnes() & {"lots_suivis", "activite_lots"}:
        op.drop_column("projects", colonne)
