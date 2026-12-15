"""Add email_messages table for read-only inbox review queue.

Revision ID: 0005_email_messages
Revises: 0004_tasks
Create Date: 2026-12-16 00:40:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_email_messages"
down_revision: str | Sequence[str] | None = "0004_tasks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create email_messages table without raw email body persistence."""
    op.create_table(
        "email_messages",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("gmail_message_id", sa.String(length=200), nullable=False),
        sa.Column("thread_id", sa.String(length=200), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sender", sa.String(length=300), nullable=False),
        sa.Column("subject", sa.String(length=500), nullable=False),
        sa.Column("classification", sa.String(length=64), nullable=False),
        sa.Column("review_state", sa.String(length=32), nullable=False, server_default="PENDING"),
        sa.Column("proposed_events_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("matched_application_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["matched_application_id"], ["applications.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("gmail_message_id", name="uq_email_messages_gmail_id"),
    )
    op.create_index("ix_email_messages_review_state", "email_messages", ["review_state"])
    op.create_index("ix_email_messages_thread_id", "email_messages", ["thread_id"])


def downgrade() -> None:
    """Drop email_messages table."""
    op.drop_index("ix_email_messages_thread_id", table_name="email_messages")
    op.drop_index("ix_email_messages_review_state", table_name="email_messages")
    op.drop_table("email_messages")
