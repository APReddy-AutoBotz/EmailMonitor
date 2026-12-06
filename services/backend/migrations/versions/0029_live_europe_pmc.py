"""Live Europe PMC source behind per-tenant enablement (WP-1.5d part 1, document 96 section 7)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0029_live_europe_pmc"
down_revision = "0028_europe_pmc_source"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Live source rows and widened fences require forward repair")
