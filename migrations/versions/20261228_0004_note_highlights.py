"""Add note_highlights: highlighter marks on library notes.

Revision ID: 20261228_0004
Revises: 20261228_0003
"""

import sqlalchemy as sa
from alembic import op


revision = "20261228_0004"
down_revision = "20261228_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # On a fresh database the baseline's create_all has already made the table.
    if sa.inspect(op.get_bind()).has_table("note_highlights"):
        return
    op.create_table(
        "note_highlights",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("prefix", sa.String(), nullable=False),
        sa.Column("suffix", sa.String(), nullable=False),
        sa.Column("start", sa.Integer(), nullable=False),
        sa.Column("color", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_note_highlights_key", "note_highlights", ["key"])


def downgrade() -> None:
    op.drop_table("note_highlights")
