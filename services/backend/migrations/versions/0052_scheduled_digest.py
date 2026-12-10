"""Scheduled manager digests (document 107, WP-6.2)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0052_scheduled_digest"
down_revision = "0051_scheduler_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Scheduled digests require forward repair")
