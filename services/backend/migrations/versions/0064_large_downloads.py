"""Large contact downloads: speed, no missed new contacts, date range (document 111)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0064_large_downloads"
down_revision = "0063_graph_read_cursor"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Large downloads require forward repair")
