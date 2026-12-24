"""Un type pour les additifs et les réponses de l'acheteur.

Revision ID: 0048
Revises: 0047

`project_documents.type` accepte « additif » : ce que l'acheteur publie pendant la consultation (services/additifs.py). Les pièces déjà
déposées gardent leur type ; le client choisit « Additif » à l'écran Dépôt pour celles qui en sont.

Idempotent. SQLite (tests) et PostgreSQL.
Downgrade : les additifs redeviennent « Autre pièce », que l'analyse ne lit pas.
"""
import sqlalchemy as sa
from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None

TABLE, CONTRAINTE = "project_documents", "project_documents_type_check"
AVANT = ("rc", "cctp", "ccap", "plan", "diagnostic", "notice", "dt", "pgc_sps", "planning", "autre", "dc1_template", "dc2_template",
         "acte_engagement_template", "dpgf_template", "bpu_template", "dqe_template", "cadre_reponse", "attestation_visite_template")


def _accepter(types: tuple) -> None:
    presentes = {c["name"]: c["sqltext"] for c in sa.inspect(op.get_bind()).get_check_constraints(TABLE)}
    if CONTRAINTE in presentes and ("'additif'" in presentes[CONTRAINTE]) == ("additif" in types):
        return
    with op.batch_alter_table(TABLE) as lot:       # SQLite recopie la table ; PostgreSQL remplace la contrainte
        if CONTRAINTE in presentes:
            lot.drop_constraint(CONTRAINTE, type_="check")
        lot.create_check_constraint(CONTRAINTE, "type IN ('" + "', '".join(types) + "')")


def upgrade() -> None:
    _accepter((*AVANT, "additif"))


def downgrade() -> None:
    op.execute(sa.text("UPDATE project_documents SET type = 'autre' WHERE type = 'additif'"))
    _accepter(AVANT)
