"""Optional warm-up ramp for campaigns (WP-4.3)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0055_campaign_warm_up"
down_revision = "0054_known_contacts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Campaign warm-up requires forward repair")
