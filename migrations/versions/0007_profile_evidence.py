"""Add profile_sources, profile_evidence, and profile_versions tables.

Revision ID: 0007_profile_evidence
Revises: 0006_relevance_results
Create Date: 2026-12-16 01:30:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_profile_evidence"
down_revision: str | Sequence[str] | None = "0006_relevance_results"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create M1 multi-source profile evidence tables and link resumes."""
    op.create_table(
        "profile_sources",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("local_reference", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("import_status", sa.String(length=32), nullable=False, server_default="parsed"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source_type", "label", "version", name="uq_profile_sources_label_ver"),
    )
    op.create_index(
        "ix_profile_sources_type_status",
        "profile_sources",
        ["source_type", "import_status"],
    )

    op.create_table(
        "profile_evidence",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("fact_type", sa.String(length=32), nullable=False),
        sa.Column("fact_value", sa.String(length=300), nullable=False),
        sa.Column("context", sa.String(length=32), nullable=False, server_default="unknown"),
        sa.Column("locator", sa.String(length=200), nullable=False),
        sa.Column("excerpt", sa.Text(), nullable=False, server_default=""),
        sa.Column("metadata_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column(
            "verification_status",
            sa.String(length=32),
            nullable=False,
            server_default="proposed",
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["source_id"], ["profile_sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_profile_evidence_status", "profile_evidence", ["verification_status"])
    op.create_index(
        "ix_profile_evidence_type_value", "profile_evidence", ["fact_type", "fact_value"]
    )

    op.create_table(
        "profile_versions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("snapshot_json", sa.Text(), nullable=False),
        sa.Column("preferences_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("version_number", name="uq_profile_versions_number"),
    )

    with op.batch_alter_table("resumes") as batch_op:
        batch_op.add_column(sa.Column("source_id", sa.Integer(), nullable=True))
        batch_op.add_column(
            sa.Column("evidence_ids_json", sa.Text(), nullable=False, server_default="[]")
        )
        batch_op.create_foreign_key(
            "fk_resumes_source_id",
            "profile_sources",
            ["source_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    """Remove M1 profile evidence tables and resume links."""
    with op.batch_alter_table("resumes") as batch_op:
        batch_op.drop_constraint("fk_resumes_source_id", type_="foreignkey")
        batch_op.drop_column("evidence_ids_json")
        batch_op.drop_column("source_id")

    op.drop_table("profile_versions")
    op.drop_index("ix_profile_evidence_type_value", table_name="profile_evidence")
    op.drop_index("ix_profile_evidence_status", table_name="profile_evidence")
    op.drop_table("profile_evidence")
    op.drop_index("ix_profile_sources_type_status", table_name="profile_sources")
    op.drop_table("profile_sources")
