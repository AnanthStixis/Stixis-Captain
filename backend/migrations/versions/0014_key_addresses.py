"""Networks each Captain key has been used from (hashed), for the new-address alert.

Revision ID: 0014
Revises: 0013
"""

from alembic import op

from captain.db.schema import key_addresses

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    key_addresses.create(op.get_bind())


def downgrade() -> None:
    key_addresses.drop(op.get_bind())
