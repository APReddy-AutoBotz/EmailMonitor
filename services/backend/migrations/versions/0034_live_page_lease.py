"""Live attempts with the landing-page step: 180 s lease (document 98 WP3, decision L2)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0034_live_page_lease"
down_revision = "0033_article_page_observations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("The live page lease requires forward repair")
