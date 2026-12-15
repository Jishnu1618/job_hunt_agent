"""Add job_scores, jd_extractions, applications, and application_events tables.

Revision ID: 0003_ranking_and_applications
Revises: 0002_discovery_jobs
Create Date: 2026-12-16 00:20:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_ranking_and_applications"
down_revision: str | Sequence[str] | None = "0002_discovery_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create Phase 2 ranking cache and manual application tracking tables."""
    op.create_table(
        "job_scores",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("jd_hash", sa.String(length=64), nullable=False),
        sa.Column("profile_version", sa.Integer(), nullable=False),
        sa.Column("scoring_version", sa.Integer(), nullable=False),
        sa.Column("resume_inventory_hash", sa.String(length=64), nullable=False),
        sa.Column("eligibility", sa.String(length=32), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("verdict_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "job_id",
            "jd_hash",
            "profile_version",
            "scoring_version",
            "resume_inventory_hash",
            name="uq_job_scores_cache_key",
        ),
    )
    op.create_index("ix_job_scores_job_created", "job_scores", ["job_id", "created_at"])

    op.create_table(
        "jd_extractions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("jd_hash", sa.String(length=64), nullable=False),
        sa.Column("extractor_version", sa.String(length=128), nullable=False),
        sa.Column("result_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("jd_hash", "extractor_version", name="uq_jd_extractions_cache_key"),
    )

    op.create_table(
        "applications",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("submitted_resume_id", sa.Integer(), nullable=True),
        sa.Column("source_id", sa.Integer(), nullable=True),
        sa.Column("company_snapshot", sa.String(length=200), nullable=False),
        sa.Column("title_snapshot", sa.String(length=300), nullable=False),
        sa.Column(
            "recruitment_status", sa.String(length=32), nullable=False, server_default="APPLIED"
        ),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "confirmation_type",
            sa.String(length=32),
            nullable=False,
            server_default="manual_attestation",
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["submitted_resume_id"], ["resumes.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_id"], ["job_sources.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_applications_job_id", "applications", ["job_id"])
    op.create_index("ix_applications_status", "applications", ["recruitment_status"])

    op.create_table(
        "application_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("application_id", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("source_message_id", sa.String(length=200), nullable=True),
        sa.Column("event_key", sa.String(length=200), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["application_id"], ["applications.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_key", name="uq_application_events_event_key"),
    )
    op.create_index(
        "ix_application_events_app_recorded",
        "application_events",
        ["application_id", "recorded_at"],
    )


def downgrade() -> None:
    """Drop Phase 2 ranking cache and manual application tracking tables."""
    op.drop_index("ix_application_events_app_recorded", table_name="application_events")
    op.drop_table("application_events")
    op.drop_index("ix_applications_status", table_name="applications")
    op.drop_index("ix_applications_job_id", table_name="applications")
    op.drop_table("applications")
    op.drop_table("jd_extractions")
    op.drop_index("ix_job_scores_job_created", table_name="job_scores")
    op.drop_table("job_scores")
