"""A contacts filter for addresses nobody in the company has emailed (document 122)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0070_not_emailed_filter"
down_revision = "0069_staff_names"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("The filter requires forward repair")
