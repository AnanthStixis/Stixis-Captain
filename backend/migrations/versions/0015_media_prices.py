"""Model prices for media: per image and per 1M characters (ADR-012).

Revision ID: 0015
Revises: 0014
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A fresh database already has them (the first migration creates the current tables).
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("model_prices")}
    for name in ("per_image", "per_m_chars"):
        if name not in cols:
            op.add_column("model_prices", sa.Column(name, sa.BigInteger))


def downgrade() -> None:
    op.drop_column("model_prices", "per_m_chars")
    op.drop_column("model_prices", "per_image")
