"""Trois types de pièces : l'avis de publicité, la déclaration de sous-traitance, les documents pour information.

Revision ID: 0053
Revises: 0052

`project_documents.type` accepte « avis », « dc4_template » et « information » : restés « Autre », ces fichiers étaient à classer par le
client, qui n'avait pas de type à leur donner. Les pièces déjà déposées gardent leur type. Dans la liste des pièces à remettre, la
ligne de la déclaration de sous-traitance prend le type de son formulaire, comme les autres formulaires.

Idempotent. SQLite (tests) et PostgreSQL.
Downgrade : elles redeviennent « Autre pièce », et la ligne reprend son ancien type.
"""
import sqlalchemy as sa
from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None

TABLE, CONTRAINTE = "project_documents", "project_documents_type_check"
AVANT = ("rc", "cctp", "ccap", "plan", "ccp", "pieces_reunies", "diagnostic", "notice", "dt", "pgc_sps", "planning", "additif", "autre",
         "dc1_template", "dc2_template", "acte_engagement_template", "dpgf_template", "bpu_template", "dqe_template", "cadre_reponse",
         "attestation_visite_template")
NOUVEAUX = ("avis", "information", "dc4_template")
LIGNES = sa.text("UPDATE checklist_items SET document_type_required = :apres WHERE document_type_required = :avant")


def _accepter(types: tuple) -> None:
    presentes = {c["name"]: c["sqltext"] for c in sa.inspect(op.get_bind()).get_check_constraints(TABLE)}
    if CONTRAINTE in presentes and ("'dc4_template'" in presentes[CONTRAINTE]) == ("dc4_template" in types):
        return
    with op.batch_alter_table(TABLE) as lot:       # SQLite recopie la table ; PostgreSQL remplace la contrainte
        if CONTRAINTE in presentes:
            lot.drop_constraint(CONTRAINTE, type_="check")
        lot.create_check_constraint(CONTRAINTE, "type IN ('" + "', '".join(types) + "')")


def upgrade() -> None:
    _accepter((*AVANT, *NOUVEAUX))
    op.get_bind().execute(LIGNES, {"avant": "dc4", "apres": "dc4_template"})


def downgrade() -> None:
    op.get_bind().execute(LIGNES, {"avant": "dc4_template", "apres": "dc4"})
    op.execute(sa.text("UPDATE project_documents SET type = 'autre' WHERE type IN ('avis', 'information', 'dc4_template')"))
    _accepter(AVANT)
