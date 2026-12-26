"""Un index sur chaque clé étrangère.

Revision ID: 0054
Revises: 0053

PostgreSQL n'indexe pas une clé étrangère de lui-même : effacer la ligne visée parcourt alors toute la table qui la cite. Chaque
analyse efface les exigences précédentes du dossier, et chacune des 200 parcourait la liste des pièces de TOUS les clients : 4,8 s
mesurées avec 200 000 lignes, 5 ms avec l'index. Les autres colonnes sont celles d'une pièce du coffre-fort ou d'un compte qu'on efface.

Additive seulement. Idempotent. SQLite (tests) et PostgreSQL. Downgrade : les index sont retirés.
"""
import sqlalchemy as sa
from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None

COLONNES = (
    ("checklist_items", "source_exigence_id"), ("checklist_items", "depose_par_id"), ("users", "organization_id"),
    ("memoire_templates", "organization_id"), ("references", "attestation_document_id"), ("qualifications", "document_id"),
    ("propositions_profil", "document_id"),
)


def _poses(table: str) -> set[str]:
    return {index["name"] for index in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade() -> None:
    for table, colonne in COLONNES:
        if f"ix_{table}_{colonne}" not in _poses(table):
            op.create_index(f"ix_{table}_{colonne}", table, [colonne])


def downgrade() -> None:
    for table, colonne in COLONNES:
        if f"ix_{table}_{colonne}" in _poses(table):
            op.drop_index(f"ix_{table}_{colonne}", table_name=table)
