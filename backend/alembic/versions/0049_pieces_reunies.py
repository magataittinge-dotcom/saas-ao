"""Deux types pour les fichiers qui réunissent plusieurs pièces.

Revision ID: 0049
Revises: 0048

`project_documents.type` accepte « ccp » (clauses administratives et techniques en un seul cahier) et « pieces_reunies » (le règlement et
d'autres pièces en un seul fichier) : voir PIECES_REUNIES, models/project.py. Les pièces déjà déposées gardent leur type ; le client le
change à l'écran Dépôt.

Idempotent. SQLite (tests) et PostgreSQL.
Downgrade : elles redeviennent « Autre pièce », que l'analyse ne lit pas.
"""
import sqlalchemy as sa
from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None

TABLE, CONTRAINTE = "project_documents", "project_documents_type_check"
AVANT = ("rc", "cctp", "ccap", "plan", "diagnostic", "notice", "dt", "pgc_sps", "planning", "additif", "autre", "dc1_template",
         "dc2_template", "acte_engagement_template", "dpgf_template", "bpu_template", "dqe_template", "cadre_reponse",
         "attestation_visite_template")


def _accepter(types: tuple) -> None:
    presentes = {c["name"]: c["sqltext"] for c in sa.inspect(op.get_bind()).get_check_constraints(TABLE)}
    if CONTRAINTE in presentes and ("'pieces_reunies'" in presentes[CONTRAINTE]) == ("pieces_reunies" in types):
        return
    with op.batch_alter_table(TABLE) as lot:       # SQLite recopie la table ; PostgreSQL remplace la contrainte
        if CONTRAINTE in presentes:
            lot.drop_constraint(CONTRAINTE, type_="check")
        lot.create_check_constraint(CONTRAINTE, "type IN ('" + "', '".join(types) + "')")


def upgrade() -> None:
    _accepter((*AVANT, "ccp", "pieces_reunies"))


def downgrade() -> None:
    op.execute(sa.text("UPDATE project_documents SET type = 'autre' WHERE type IN ('ccp', 'pieces_reunies')"))
    _accepter(AVANT)
