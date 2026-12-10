"""A privacy request also stops campaign sends (end-to-end flow finding)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0048_campaign_privacy_guard"
down_revision = "0047_usage_statement"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("The campaign privacy guard requires forward repair")
