"""Control plane: release channels (ADR-013; Stixis install only, empty elsewhere).

Revision ID: 0016
Revises: 0015
"""

from alembic import op

from captain.db.schema import cp_release_channels

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    cp_release_channels.create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    cp_release_channels.drop(op.get_bind(), checkfirst=True)
