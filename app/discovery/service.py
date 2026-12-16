"""Discovery orchestration, manual import persistence, and job listing queries."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.discovery.ashby import ASHBY_CAPABILITIES, fetch_ashby_jobs
from app.discovery.dedup import UpsertSummary, apply_fetch_result, upsert_normalized_job
from app.discovery.greenhouse import GREENHOUSE_CAPABILITIES, fetch_greenhouse_jobs
from app.discovery.lever import LEVER_CAPABILITIES, fetch_lever_jobs
from app.discovery.manual import MANUAL_CAPABILITIES, build_pasted_jd_job, import_job_from_url
from app.models import Job, RelevanceResult
from app.schemas import (
    AdapterCapabilities,
    FetchResult,
    ProviderName,
    TargetConfig,
    TargetsFileConfig,
)
from app.settings import AppSettings

_ADAPTER_CAPABILITIES: dict[ProviderName, AdapterCapabilities] = {
    "greenhouse": GREENHOUSE_CAPABILITIES,
    "lever": LEVER_CAPABILITIES,
    "ashby": ASHBY_CAPABILITIES,
    "manual": MANUAL_CAPABILITIES,
}


def get_adapter_capabilities(provider: ProviderName) -> AdapterCapabilities:
    """Return declared retrieval capabilities for a configured source provider."""
    return _ADAPTER_CAPABILITIES[provider]


@dataclass(slots=True)
class TargetRunOutcome:
    """Outcome for one target board during a discovery run."""

    provider: str
    board: str
    company: str
    complete: bool
    fetched_count: int
    capabilities: AdapterCapabilities | None = None
    inserted_jobs: int = 0
    updated_jobs: int = 0
    attached_sources: int = 0
    closed_jobs: int = 0
    error: str | None = None


@dataclass(slots=True)
class DiscoveryRunReport:
    """Aggregated summary across all enabled targets in a discovery run."""

    targets_processed: int = 0
    dry_run: bool = False
    board_only_coverage: bool = True
    outcomes: list[TargetRunOutcome] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


@dataclass(slots=True)
class JobSummary:
    """Read-only summary row returned by job listing queries."""

    id: int
    company: str
    title: str
    location: str | None
    remote_type: str
    triage_status: str
    active: bool
    possible_duplicate_of_id: int | None
    canonical_url: str | None
    relevance: str | None = None


def load_targets_config(targets_path: Path) -> TargetsFileConfig:
    """Load and validate targets YAML configuration."""
    if not targets_path.is_file():
        raise FileNotFoundError(f"Targets config file not found: {targets_path}")
    raw = yaml.safe_load(targets_path.read_text(encoding="utf-8"))
    if raw is None:
        return TargetsFileConfig(targets=[])
    return TargetsFileConfig.model_validate(raw)


def _fetch_target(
    target: TargetConfig,
    client: httpx.Client | None,
    sleep_fn: Callable[[float], None] | None,
) -> FetchResult:
    if target.provider == "greenhouse":
        return fetch_greenhouse_jobs(target, client=client, sleep_fn=sleep_fn)
    if target.provider == "lever":
        return fetch_lever_jobs(target, client=client, sleep_fn=sleep_fn)
    if target.provider == "ashby":
        return fetch_ashby_jobs(target, client=client, sleep_fn=sleep_fn)
    raise ValueError(f"Unsupported target provider: {target.provider}")


def run_discovery(
    settings: AppSettings,
    session_factory: sessionmaker[Session],
    *,
    targets_path: Path | None = None,
    client: httpx.Client | None = None,
    dry_run: bool = False,
    sleep_fn: Callable[[float], None] | None = None,
) -> DiscoveryRunReport:
    """Fetch all enabled ATS targets and persist normalized results safely."""
    resolved_targets = targets_path or settings.targets_path
    if resolved_targets is None:
        raise ValueError("targets_path is not configured")

    config = load_targets_config(resolved_targets)
    enabled_targets = [target for target in config.targets if target.enabled]
    has_query_connector = any(
        get_adapter_capabilities(target.provider).search_query for target in enabled_targets
    )
    report = DiscoveryRunReport(
        targets_processed=len(enabled_targets),
        dry_run=dry_run,
        board_only_coverage=not has_query_connector,
    )

    for index, target in enumerate(enabled_targets):
        if index > 0 and sleep_fn is not None:
            sleep_fn(0.25)

        fetch_res = _fetch_target(target, client=client, sleep_fn=sleep_fn)
        outcome = TargetRunOutcome(
            provider=target.provider,
            board=target.board,
            company=target.company,
            complete=fetch_res.complete,
            fetched_count=len(fetch_res.jobs),
            capabilities=fetch_res.capabilities,
            error=fetch_res.error,
        )

        if not fetch_res.complete:
            report.errors.append(
                f"{target.provider}/{target.board}: {fetch_res.error or 'incomplete fetch'}"
            )
            report.outcomes.append(outcome)
            continue

        if not dry_run:
            with session_factory.begin() as session:
                upsert_summary = apply_fetch_result(session, fetch_res)
                outcome.inserted_jobs = upsert_summary.inserted_jobs
                outcome.updated_jobs = upsert_summary.updated_jobs
                outcome.attached_sources = upsert_summary.attached_sources
                outcome.closed_jobs = upsert_summary.closed_jobs

        report.outcomes.append(outcome)

    return report


def import_manual_job(
    session_factory: sessionmaker[Session],
    *,
    company: str,
    title: str | None = None,
    url: str | None = None,
    jd_text: str | None = None,
    location: str | None = None,
    client: httpx.Client | None = None,
    resolver: Callable[[str], list[str]] | None = None,
) -> JobSummary:
    """Import a job from a validated public HTTPS URL or pasted JD text."""
    if jd_text:
        if not title:
            raise ValueError("title is required when importing pasted JD text")
        kwargs: dict[str, object] = {
            "company": company,
            "title": title,
            "jd_text": jd_text,
            "location": location,
            "source_url": url,
        }
        if resolver is not None:
            kwargs["resolver"] = resolver
        normalized = build_pasted_jd_job(**kwargs)  # type: ignore[arg-type]
    elif url:
        url_kwargs: dict[str, object] = {
            "company": company,
            "title": title,
            "location": location,
            "client": client,
        }
        if resolver is not None:
            url_kwargs["resolver"] = resolver
        normalized = import_job_from_url(url, **url_kwargs)  # type: ignore[arg-type]
    else:
        raise ValueError("Provide either url or jd_text for manual import")

    with session_factory.begin() as session:
        summary = UpsertSummary()
        job = upsert_normalized_job(session, normalized, summary)
        session.flush()
        return JobSummary(
            id=job.id,
            company=job.company,
            title=job.title,
            location=job.location,
            remote_type=job.remote_type,
            triage_status=job.triage_status,
            active=job.active,
            possible_duplicate_of_id=job.possible_duplicate_of_id,
            canonical_url=job.canonical_url,
        )


def list_jobs(
    session_factory: sessionmaker[Session],
    *,
    active_only: bool = True,
    triage_status: str | None = None,
    relevance: str | None = None,
    limit: int = 50,
) -> list[JobSummary]:
    """Query persisted jobs ordered by most recently observed."""
    with session_factory() as session:
        stmt = select(Job)
        if active_only:
            stmt = stmt.where(Job.active.is_(True))
        if triage_status is not None:
            stmt = stmt.where(Job.triage_status == triage_status)
        stmt = stmt.order_by(Job.last_seen_at.desc(), Job.id.desc())
        rows = session.scalars(stmt).all()

        rel_by_job: dict[int, str] = {}
        for rel_row in session.scalars(
            select(RelevanceResult).order_by(
                RelevanceResult.created_at.desc(), RelevanceResult.id.desc()
            )
        ).all():
            if rel_row.job_id not in rel_by_job:
                rel_by_job[rel_row.job_id] = rel_row.relevance

        summaries: list[JobSummary] = []
        for row in rows:
            row_rel = rel_by_job.get(row.id, "not_screened")
            if relevance is not None and row_rel != relevance:
                continue
            summaries.append(
                JobSummary(
                    id=row.id,
                    company=row.company,
                    title=row.title,
                    location=row.location,
                    remote_type=row.remote_type,
                    triage_status=row.triage_status,
                    active=row.active,
                    possible_duplicate_of_id=row.possible_duplicate_of_id,
                    canonical_url=row.canonical_url,
                    relevance=row_rel,
                )
            )
            if len(summaries) >= limit:
                break
        return summaries
