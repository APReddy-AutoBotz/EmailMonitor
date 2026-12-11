"""Where each mailbox was last read up to (WP-5.1)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0056_mailbox_read_cursor"
down_revision = "0055_campaign_warm_up"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("The mailbox read cursor requires forward repair")
