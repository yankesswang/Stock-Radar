"""Mark which note highlights were chosen automatically.

Revision ID: 20261231_0005
Revises: 20261228_0004
"""

import sqlalchemy as sa
from alembic import op


revision = "20261231_0005"
down_revision = "20261228_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # On a fresh database the baseline's create_all has already made the column.
    if "auto" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("note_highlights")}:
        op.add_column("note_highlights", sa.Column("auto", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("note_highlights", "auto")
