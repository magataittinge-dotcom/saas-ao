"""Un mémoire par lot.

Revision ID: 0045
Revises: 0044

`memoires_techniques` gardait un mémoire par appel d'offres : rédiger le lot 2 effaçait celui du lot 1. Colonne `lot` (« lot1 »,
vide pour le dossier entier) ; l'unicité par appel d'offres devient une unicité par appel d'offres et par lot. Un mémoire déjà
là prend le lot de la dernière unité « mémoire » décomptée pour cet appel d'offres, à défaut le lot ouvert.

Idempotent. SQLite (tests) et PostgreSQL.
Downgrade : la colonne disparaît ; refusé tant qu'un appel d'offres a deux mémoires, il faudrait en effacer un.
"""
import sqlalchemy as sa
from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None

TABLE = "memoires_techniques"
MEMOIRES = sa.table(TABLE, sa.column("id", sa.String), sa.column("project_id", sa.String), sa.column("lot", sa.String))
AOS = sa.table("projects", sa.column("id", sa.String), sa.column("selected_lot", sa.String))
UNITES = sa.table("quota_consumptions", sa.column("project_id", sa.String), sa.column("kind", sa.String),
                  sa.column("lot", sa.String), sa.column("created_at", sa.DateTime))
PAR_LOT, PAR_AO = "uq_memoires_techniques_projet_lot", "memoires_techniques_project_id_key"      # le second : nom donné par PostgreSQL
NOMS = {"uq": "%(table_name)s_%(column_0_name)s_key"}                                             # SQLite n'en donne pas


def _colonnes() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(TABLE)}


def upgrade() -> None:
    if "lot" in _colonnes():
        return
    db = op.get_bind()
    op.add_column(TABLE, sa.Column("lot", sa.String(64), nullable=False, server_default=""))
    memoires = sa.select(MEMOIRES.c.id, MEMOIRES.c.project_id, AOS.c.selected_lot).join(AOS, AOS.c.id == MEMOIRES.c.project_id)
    for memoire in db.execute(memoires).all():
        unite = db.execute(sa.select(UNITES.c.lot).where(UNITES.c.project_id == memoire.project_id, UNITES.c.kind == "memoire")
                           .order_by(UNITES.c.created_at.desc()).limit(1)).first()
        lot = unite.lot if unite else memoire.selected_lot
        if lot and lot != "all":
            db.execute(MEMOIRES.update().where(MEMOIRES.c.id == memoire.id).values(lot=lot))
    with op.batch_alter_table(TABLE, naming_convention=NOMS) as table:
        table.drop_constraint(PAR_AO, type_="unique")
        table.create_unique_constraint(PAR_LOT, ["project_id", "lot"])


def downgrade() -> None:
    if "lot" not in _colonnes():
        return
    if op.get_bind().execute(sa.select(MEMOIRES.c.project_id).group_by(MEMOIRES.c.project_id).having(sa.func.count() > 1)).first():
        raise RuntimeError("Un appel d'offres a plusieurs mémoires, un par lot : revenir en arrière en effacerait.")
    with op.batch_alter_table(TABLE, naming_convention=NOMS) as table:
        table.drop_constraint(PAR_LOT, type_="unique")
        table.create_unique_constraint(PAR_AO, ["project_id"])
        table.drop_column("lot")
