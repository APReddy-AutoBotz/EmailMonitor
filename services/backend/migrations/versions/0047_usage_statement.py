"""Monthly usage statement for hosted billing (WP-7.2)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0047_usage_statement"
down_revision = "0046_manager_digest"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("The usage statement requires forward repair")
