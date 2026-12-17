"""Ranking cache orchestration, triage mutations, and confirmed application tracking."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import case, select
from sqlalchemy.orm import Session, sessionmaker

from app.discovery.relevance import get_latest_relevance_facts
from app.jd_intelligence import get_or_extract_jd
from app.llm import LLMProvider
from app.models import (
    Application,
    ApplicationEvent,
    Job,
    JobScore,
    JobSource,
    Resume,
    Task,
    utc_now,
)
from app.profile import CandidateProfile
from app.ranking import (
    JobInput,
    RankingVerdict,
    ScoringConfig,
    compute_resume_inventory_hash,
    score_job,
)
from app.schemas import TriageStatus

RECRUITMENT_STATUSES = (
    "APPLIED",
    "OA",
    "INTERVIEW",
    "OFFER",
    "OFFER_ACCEPTED",
    "OFFER_DECLINED",
    "REJECTED",
    "WITHDRAWN",
)
TERMINAL_RECRUITMENT_STATUSES = frozenset(
    {"OFFER_ACCEPTED", "OFFER_DECLINED", "REJECTED", "WITHDRAWN"}
)
TaskStatus = Literal["OPEN", "DONE", "DISMISSED"]


class DuplicateApplicationError(ValueError):
    """Raised when an application already exists for a job without reapplication confirmation."""


@dataclass(slots=True)
class RankedJobItem:
    """Ranked job paired with its verdict and cache status."""

    job_id: int
    company: str
    title: str
    location: str | None
    triage_status: str
    canonical_url: str | None
    verdict: RankingVerdict
    cache_hit: bool
    stale: bool
    queue_state: str = "ready"
    direct_job_url: str | None = None


@dataclass(slots=True)
class RecordedApplicationResult:
    """Summary returned when recording a human-confirmed job application."""

    application_id: int
    job_id: int
    recruitment_status: str
    submitted_resume_id: int | None
    warnings: list[str] = field(default_factory=list)


def sync_profile_resumes(session: Session, profile: CandidateProfile) -> dict[str, int]:
    """Sync profile resume inventory entries into the resumes table without erasing old rows."""
    id_map: dict[str, int] = {}
    for item in profile.resumes:
        existing = session.scalar(
            select(Resume).where(Resume.label == item.label, Resume.version == item.version)
        )
        tags_json = json.dumps(item.skill_tags)
        sha_val = item.sha256 or ("0" * 64)
        if existing is not None:
            existing.active = item.active
            existing.skill_tags_json = tags_json
            if item.evidence_ids:
                existing.evidence_ids_json = json.dumps(item.evidence_ids)
            if item.sha256:
                existing.sha256 = item.sha256
            existing.local_path = item.local_path
            id_map[item.id] = existing.id
        else:
            row = Resume(
                label=item.label,
                version=item.version,
                sha256=sha_val,
                local_path=item.local_path,
                skill_tags_json=tags_json,
                evidence_ids_json=json.dumps(item.evidence_ids),
                active=item.active,
            )
            session.add(row)
            session.flush()
            id_map[item.id] = row.id
    return id_map


def rank_active_jobs(
    session_factory: sessionmaker[Session],
    profile: CandidateProfile,
    scoring_config: ScoringConfig,
    *,
    use_cache: bool = True,
    now: datetime | None = None,
    provider: LLMProvider | None = None,
) -> list[RankedJobItem]:
    """Score active jobs using extraction/score caches and return queue-safe ordered verdicts."""
    eval_now = now or datetime.now(UTC)
    inv_hash = compute_resume_inventory_hash(profile.resumes)
    results: list[RankedJobItem] = []

    with session_factory.begin() as session:
        sync_profile_resumes(session, profile)
        jobs = session.scalars(select(Job).where(Job.active.is_(True)).order_by(Job.id)).all()

        for job in jobs:
            cached: JobScore | None = None
            if use_cache:
                cached = session.scalar(
                    select(JobScore).where(
                        JobScore.job_id == job.id,
                        JobScore.jd_hash == job.jd_hash,
                        JobScore.profile_version == profile.profile_version,
                        JobScore.scoring_version == scoring_config.scoring_version,
                        JobScore.resume_inventory_hash == inv_hash,
                    )
                )

            if cached is not None:
                verdict = RankingVerdict.model_validate_json(cached.verdict_json)
                cache_hit = True
            else:
                extraction = get_or_extract_jd(
                    session,
                    jd_text=job.jd_text,
                    jd_hash=job.jd_hash,
                    title=job.title,
                    scoring_config=scoring_config,
                    provider=provider,
                    use_cache=use_cache,
                )
                rel_facts = get_latest_relevance_facts(session, job.id, job.jd_hash)
                if (
                    extraction.model_id == "deterministic"
                    and rel_facts is not None
                    and rel_facts[1].source == "llm_verified"
                    and (rel_facts[1].required_skills or rel_facts[1].preferred_skills)
                ):
                    merged_groups = (
                        [[s] for s in rel_facts[1].required_skills]
                        if rel_facts[1].required_skills
                        else extraction.required_skill_groups
                    )
                    merged_pref = list(extraction.preferred_skills)
                    for pref in rel_facts[1].preferred_skills:
                        if pref not in merged_pref:
                            merged_pref.append(pref)
                    extraction = extraction.model_copy(
                        update={
                            "required_skill_groups": merged_groups,
                            "preferred_skills": merged_pref,
                        }
                    )

                verdict = score_job(
                    JobInput(
                        id=job.id,
                        title=job.title,
                        company=job.company,
                        location=job.location,
                        remote_type=job.remote_type,
                        jd_text=job.jd_text,
                        posted_at=job.posted_at,
                        sponsorship=job.sponsorship,
                    ),
                    profile,
                    scoring_config,
                    now=eval_now,
                    extraction=extraction,
                    queue_state=job.queue_state,
                )
                cache_hit = False
                existing_same_key = session.scalar(
                    select(JobScore).where(
                        JobScore.job_id == job.id,
                        JobScore.jd_hash == job.jd_hash,
                        JobScore.profile_version == profile.profile_version,
                        JobScore.scoring_version == scoring_config.scoring_version,
                        JobScore.resume_inventory_hash == inv_hash,
                    )
                )
                verdict_json = verdict.model_dump_json()
                if existing_same_key is not None:
                    existing_same_key.eligibility = verdict.eligibility
                    existing_same_key.score = verdict.score
                    existing_same_key.verdict_json = verdict_json
                else:
                    session.add(
                        JobScore(
                            job_id=job.id,
                            jd_hash=job.jd_hash,
                            profile_version=profile.profile_version,
                            scoring_version=scoring_config.scoring_version,
                            resume_inventory_hash=inv_hash,
                            eligibility=verdict.eligibility,
                            score=verdict.score,
                            verdict_json=verdict_json,
                        )
                    )

            results.append(
                RankedJobItem(
                    job_id=job.id,
                    company=job.company,
                    title=job.title,
                    location=job.location,
                    triage_status=job.triage_status,
                    canonical_url=job.canonical_url,
                    verdict=verdict,
                    cache_hit=cache_hit,
                    stale=False,
                    queue_state=job.queue_state,
                    direct_job_url=job.direct_job_url,
                )
            )

    def _sort_key(item: RankedJobItem) -> tuple[int, int, int, int, float, float, int]:
        # Confirmed-ineligible cannot outrank eligible/needs_review ready items; separate queues.
        if item.verdict.eligibility == "ineligible":
            bucket = 2
        elif item.queue_state == "ready":
            bucket = 0
        else:
            bucket = 1
        elig_rank = 0 if item.verdict.eligibility == "eligible" else 1
        return (
            bucket,
            elig_rank,
            -item.verdict.fit_lower,
            -item.verdict.score,
            -item.verdict.evidence_coverage,
            -item.verdict.factor_scores.get("freshness", 0.0),
            item.job_id,
        )

    results.sort(key=_sort_key)
    return results


def get_latest_cached_score(
    session: Session, job_id: int, current_profile_version: int
) -> tuple[RankingVerdict, bool] | None:
    """Return latest stored score for job_id plus whether it is stale vs current_profile_version."""
    row = session.scalar(
        select(JobScore)
        .where(JobScore.job_id == job_id)
        .order_by(JobScore.created_at.desc(), JobScore.id.desc())
    )
    if row is None:
        return None
    verdict = RankingVerdict.model_validate_json(row.verdict_json)
    is_stale = row.profile_version != current_profile_version
    return verdict, is_stale


def set_job_triage(
    session_factory: sessionmaker[Session],
    job_id: int,
    triage_status: TriageStatus,
) -> Job:
    """Update a job's triage status without creating any application record."""
    with session_factory.begin() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise LookupError(f"Job #{job_id} not found")
        job.triage_status = triage_status
        session.flush()
        session.expunge(job)
        return job


