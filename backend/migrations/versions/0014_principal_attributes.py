"""Users: attributes (department, location...) for attribute rules (ADR-011).

Revision ID: 0014
Revises: 0013
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A fresh database already has it (the first migration creates the current tables).
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("principals")}
    if "attributes" not in cols:
        op.add_column(
            "principals",
            sa.Column("attributes", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        )


def downgrade() -> None:
    op.drop_column("principals", "attributes")
