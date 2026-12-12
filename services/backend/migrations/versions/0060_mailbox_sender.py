"""The sending dispatcher reads sealed Microsoft 365 credentials (document 106)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0060_mailbox_sender"
down_revision = "0059_one_click_unsubscribe"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("The mailbox sender requires forward repair")
