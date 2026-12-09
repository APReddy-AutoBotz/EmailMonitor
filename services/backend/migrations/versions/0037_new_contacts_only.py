"""Exports of new contacts only (WP-3.2, NR-F10)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0037_new_contacts_only"
down_revision = "0036_goal_stops"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("New-contacts-only exports require forward repair")
