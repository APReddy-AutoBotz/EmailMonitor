"""Inbound message store with thread matching and rule checks (WP-5.1, NR-M01-M03)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0043_inbound_messages"
down_revision = "0042_campaigns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Inbound messages require forward repair")
