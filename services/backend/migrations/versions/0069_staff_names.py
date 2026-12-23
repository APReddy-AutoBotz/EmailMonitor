"""Names for the people of an organization, and who sent each email (document 117)."""

from pathlib import Path

import sqlparse
from alembic import op

revision = "0069_staff_names"
down_revision = "0068_recent_contact_rule"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in sqlparse.split(Path(__file__).with_suffix(".sql").read_text()):
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    raise RuntimeError("Staff names require forward repair")
