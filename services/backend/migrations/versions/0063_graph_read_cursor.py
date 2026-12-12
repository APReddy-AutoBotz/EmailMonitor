"""Delta cursor for reading Microsoft 365 inboxes through Graph (document 108)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0063_graph_read_cursor"
down_revision = "0062_rotated_refresh_tokens"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Gmail mailboxes require forward repair")
