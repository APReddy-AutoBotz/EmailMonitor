"""Research export layout with the document 93 section 7 columns (WP-3.2, NR-F12)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0039_research_export"
down_revision = "0038_saved_searches"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Research export layout requires forward repair")
