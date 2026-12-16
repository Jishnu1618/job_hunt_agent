"""Add discovery_runs table for M2 browser discovery tracking.

Revision ID: 0008_discovery_runs
Revises: 0007_profile_evidence
Create Date: 2026-12-16 02:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008_discovery_runs"
down_revision: str | Sequence[str] | None = "0007_profile_evidence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create discovery_runs table."""
    op.create_table(
        "discovery_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source_id", sa.String(length=80), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="running"),
        sa.Column("actions_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pages_visited", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("detail_reads", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("llm_calls_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("jobs_inserted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("stop_reason", sa.String(length=120), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_discovery_runs_source_status", "discovery_runs", ["source_id", "status"])


def downgrade() -> None:
    """Drop discovery_runs table."""
    op.drop_index("ix_discovery_runs_source_status", table_name="discovery_runs")
    op.drop_table("discovery_runs")
