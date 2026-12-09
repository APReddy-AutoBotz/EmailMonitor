"""Landing-page records per live article (WP-2.3, document 98 work package 1)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0033_article_page_observations"
down_revision = "0032_publisher_host_approvals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Article page observations require forward repair")
