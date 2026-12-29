"""Add note_reads: which library notes have been marked as read.

Revision ID: 20261228_0003
Revises: 20261107_0002
"""

import sqlalchemy as sa
from alembic import op


revision = "20261228_0003"
down_revision = "20261107_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # On a fresh database the baseline's create_all has already made the table.
    if sa.inspect(op.get_bind()).has_table("note_reads"):
        return
    op.create_table(
        "note_reads",
        sa.Column("key", sa.String(), primary_key=True),
        sa.Column("read_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("note_reads")
