"""SQLAlchemy ORM models for the local HITL Job Engine."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Declarative base for all SQLite tables."""


class Resume(Base):
    """Registered local resume variant and its verified skill tags."""

    __tablename__ = "resumes"
    __table_args__ = (
        UniqueConstraint("label", "version", name="uq_resumes_label_version"),
        Index("ix_resumes_active", "active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    version: Mapped[str] = mapped_column(String(50), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    local_path: Mapped[str] = mapped_column(Text, nullable=False)
    skill_tags_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("profile_sources.id", ondelete="SET NULL"), nullable=True
    )
    evidence_ids_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class Job(Base):
    """Canonical job vacancy record deduplicated across trusted identities."""

    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_active", "active"),
        Index("ix_jobs_triage_status", "triage_status"),
        Index("ix_jobs_company_req", "company", "requisition_id"),
        Index("ix_jobs_canonical_url", "canonical_url"),
        Index("ix_jobs_queue_state", "queue_state"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company: Mapped[str] = mapped_column(String(200), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    location: Mapped[str | None] = mapped_column(String(200), nullable=True)
    canonical_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    requisition_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    jd_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    jd_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    triage_status: Mapped[str] = mapped_column(String(32), nullable=False, default="NEW")
    remote_type: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    salary_text: Mapped[str | None] = mapped_column(String(200), nullable=True)
    sponsorship: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    possible_duplicate_of_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )
    queue_state: Mapped[str] = mapped_column(String(32), nullable=False, default="ready")
    direct_job_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    post_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    link_verification_state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unverified"
    )
    missing_fields_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    source_kind: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")

    sources: Mapped[list[JobSource]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )
    scores: Mapped[list[JobScore]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )


class JobSource(Base):
    """Per-source provenance and exact external identity for a Job."""

    __tablename__ = "job_sources"
    __table_args__ = (
        UniqueConstraint("provider", "board_id", "external_id", name="uq_job_sources_identity"),
        UniqueConstraint("provider", "manual_import_key", name="uq_job_sources_manual_key"),
        Index("ix_job_sources_job_id", "job_id"),
        Index("ix_job_sources_provider_board_active", "provider", "board_id", "active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    board_id: Mapped[str] = mapped_column(String(128), nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    manual_import_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    job: Mapped[Job] = relationship(back_populates="sources")


class JobScore(Base):
    """Cached deterministic ranking verdict keyed by JD, profile, scoring, and resume hashes."""

    __tablename__ = "job_scores"
    __table_args__ = (
        UniqueConstraint(
            "job_id",
            "jd_hash",
            "profile_version",
            "scoring_version",
            "resume_inventory_hash",
            name="uq_job_scores_cache_key",
        ),
        Index("ix_job_scores_job_created", "job_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    jd_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    scoring_version: Mapped[int] = mapped_column(Integer, nullable=False)
    resume_inventory_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    eligibility: Mapped[str] = mapped_column(String(32), nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    verdict_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    job: Mapped[Job] = relationship(back_populates="scores")


class JdExtraction(Base):
    """Cached public-only structured JD extraction keyed by JD hash and extractor version."""

    __tablename__ = "jd_extractions"
    __table_args__ = (
        UniqueConstraint("jd_hash", "extractor_version", name="uq_jd_extractions_cache_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    jd_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    extractor_version: Mapped[str] = mapped_column(String(128), nullable=False)
    result_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class Application(Base):
    """Confirmed recruitment application record separate from triage and form attempts."""

    __tablename__ = "applications"
    __table_args__ = (
        Index("ix_applications_job_id", "job_id"),
        Index("ix_applications_status", "recruitment_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )
    submitted_resume_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("resumes.id", ondelete="SET NULL"), nullable=True
    )
    source_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("job_sources.id", ondelete="SET NULL"), nullable=True
    )
    company_snapshot: Mapped[str] = mapped_column(String(200), nullable=False)
    title_snapshot: Mapped[str] = mapped_column(String(300), nullable=False)
    recruitment_status: Mapped[str] = mapped_column(String(32), nullable=False, default="APPLIED")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmation_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="manual_attestation"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    events: Mapped[list[ApplicationEvent]] = relationship(
        back_populates="application", cascade="all, delete-orphan"
    )


class ApplicationEvent(Base):
    """Append-only timeline event for an application."""

    __tablename__ = "application_events"
    __table_args__ = (
        UniqueConstraint("event_key", name="uq_application_events_event_key"),
        Index("ix_application_events_app_recorded", "application_id", "recorded_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    application_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    source_message_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    event_key: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)

    application: Mapped[Application] = relationship(back_populates="events")


class Task(Base):
    """Actionable deadline, follow-up, or review task linked to an application or event."""

    __tablename__ = "tasks"
    __table_args__ = (
        UniqueConstraint("dedup_key", name="uq_tasks_dedup_key"),
        Index("ix_tasks_status_due", "status", "due_at"),
        Index("ix_tasks_application_id", "application_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    application_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=True
    )
    task_type: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="OPEN")
    event_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("application_events.id", ondelete="SET NULL"), nullable=True
    )
    dedup_key: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class EmailMessage(Base):
    """Minimal metadata and proposed status events from read-only Gmail sync (no raw body)."""

    __tablename__ = "email_messages"
    __table_args__ = (
        UniqueConstraint("gmail_message_id", name="uq_email_messages_gmail_id"),
        Index("ix_email_messages_review_state", "review_state"),
        Index("ix_email_messages_thread_id", "thread_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    gmail_message_id: Mapped[str] = mapped_column(String(200), nullable=False)
    thread_id: Mapped[str] = mapped_column(String(200), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sender: Mapped[str] = mapped_column(String(300), nullable=False)
    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    classification: Mapped[str] = mapped_column(String(64), nullable=False)
    review_state: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    proposed_events_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    matched_application_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class RelevanceResult(Base):
    """Cached semantic relevance screening classification and verified JD evidence."""

    __tablename__ = "relevance_results"
    __table_args__ = (
        UniqueConstraint(
            "job_id",
            "jd_hash",
            "search_profile_version",
            "classifier_version",
            name="uq_relevance_results_cache_key",
        ),
        Index("ix_relevance_results_state", "relevance"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    jd_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    search_profile_version: Mapped[int] = mapped_column(Integer, nullable=False)
    classifier_version: Mapped[str] = mapped_column(String(64), nullable=False)
    relevance: Mapped[str] = mapped_column(String(32), nullable=False)
    role_family: Mapped[str | None] = mapped_column(String(100), nullable=True)
    evidence_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class DiscoveryRun(Base):
    """Durable execution log for bounded browser and source discovery runs."""

    __tablename__ = "discovery_runs"
    __table_args__ = (Index("ix_discovery_runs_source_status", "source_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="running")
    actions_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pages_visited: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    detail_reads: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    llm_calls_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    jobs_inserted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stop_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProfileSource(Base):
    """Imported candidate source material (resume, transcript, portfolio, GitHub, coursework)."""

    __tablename__ = "profile_sources"
    __table_args__ = (
        UniqueConstraint("source_type", "label", "version", name="uq_profile_sources_label_ver"),
        Index("ix_profile_sources_type_status", "source_type", "import_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    local_reference: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    import_status: Mapped[str] = mapped_column(String(32), nullable=False, default="parsed")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    evidence_items: Mapped[list[ProfileEvidence]] = relationship(
        back_populates="source", cascade="all, delete-orphan"
    )


class ProfileEvidence(Base):
    """Traceable candidate claim extracted from a profile_source with verification status."""

    __tablename__ = "profile_evidence"
    __table_args__ = (
        Index("ix_profile_evidence_status", "verification_status"),
        Index("ix_profile_evidence_type_value", "fact_type", "fact_value"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("profile_sources.id", ondelete="CASCADE"), nullable=False
    )
    fact_type: Mapped[str] = mapped_column(String(32), nullable=False)
    fact_value: Mapped[str] = mapped_column(String(300), nullable=False)
    context: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    locator: Mapped[str] = mapped_column(String(200), nullable=False)
    excerpt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    verification_status: Mapped[str] = mapped_column(String(32), nullable=False, default="proposed")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    source: Mapped[ProfileSource] = relationship(back_populates="evidence_items")


class ProfileVersion(Base):
    """Immutable snapshot of verified candidate profile evidence and preferences."""

    __tablename__ = "profile_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    preferences_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ManualIntakeItem(Base):
    """Queue and audit log of owner-submitted URLs, bulk lists, pasted JDs, and hiring posts."""

    __tablename__ = "manual_intake_items"
    __table_args__ = (Index("ix_manual_intake_status", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    input_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    detected_category: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    job_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ApplicationAttempt(Base):
    """Pre-submission HITL application preparation attempt (never auto-submitted)."""

    __tablename__ = "application_attempts"
    __table_args__ = (Index("ix_application_attempts_job_status", "job_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    resume_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("resumes.id", ondelete="SET NULL"), nullable=True
    )
    target_url: Mapped[str] = mapped_column(Text, nullable=False)
    allowed_hosts_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="approved_to_prepare")
    current_page_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    wizard_step: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    actions_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    llm_calls_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stop_reason: Mapped[str | None] = mapped_column(String(160), nullable=True)
    human_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    history_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    confirmed_application_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("applications.id", ondelete="SET NULL"), nullable=True
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    fields: Mapped[list[ApplicationFieldFill]] = relationship(
        back_populates="attempt", cascade="all, delete-orphan"
    )


class ApplicationFieldFill(Base):
    """Per-field proposed, approved, and executed fill record for an application attempt."""

    __tablename__ = "application_field_fills"
    __table_args__ = (
        Index("ix_application_field_fills_attempt_status", "attempt_id", "approval_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    attempt_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("application_attempts.id", ondelete="CASCADE"), nullable=False
    )
    page_step: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    element_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    field_key: Mapped[str] = mapped_column(String(120), nullable=False)
    field_label: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    field_kind: Mapped[str] = mapped_column(String(32), nullable=False, default="text")
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="profile_identity")
    evidence_ids_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    proposed_value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    approved_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    approval_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending_human"
    )
    fill_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    attempt: Mapped[ApplicationAttempt] = relationship(back_populates="fields")


class QaBankEntry(Base):
    """Owner-approved reusable screening answers grounded in local profile evidence."""

    __tablename__ = "qa_bank_entries"
    __table_args__ = (Index("ix_qa_bank_entries_key_approved", "canonical_key", "approved"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    question_pattern: Mapped[str] = mapped_column(String(300), nullable=False)
    canonical_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    answer_text: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[str] = mapped_column(String(32), nullable=False, default="global")
    evidence_ids_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    approved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class EmailDraft(Base):
    """Custom HITL application/outreach email draft optionally saved to Gmail Drafts."""

    __tablename__ = "email_drafts"
    __table_args__ = (
        Index("ix_email_drafts_status", "status"),
        Index("ix_email_drafts_job_id", "job_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )
    resume_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("resumes.id", ondelete="SET NULL"), nullable=True
    )
    recipient_email: Mapped[str] = mapped_column(String(320), nullable=False)
    company: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    role_title: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    job_description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tone: Mapped[str] = mapped_column(String(32), nullable=False, default="concise")
    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    body_text: Mapped[str] = mapped_column(Text, nullable=False)
    grounded_evidence_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    generation_source: Mapped[str] = mapped_column(
        String(32), nullable=False, default="deterministic_template"
    )
    gmail_draft_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    gmail_message_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="drafted")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
