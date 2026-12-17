"""Users: first name, last name, mobile and a password hash (Stixis staff sign-in).

Revision ID: 0021
Revises: 0020

All four are empty for every existing user, who keeps signing in as before.

DOWNGRADE PERMANENTLY REMOVES the staff names, mobile numbers and password hashes. People
who signed in with a password would have to be given a new one after an upgrade.
"""

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

_COLUMNS = (
    ("first_name", sa.String(128)),
    ("last_name", sa.String(128)),
    ("mobile", sa.String(32)),
    ("password_hash", sa.String(256)),
)


def upgrade() -> None:
    # A fresh database already has them (the first migration creates the current tables).
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("principals")}
    for name, kind in _COLUMNS:
        if name not in cols:
            op.add_column("principals", sa.Column(name, kind))


def downgrade() -> None:
    for name, _ in reversed(_COLUMNS):
        op.drop_column("principals", name)
