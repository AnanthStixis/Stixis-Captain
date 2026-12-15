"""Text of refused requests (ADR-016): encrypted, kept a short time.

Revision ID: 0017
Revises: 0016
"""

from alembic import op

from captain.db.schema import rejected_requests

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    rejected_requests.create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    rejected_requests.drop(op.get_bind(), checkfirst=True)
