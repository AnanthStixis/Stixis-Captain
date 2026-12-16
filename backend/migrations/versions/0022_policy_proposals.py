"""Drafted policy changes that a second person approves (ADR-017, lifecycle).

Revision ID: 0022
Revises: 0021

DOWNGRADE REMOVES the list of drafted, approved and rejected changes. The policy settings
themselves (table policy_settings) are not touched, so what is in force stays in force.
"""

from alembic import op

from captain.db.schema import policy_proposals

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    policy_proposals.create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    policy_proposals.drop(op.get_bind(), checkfirst=True)
