"""Campaigns, seed allowlist, suppression and send log (WP-4.3, NR-R06-R10)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0042_campaigns"
down_revision = "0041_mailboxes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Campaigns require forward repair")
