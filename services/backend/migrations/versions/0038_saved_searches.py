"""Saved searches with a schedule (WP-3.2, NR-F11)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0038_saved_searches"
down_revision = "0037_new_contacts_only"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Saved searches require forward repair")
