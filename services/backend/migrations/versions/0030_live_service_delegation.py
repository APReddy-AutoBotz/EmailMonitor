"""Live Europe PMC work delegated to the tenant worker service (WP-1.5d-4)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0030_live_service_delegation"
down_revision = "0029_live_europe_pmc"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("The widened service delegation requires forward repair")
