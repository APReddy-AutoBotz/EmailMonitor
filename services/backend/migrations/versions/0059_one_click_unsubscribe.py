"""HTTPS one-click unsubscribe links (decision D6, RFC 8058)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0059_one_click_unsubscribe"
down_revision = "0058_go_live"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("One-click unsubscribe requires forward repair")
