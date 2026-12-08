"""Per-tenant publisher host approvals (WP-2.4 follow-up)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0032_publisher_host_approvals"
down_revision = "0031_publisher_live_listing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Publisher host approvals require forward repair")
