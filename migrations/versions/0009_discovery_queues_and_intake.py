"""Add M3 discovery queue metadata on jobs and manual_intake_items table.

Revision ID: 0009_discovery_queues_and_intake
Revises: 0008_discovery_runs
Create Date: 2026-12-18 03:45:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_discovery_queues_and_intake"
down_revision: str | Sequence[str] | None = "0008_discovery_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add discovery queue fields to jobs and create manual_intake_items table."""
    with op.batch_alter_table("jobs") as batch_op:
        batch_op.add_column(
            sa.Column("queue_state", sa.String(length=32), nullable=False, server_default="ready")
        )
        batch_op.add_column(sa.Column("direct_job_url", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("post_url", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "link_verification_state",
                sa.String(length=32),
                nullable=False,
                server_default="unverified",
            )
        )
        batch_op.add_column(
            sa.Column("missing_fields_json", sa.Text(), nullable=False, server_default="[]")
        )
        batch_op.add_column(
            sa.Column("source_kind", sa.String(length=32), nullable=False, server_default="unknown")
        )
        batch_op.create_index("ix_jobs_queue_state", ["queue_state"])

    op.create_table(
        "manual_intake_items",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("input_kind", sa.String(length=32), nullable=False),
        sa.Column(
            "detected_category", sa.String(length=32), nullable=False, server_default="unknown"
        ),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("raw_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_manual_intake_status", "manual_intake_items", ["status"])


def downgrade() -> None:
    """Drop manual_intake_items table and discovery queue fields on jobs."""
    op.drop_index("ix_manual_intake_status", table_name="manual_intake_items")
    op.drop_table("manual_intake_items")

    with op.batch_alter_table("jobs") as batch_op:
        batch_op.drop_index("ix_jobs_queue_state")
        batch_op.drop_column("source_kind")
        batch_op.drop_column("missing_fields_json")
        batch_op.drop_column("link_verification_state")
        batch_op.drop_column("post_url")
        batch_op.drop_column("direct_job_url")
        batch_op.drop_column("queue_state")
