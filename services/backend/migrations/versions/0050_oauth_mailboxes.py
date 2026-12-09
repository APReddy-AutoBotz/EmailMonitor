"""OAuth sign-in for Microsoft 365 and Gmail mailboxes (WP-4.1 part 2)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0050_oauth_mailboxes"
down_revision = "0049_auto_acknowledgement"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("OAuth mailbox tables require forward repair")
