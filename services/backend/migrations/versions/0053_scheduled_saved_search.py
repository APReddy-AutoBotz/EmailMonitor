"""Scheduled saved searches (document 107, WP-3.2)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0053_scheduled_saved_search"
down_revision = "0052_scheduled_digest"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Scheduled saved searches require forward repair")
