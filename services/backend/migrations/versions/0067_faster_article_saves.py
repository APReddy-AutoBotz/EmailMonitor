"""Faster article saves: a cheap address rule and one authority check per article (document 113)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0067_faster_article_saves"
down_revision = "0066_pmc_cloud_and_monthly_limit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Faster article saves require forward repair")
