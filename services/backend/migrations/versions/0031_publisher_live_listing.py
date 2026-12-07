"""The publisher lists live Europe PMC work for its tenant (WP-1.5d-5)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0031_publisher_live_listing"
down_revision = "0030_live_service_delegation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("The publisher live listing requires forward repair")
