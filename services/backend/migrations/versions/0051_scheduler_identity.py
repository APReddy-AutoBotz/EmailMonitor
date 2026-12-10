"""The scheduler identity and schedules (document 107, S1 to S3)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0051_scheduler_identity"
down_revision = "0050_oauth_mailboxes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Scheduler identity tables require forward repair")
