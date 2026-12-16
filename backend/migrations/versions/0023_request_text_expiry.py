"""Request text: each row has its own expiry, set by the AI use's risk level (ADR-016).

Revision ID: 0023
Revises: 0022

Rows from before this migration have no expiry and keep following the single default
(CAPTAIN_REJECTED_INPUT_DAYS). DOWNGRADE drops the column: afterwards every row follows the
default again, so text kept shorter for a low risk level would be kept for the default time.
"""

import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A fresh database already has it (the first migration creates the current tables).
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("rejected_requests")}
    if "expires_at" not in cols:
        op.add_column("rejected_requests", sa.Column("expires_at", sa.DateTime(timezone=True)))
        op.create_index("ix_rejected_requests_expires_at", "rejected_requests", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_rejected_requests_expires_at", "rejected_requests", if_exists=True)
    op.drop_column("rejected_requests", "expires_at")
