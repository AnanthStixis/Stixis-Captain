"""Virtual keys: the integration channel a key was registered for (API or SDK), or none.

Revision ID: 0015
Revises: 0014

A key with channel API or SDK may be exempt from content inspection, only while the
release gate CAPTAIN_ALLOW_INSPECTION_EXEMPT_KEYS=1 is on and the register entry allows it.
NULL (every key issued before this migration) keeps today's behaviour.

DOWNGRADE PERMANENTLY REMOVES every key's channel binding. The keys keep working as normal,
inspected keys; re-registering a key for the API or SDK means issuing a new key.
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A fresh database already has it (the first migration creates the current tables).
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("virtual_keys")}
    if "channel" not in cols:
        op.add_column("virtual_keys", sa.Column("channel", sa.String(16)))


def downgrade() -> None:
    # Keys revert to normal content inspection: the safe direction. The bindings are lost
    # for good; only a database restore brings them back.
    op.drop_column("virtual_keys", "channel")
