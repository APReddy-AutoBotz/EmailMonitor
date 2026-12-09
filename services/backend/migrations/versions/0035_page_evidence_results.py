"""Contacts from landing pages in results and exports (document 98 WP4)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0035_page_evidence_results"
down_revision = "0034_live_page_lease"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Page evidence in results requires forward repair")
