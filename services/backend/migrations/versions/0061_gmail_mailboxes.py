"""Gmail mailboxes: each publisher's own Google app (decision D5, document 101)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0061_gmail_mailboxes"
down_revision = "0060_mailbox_sender"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Gmail mailboxes require forward repair")
