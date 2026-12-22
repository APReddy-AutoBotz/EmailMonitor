"""PMC Cloud Service full text in app jobs; 50,000 articles a month (document 113)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0066_pmc_cloud_and_monthly_limit"
down_revision = "0065_journal_searches"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("PMC Cloud Service records require forward repair")
