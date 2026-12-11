"""The Manager role (document 109)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0057_manager_role"
down_revision = "0056_mailbox_read_cursor"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("The Manager role requires forward repair")
