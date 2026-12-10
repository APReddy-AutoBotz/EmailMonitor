"""Automatic acknowledgements of decided replies (WP-5.4b), off by default."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0049_auto_acknowledgement"
down_revision = "0048_campaign_privacy_guard"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Automatic acknowledgements require forward repair")
