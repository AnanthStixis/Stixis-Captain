"""A company's own policy settings and documents (ADR-017).

Revision ID: 0018
Revises: 0017
"""

from alembic import op

from captain.db.schema import policy_documents, policy_settings

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    policy_settings.create(op.get_bind(), checkfirst=True)
    policy_documents.create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    policy_documents.drop(op.get_bind(), checkfirst=True)
    policy_settings.drop(op.get_bind(), checkfirst=True)