def record_manual_application(
    session_factory: sessionmaker[Session],
    *,
    job_id: int,
    confirmed: bool,
    submitted_resume_id: int | None = None,
    source_id: int | None = None,
    submitted_at: datetime | None = None,
    confirmation_type: str = "manual_attestation",
    allow_reapply: bool = False,
) -> RecordedApplicationResult:
    """Record a confirmed application and append its initial event transactionally."""
    if not confirmed:
        raise ValueError(
            "Explicit human confirmation is required before recording an APPLIED application."
        )

    warnings: list[str] = []
    with session_factory.begin() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise LookupError(f"Job #{job_id} not found")

        existing_for_job = session.scalar(select(Application).where(Application.job_id == job_id))
        if existing_for_job is not None and not allow_reapply:
            raise DuplicateApplicationError(
                f"Job #{job_id} already has application #{existing_for_job.id}. "
                "Confirm reapplication explicitly to record another attempt."
            )

        cutoff = utc_now() - timedelta(days=90)
        recent_same_company = session.scalar(
            select(Application).where(
                Application.company_snapshot == job.company,
                Application.updated_at >= cutoff,
            )
        )
        if recent_same_company is not None and recent_same_company.job_id != job_id:
            warnings.append(
                f"Recent application #{recent_same_company.id} already exists for {job.company} "
                "within the last 90 days."
            )

        if submitted_resume_id is not None and session.get(Resume, submitted_resume_id) is None:
            raise LookupError(f"Resume #{submitted_resume_id} not found")

        resolved_source_id = source_id
        if resolved_source_id is None:
            primary_source = session.scalar(
                select(JobSource).where(JobSource.job_id == job_id).order_by(JobSource.id)
            )
            if primary_source is not None:
                resolved_source_id = primary_source.id

        now = utc_now()
        app = Application(
            job_id=job.id,
            submitted_resume_id=submitted_resume_id,
            source_id=resolved_source_id,
            company_snapshot=job.company,
            title_snapshot=job.title,
            recruitment_status="APPLIED",
            submitted_at=submitted_at,
            confirmation_type=confirmation_type,
            updated_at=now,
        )
        session.add(app)
        session.flush()

        session.add(
            ApplicationEvent(
                application_id=app.id,
                event_type="APPLIED_CONFIRMED",
                occurred_at=submitted_at,
                recorded_at=now,
                source="manual_cli",
                event_key=f"manual:{app.id}:applied_confirmed",
                summary=f"Confirmed application for {job.title} @ {job.company}.",
            )
        )
        session.flush()

        return RecordedApplicationResult(
            application_id=app.id,
            job_id=job.id,
            recruitment_status=app.recruitment_status,
            submitted_resume_id=app.submitted_resume_id,
            warnings=warnings,
        )


