"""Goal-driven jobs stop at a target contact count or a time budget (WP-3.1)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0036_goal_stops"
down_revision = "0035_page_evidence_results"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Goal stops require forward repair")
