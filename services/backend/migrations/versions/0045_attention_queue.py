"""Attention queue for replies that need a person (WP-5.4, NR-M07-M08)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0045_attention_queue"
down_revision = "0044_reply_decisions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("The attention queue requires forward repair")
