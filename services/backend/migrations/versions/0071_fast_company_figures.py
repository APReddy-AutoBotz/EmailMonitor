"""Check the company once per query for the tables that grow with every email (document 123)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0071_fast_company_figures"
down_revision = "0070_not_emailed_filter"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("The policies require forward repair")
