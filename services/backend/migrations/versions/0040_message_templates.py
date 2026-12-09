"""Message templates with versions and merge fields (WP-4.2, NR-R05)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0040_message_templates"
down_revision = "0039_research_export"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Message templates require forward repair")
