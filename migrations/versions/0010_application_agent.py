"""Add HITL application_attempts, application_field_fills, and qa_bank_entries tables.

Revision ID: 0010_application_agent
Revises: 0009_discovery_queues_and_intake
Create Date: 2026-12-18 12:55:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_application_agent"
down_revision: str | Sequence[str] | None = "0009_discovery_queues_and_intake"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create HITL pre-submission application tracking and Q&A bank tables."""
    op.create_table(
        "application_attempts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("resume_id", sa.Integer(), nullable=True),
        sa.Column("target_url", sa.Text(), nullable=False),
        sa.Column("allowed_hosts_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default="approved_to_prepare"
        ),
        sa.Column("current_page_url", sa.Text(), nullable=True),
        sa.Column("wizard_step", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("actions_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("llm_calls_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("stop_reason", sa.String(length=160), nullable=True),
        sa.Column("human_reason", sa.String(length=300), nullable=True),
        sa.Column("history_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("confirmed_application_id", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["resume_id"], ["resumes.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["confirmed_application_id"], ["applications.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_application_attempts_job_status",
        "application_attempts",
        ["job_id", "status"],
    )

    op.create_table(
        "application_field_fills",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("attempt_id", sa.Integer(), nullable=False),
        sa.Column("page_step", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("element_id", sa.String(length=64), nullable=True),
        sa.Column("field_key", sa.String(length=120), nullable=False),
        sa.Column("field_label", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("field_kind", sa.String(length=32), nullable=False, server_default="text"),
        sa.Column(
            "source_type", sa.String(length=32), nullable=False, server_default="profile_identity"
        ),
        sa.Column("evidence_ids_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("proposed_value", sa.Text(), nullable=False, server_default=""),
        sa.Column("approved_value", sa.Text(), nullable=True),
        sa.Column(
            "approval_status", sa.String(length=32), nullable=False, server_default="pending_human"
        ),
        sa.Column("fill_status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["attempt_id"], ["application_attempts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_application_field_fills_attempt_status",
        "application_field_fills",
        ["attempt_id", "approval_status"],
    )

    op.create_table(
        "qa_bank_entries",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("question_pattern", sa.String(length=300), nullable=False),
        sa.Column("canonical_key", sa.String(length=120), nullable=True),
        sa.Column("answer_text", sa.Text(), nullable=False),
        sa.Column("scope", sa.String(length=32), nullable=False, server_default="global"),
        sa.Column("evidence_ids_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("approved", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_qa_bank_entries_key_approved",
        "qa_bank_entries",
        ["canonical_key", "approved"],
    )


def downgrade() -> None:
    """Drop HITL application agent tables in reverse dependency order."""
    op.drop_index("ix_qa_bank_entries_key_approved", table_name="qa_bank_entries")
    op.drop_table("qa_bank_entries")

    op.drop_index(
        "ix_application_field_fills_attempt_status",
        table_name="application_field_fills",
    )
    op.drop_table("application_field_fills")

    op.drop_index("ix_application_attempts_job_status", table_name="application_attempts")
    op.drop_table("application_attempts")
