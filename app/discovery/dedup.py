"""Job deduplication, upsert persistence, and safe source closure."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Job, JobSource
from app.schemas import FetchResult, NormalizedJob

_TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass(slots=True)
class UpsertSummary:
    """Counts recorded while persisting a source fetch result."""

    inserted_jobs: int = 0
    updated_jobs: int = 0
    attached_sources: int = 0
    flagged_possible_duplicates: int = 0
    closed_sources: int = 0
    closed_jobs: int = 0


def _normalize_text(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(_TOKEN_RE.findall(value.lower()))


def _title_tokens(title: str) -> set[str]:
    return set(_TOKEN_RE.findall(title.lower()))


def _token_jaccard(left: str, right: str) -> float:
    tokens_a = _title_tokens(left)
    tokens_b = _title_tokens(right)
    if not tokens_a or not tokens_b:
        return 0.0
    return len(tokens_a & tokens_b) / len(tokens_a | tokens_b)


def _manual_key_for(job: NormalizedJob) -> str | None:
    if job.provider != "manual":
        return None
    raw = (
        f"{job.source_url}|{job.company.strip().lower()}|{job.title.strip().lower()}|{job.jd_hash}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _find_possible_duplicate(session: Session, candidate: NormalizedJob) -> int | None:
    """Find an existing active job that looks like an uncertain duplicate for human review."""
    norm_company = _normalize_text(candidate.company)
    if not norm_company:
        return None

    existing_jobs = session.scalars(select(Job).where(Job.active.is_(True))).all()
    for existing in existing_jobs:
        if _normalize_text(existing.company) != norm_company:
            continue
        if _token_jaccard(existing.title, candidate.title) < 0.75:
            continue
        loc_a = _normalize_text(existing.location)
        loc_b = _normalize_text(candidate.location)
        if loc_a and loc_b and loc_a != loc_b and loc_a not in loc_b and loc_b not in loc_a:
            continue
        return existing.id
    return None


def _update_job_fields(
    job: Job, incoming: NormalizedJob, *, prefer_richer_jd: bool = False
) -> None:
    job.company = incoming.company
    job.title = incoming.title
    if incoming.location:
        job.location = incoming.location
    if incoming.canonical_url:
        job.canonical_url = incoming.canonical_url
    if incoming.direct_job_url and not job.direct_job_url:
        job.direct_job_url = incoming.direct_job_url
        if job.queue_state == "needs_link" and len(job.jd_text.strip()) >= 40:
            job.queue_state = "ready"
    if incoming.post_url and not job.post_url:
        job.post_url = incoming.post_url
    if incoming.requisition_id:
        job.requisition_id = incoming.requisition_id
    if incoming.jd_text and incoming.jd_hash != job.jd_hash:
        if not prefer_richer_jd or len(incoming.jd_text.strip()) >= len(job.jd_text.strip()):
            job.jd_text = incoming.jd_text
            job.jd_hash = incoming.jd_hash
    if incoming.posted_at is not None and job.posted_at is None:
        job.posted_at = incoming.posted_at
    job.last_seen_at = incoming.observed_at
    if incoming.remote_type != "unknown" or job.remote_type == "unknown":
        job.remote_type = incoming.remote_type
    if incoming.salary_text is not None:
        job.salary_text = incoming.salary_text
    if incoming.sponsorship is not None:
        job.sponsorship = incoming.sponsorship
    if job.link_verification_state in {"missing", "unverified"} and (
        incoming.link_verification_state == "verified"
    ):
        job.link_verification_state = "verified"
    job.active = True


def _find_trusted_cross_source_job(session: Session, incoming: NormalizedJob) -> Job | None:
    """Match an existing job only on verified canonical URL or company-scoped requisition ID."""
    if incoming.canonical_url:
        by_url = session.scalar(select(Job).where(Job.canonical_url == incoming.canonical_url))
        if by_url is not None:
            return by_url

    if incoming.requisition_id:
        norm_company = _normalize_text(incoming.company)
        candidates = session.scalars(
            select(Job).where(Job.requisition_id == incoming.requisition_id)
        ).all()
        for candidate in candidates:
            if _normalize_text(candidate.company) == norm_company:
                return candidate
    return None


def upsert_normalized_job(session: Session, incoming: NormalizedJob, summary: UpsertSummary) -> Job:
    """Insert or update one normalized job with exact, cross-source, and review dedup."""
    manual_key = _manual_key_for(incoming)

    existing_source: JobSource | None = None
    if incoming.external_id is not None:
        existing_source = session.scalar(
            select(JobSource).where(
                JobSource.provider == incoming.provider,
                JobSource.board_id == incoming.board_id,
                JobSource.external_id == incoming.external_id,
            )
        )
    elif manual_key is not None:
        existing_source = session.scalar(
            select(JobSource).where(
                JobSource.provider == "manual",
                JobSource.manual_import_key == manual_key,
            )
        )

    if existing_source is not None:
        existing_source.source_url = incoming.source_url
        existing_source.observed_at = incoming.observed_at
        existing_source.active = True
        job = existing_source.job
        _update_job_fields(job, incoming)
        summary.updated_jobs += 1
        return job

    cross_job = _find_trusted_cross_source_job(session, incoming)
    if cross_job is not None:
        _update_job_fields(cross_job, incoming, prefer_richer_jd=True)
        session.add(
            JobSource(
                job_id=cross_job.id,
                provider=incoming.provider,
                board_id=incoming.board_id,
                external_id=incoming.external_id,
                manual_import_key=manual_key,
                source_url=incoming.source_url,
                observed_at=incoming.observed_at,
                active=True,
            )
        )
        summary.attached_sources += 1
        session.flush()
        return cross_job

    possible_dup_id = _find_possible_duplicate(session, incoming)
    direct_url = incoming.direct_job_url or incoming.canonical_url
    new_job = Job(
        company=incoming.company,
        title=incoming.title,
        location=incoming.location,
        canonical_url=incoming.canonical_url,
        requisition_id=incoming.requisition_id,
        jd_text=incoming.jd_text,
        jd_hash=incoming.jd_hash,
        posted_at=incoming.posted_at,
        first_seen_at=incoming.observed_at,
        last_seen_at=incoming.observed_at,
        active=True,
        triage_status="NEW",
        remote_type=incoming.remote_type,
        salary_text=incoming.salary_text,
        sponsorship=incoming.sponsorship,
        possible_duplicate_of_id=possible_dup_id,
        queue_state=incoming.queue_state,
        direct_job_url=direct_url,
        post_url=incoming.post_url,
        link_verification_state=incoming.link_verification_state,
        missing_fields_json=json.dumps(incoming.missing_fields, ensure_ascii=True),
        source_kind=incoming.source_kind,
    )
    session.add(new_job)
    session.flush()
    session.add(
        JobSource(
            job_id=new_job.id,
            provider=incoming.provider,
            board_id=incoming.board_id,
            external_id=incoming.external_id,
            manual_import_key=manual_key,
            source_url=incoming.source_url,
            observed_at=incoming.observed_at,
            active=True,
        )
    )
    summary.inserted_jobs += 1
    if possible_dup_id is not None:
        summary.flagged_possible_duplicates += 1
    session.flush()
    return new_job


def apply_fetch_result(session: Session, fetch_result: FetchResult) -> UpsertSummary:
    """Persist a board fetch result and safely close missing postings only on complete fetch."""
    summary = UpsertSummary()

    seen_external_ids: set[str] = set()
    for job in fetch_result.jobs:
        upsert_normalized_job(session, job, summary)
        if job.external_id is not None:
            seen_external_ids.add(job.external_id)

    if not fetch_result.complete:
        return summary

    board_sources = session.scalars(
        select(JobSource).where(
            JobSource.provider == fetch_result.provider,
            JobSource.board_id == fetch_result.board_id,
            JobSource.active.is_(True),
        )
    ).all()

    affected_job_ids: set[int] = set()
    for src in board_sources:
        if src.external_id is not None and src.external_id not in seen_external_ids:
            src.active = False
            summary.closed_sources += 1
            affected_job_ids.add(src.job_id)

    session.flush()
    for job_id in affected_job_ids:
        job = session.get(Job, job_id)
        if job is None:
            continue
        any_active_source = session.scalar(
            select(JobSource.id).where(
                JobSource.job_id == job_id,
                JobSource.active.is_(True),
            )
        )
        if any_active_source is None and job.active:
            job.active = False
            summary.closed_jobs += 1

    session.flush()
    return summary
