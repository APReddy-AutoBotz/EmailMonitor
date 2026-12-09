"""Manager digest settings and send log (WP-6.2, NR-M11)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0046_manager_digest"
down_revision = "0045_attention_queue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("The manager digest requires forward repair")