@dataclass(slots=True)
class ApplicationFlags:
    """Computed follow-up and inactivity indicators for an application."""

    follow_up_due: bool
    likely_inactive: bool
    days_since_activity: int


@dataclass(slots=True)
class TaskSummary:
    """Serializable summary of a task sorted by deadline."""

    id: int
    application_id: int | None
    task_type: str
    title: str
    due_at: datetime | None
    timezone: str | None
    status: str
    event_id: int | None
    dedup_key: str


def compute_application_flags(
    application: Application,
    *,
    now: datetime | None = None,
    inactivity_days: int = 14,
) -> ApplicationFlags:
    """Compute non-terminal follow-up and inactivity flags from last activity timestamp."""
    eval_now = now or utc_now()
    updated = application.updated_at
    aware_updated = updated if updated.tzinfo is not None else updated.replace(tzinfo=UTC)
    days = max(0, int((eval_now - aware_updated).total_seconds() // 86400))

    if application.recruitment_status in TERMINAL_RECRUITMENT_STATUSES:
        return ApplicationFlags(
            follow_up_due=False, likely_inactive=False, days_since_activity=days
        )

    inactive = days >= inactivity_days
    return ApplicationFlags(
        follow_up_due=inactive,
        likely_inactive=inactive,
        days_since_activity=days,
    )


def add_application_event(
    session_factory: sessionmaker[Session],
    *,
    application_id: int,
    event_type: str,
    summary: str,
    new_status: str | None = None,
    occurred_at: datetime | None = None,
    source: str = "manual",
    source_message_id: str | None = None,
    event_key: str | None = None,
) -> tuple[Application, ApplicationEvent, bool]:
    """Append a recruitment event and optionally update status in one transaction.

    Returns (application, event, created). Duplicate event_keys return created=False.
    """
    if new_status is not None and new_status not in RECRUITMENT_STATUSES:
        raise ValueError(f"Unsupported recruitment status: {new_status!r}")

    now = utc_now()
    resolved_key = event_key or f"{source}:{application_id}:{event_type}:{now.isoformat()}"

    with session_factory.begin() as session:
        app = session.get(Application, application_id)
        if app is None:
            raise LookupError(f"Application #{application_id} not found")

        existing_event = session.scalar(
            select(ApplicationEvent).where(ApplicationEvent.event_key == resolved_key)
        )
        if existing_event is not None:
            session.expunge(app)
            session.expunge(existing_event)
            return app, existing_event, False

        event_row = ApplicationEvent(
            application_id=app.id,
            event_type=event_type,
            occurred_at=occurred_at,
            recorded_at=now,
            source=source,
            source_message_id=source_message_id,
            event_key=resolved_key,
            summary=summary,
        )
        session.add(event_row)
        if new_status is not None:
            app.recruitment_status = new_status
        app.updated_at = now
        session.flush()
        session.expunge(app)
        session.expunge(event_row)
        return app, event_row, True


def create_task(
    session_factory: sessionmaker[Session],
    *,
    application_id: int | None,
    task_type: str,
    title: str,
    due_at: datetime | None = None,
    timezone: str | None = None,
    event_id: int | None = None,
    dedup_key: str,
) -> tuple[Task, bool]:
    """Create a deadline/follow-up task idempotently by dedup_key."""
    with session_factory.begin() as session:
        if application_id is not None and session.get(Application, application_id) is None:
            raise LookupError(f"Application #{application_id} not found")

        existing = session.scalar(select(Task).where(Task.dedup_key == dedup_key))
        if existing is not None:
            session.expunge(existing)
            return existing, False

        row = Task(
            application_id=application_id,
            task_type=task_type,
            title=title,
            due_at=due_at,
            timezone=timezone,
            status="OPEN",
            event_id=event_id,
            dedup_key=dedup_key,
            created_at=utc_now(),
        )
        session.add(row)
        session.flush()
        session.expunge(row)
        return row, True


def update_task_status(
    session_factory: sessionmaker[Session],
    task_id: int,
    status: TaskStatus,
) -> Task:
    """Update a task's status (OPEN, DONE, DISMISSED)."""
    with session_factory.begin() as session:
        task = session.get(Task, task_id)
        if task is None:
            raise LookupError(f"Task #{task_id} not found")
        task.status = status
        session.flush()
        session.expunge(task)
        return task


def list_tasks_sorted(
    session_factory: sessionmaker[Session],
    *,
    open_only: bool = True,
) -> list[TaskSummary]:
    """List tasks sorted with earliest due_at deadlines first and undated tasks last."""
    with session_factory() as session:
        stmt = select(Task)
        if open_only:
            stmt = stmt.where(Task.status == "OPEN")
        stmt = stmt.order_by(
            case((Task.due_at.is_(None), 1), else_=0),
            Task.due_at.asc(),
            Task.id.asc(),
        )
        rows = session.scalars(stmt).all()
        return [
            TaskSummary(
                id=row.id,
                application_id=row.application_id,
                task_type=row.task_type,
                title=row.title,
                due_at=row.due_at,
                timezone=row.timezone,
                status=row.status,
                event_id=row.event_id,
                dedup_key=row.dedup_key,
            )
            for row in rows
        ]
