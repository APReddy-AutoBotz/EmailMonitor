"""Skip authors the company emailed recently (document 116)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0068_recent_contact_rule"
down_revision = "0067_faster_article_saves"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Recent contact rules require forward repair")
