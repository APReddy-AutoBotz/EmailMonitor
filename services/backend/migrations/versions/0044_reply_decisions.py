"""Reply decisions and decision settings (WP-5.2, NR-M04-M06)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0044_reply_decisions"
down_revision = "0043_inbound_messages"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Reply decisions require forward repair")
