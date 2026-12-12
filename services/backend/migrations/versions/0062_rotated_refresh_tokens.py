"""Store refresh tokens that a provider rotates (document 106)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0062_rotated_refresh_tokens"
down_revision = "0061_gmail_mailboxes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Gmail mailboxes require forward repair")
