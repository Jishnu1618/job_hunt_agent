"""Add email_drafts table for HITL custom outreach drafting and Gmail draft sync.

Revision ID: 0011_email_drafts
Revises: 0010_application_agent
Create Date: 2026-12-21 01:05:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011_email_drafts"
down_revision: str | Sequence[str] | None = "0010_application_agent"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create email_drafts table cleanly."""
    op.create_table(
        "email_drafts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("resume_id", sa.Integer(), nullable=True),
        sa.Column("recipient_email", sa.String(length=320), nullable=False),
        sa.Column("company", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("role_title", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("job_description", sa.Text(), nullable=False, server_default=""),
        sa.Column("tone", sa.String(length=32), nullable=False, server_default="concise"),
        sa.Column("subject", sa.String(length=500), nullable=False),
        sa.Column("body_text", sa.Text(), nullable=False),
        sa.Column("grounded_evidence_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column(
            "generation_source",
            sa.String(length=32),
            nullable=False,
            server_default="deterministic_template",
        ),
        sa.Column("gmail_draft_id", sa.String(length=200), nullable=True),
        sa.Column("gmail_message_id", sa.String(length=200), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="drafted"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["resume_id"], ["resumes.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_email_drafts_status", "email_drafts", ["status"])
    op.create_index("ix_email_drafts_job_id", "email_drafts", ["job_id"])


def downgrade() -> None:
    """Drop email_drafts table cleanly."""
    op.drop_index("ix_email_drafts_job_id", table_name="email_drafts")
    op.drop_index("ix_email_drafts_status", table_name="email_drafts")
    op.drop_table("email_drafts")
