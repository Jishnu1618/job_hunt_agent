"""Add discovery jobs and job_sources tables.

Revision ID: 0002_discovery_jobs
Revises: 0001_initial_foundation
Create Date: 2026-12-16 00:10:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_discovery_jobs"
down_revision: str | Sequence[str] | None = "0001_initial_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create jobs and job_sources tables with identity constraints and indexes."""
    op.create_table(
        "jobs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("location", sa.String(length=200), nullable=True),
        sa.Column("canonical_url", sa.Text(), nullable=True),
        sa.Column("requisition_id", sa.String(length=128), nullable=True),
        sa.Column("jd_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("jd_hash", sa.String(length=64), nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("triage_status", sa.String(length=32), nullable=False, server_default="NEW"),
        sa.Column("remote_type", sa.String(length=32), nullable=False, server_default="unknown"),
        sa.Column("salary_text", sa.String(length=200), nullable=True),
        sa.Column("sponsorship", sa.Boolean(), nullable=True),
        sa.Column("possible_duplicate_of_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["possible_duplicate_of_id"], ["jobs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_jobs_active", "jobs", ["active"], unique=False)
    op.create_index("ix_jobs_triage_status", "jobs", ["triage_status"], unique=False)
    op.create_index("ix_jobs_company_req", "jobs", ["company", "requisition_id"], unique=False)
    op.create_index("ix_jobs_canonical_url", "jobs", ["canonical_url"], unique=False)

    op.create_table(
        "job_sources",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("board_id", sa.String(length=128), nullable=False),
        sa.Column("external_id", sa.String(length=200), nullable=True),
        sa.Column("manual_import_key", sa.String(length=64), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "board_id", "external_id", name="uq_job_sources_identity"),
        sa.UniqueConstraint("provider", "manual_import_key", name="uq_job_sources_manual_key"),
    )
    op.create_index("ix_job_sources_job_id", "job_sources", ["job_id"], unique=False)
    op.create_index(
        "ix_job_sources_provider_board_active",
        "job_sources",
        ["provider", "board_id", "active"],
        unique=False,
    )


def downgrade() -> None:
    """Drop job_sources and jobs tables."""
    op.drop_index("ix_job_sources_provider_board_active", table_name="job_sources")
    op.drop_index("ix_job_sources_job_id", table_name="job_sources")
    op.drop_table("job_sources")
    op.drop_index("ix_jobs_canonical_url", table_name="jobs")
    op.drop_index("ix_jobs_company_req", table_name="jobs")
    op.drop_index("ix_jobs_triage_status", table_name="jobs")
    op.drop_index("ix_jobs_active", table_name="jobs")
    op.drop_table("jobs")
