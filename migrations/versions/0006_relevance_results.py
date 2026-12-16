"""Add relevance_results table for Phase 1C semantic screening and backlog state.

Revision ID: 0006_relevance_results
Revises: 0005_email_messages
Create Date: 2026-12-16 01:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_relevance_results"
down_revision: str | Sequence[str] | None = "0005_email_messages"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create relevance_results table and indexes."""
    op.create_table(
        "relevance_results",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("jd_hash", sa.String(length=64), nullable=False),
        sa.Column("search_profile_version", sa.Integer(), nullable=False),
        sa.Column("classifier_version", sa.String(length=64), nullable=False),
        sa.Column("relevance", sa.String(length=32), nullable=False),
        sa.Column("role_family", sa.String(length=100), nullable=True),
        sa.Column("evidence_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "job_id",
            "jd_hash",
            "search_profile_version",
            "classifier_version",
            name="uq_relevance_results_cache_key",
        ),
    )
    op.create_index("ix_relevance_results_state", "relevance_results", ["relevance"])


def downgrade() -> None:
    """Drop relevance_results table."""
    op.drop_index("ix_relevance_results_state", table_name="relevance_results")
    op.drop_table("relevance_results")
