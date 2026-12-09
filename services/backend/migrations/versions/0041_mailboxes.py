"""Journals, mailboxes and encrypted mailbox secrets (WP-4.1 part 1, NR-R01-R04)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0041_mailboxes"
down_revision = "0040_message_templates"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Mailboxes require forward repair")
