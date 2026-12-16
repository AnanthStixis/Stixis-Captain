"""Networks each Captain key has been used from (hashed), for the new-address alert.

Revision ID: 0019
Revises: 0018
"""

from alembic import op

from captain.db.schema import key_addresses

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A database upgraded under the earlier numbering of this change already has the table.
    key_addresses.create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    key_addresses.drop(op.get_bind(), checkfirst=True)
