"""Priority-ordered multi-source discovery scheduler with rotation and failure isolation (M3)."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.discovery.agent import BrowserDiscoveryReport, run_browser_discovery
from app.discovery.ashby import fetch_ashby_jobs
from app.discovery.dedup import apply_fetch_result
from app.discovery.greenhouse import fetch_greenhouse_jobs
from app.discovery.intake import intake_bulk_urls, intake_hiring_post, intake_single_url
from app.discovery.lever import fetch_lever_jobs
from app.llm import LLMProvider
from app.models import DiscoveryRun, ManualIntakeItem, utc_now
from app.profile import CandidateProfile
from app.schemas import DiscoveryLimitsConfig, FetchResult, SourceConfig, SourcesFileConfig
from app.settings import AppSettings

_CATEGORY_WEIGHTS = {
    "aggregator": 0.60,
    "company_portal": 0.30,
    "hiring_post": 0.10,
    "ats_feed": 0.10,
}


@dataclass(slots=True)
class ScheduledSourceOutcome:
    """Execution outcome for one source during a multi-source discovery run."""

    source_id: str
    kind: str
    priority: int
    access_mode: str
    status: str
    run_id: int | None = None
    jobs_inserted: int = 0
    jobs_updated: int = 0
    attached_sources: int = 0
    llm_calls_used: int = 0
    stop_reason: str = "completed"


@dataclass(slots=True)
class MultiSourceRunReport:
    """Aggregated summary for an M3 multi-source discovery run."""

    manual_items_processed: int = 0
    sources_attempted: int = 0
    sources_succeeded: int = 0
    sources_failed: int = 0
    total_jobs_inserted: int = 0
    total_jobs_updated: int = 0
    total_sources_attached: int = 0
    llm_calls_used: int = 0
    stopped_reason: str = "completed"
    outcomes: list[ScheduledSourceOutcome] = field(default_factory=list)


def _normalize_dt(value: datetime | None) -> datetime:
    if value is None:
        return datetime(1970, 1, 1, tzinfo=UTC)
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def select_scheduled_sources(
    session: Session, sources_cfg: SourcesFileConfig
) -> list[SourceConfig]:
    """Return enabled approved sources ordered by priority and least-recently-run rotation."""
    approved = [
        src
        for src in sources_cfg.sources
        if src.enabled and src.access_status == "approved" and src.access_mode in {"browser", "api"}
    ]
    if not approved:
        return []

    rows = session.execute(
        select(DiscoveryRun.source_id, func.max(DiscoveryRun.started_at)).group_by(
            DiscoveryRun.source_id
        )
    ).all()
    last_run_by_id = {source_id: _normalize_dt(started_at) for source_id, started_at in rows}

    return sorted(
        approved,
        key=lambda src: (
            src.priority,
            last_run_by_id.get(src.id, datetime(1970, 1, 1, tzinfo=UTC)),
            src.id,
        ),
    )


def compute_category_budgets(
    sources: list[SourceConfig],
    limits: DiscoveryLimitsConfig,
) -> dict[str, int]:
    """Allocate total_run_seconds across present source categories, redistributing unused share."""
    active_kinds = {src.kind for src in sources}
    if not active_kinds:
        return {}

    total_weight = sum(_CATEGORY_WEIGHTS.get(kind, 0.10) for kind in active_kinds)
    if total_weight <= 0:
        equal = max(1, limits.total_run_seconds // len(active_kinds))
        return {kind: equal for kind in active_kinds}

    allocated: dict[str, int] = {}
    for kind in active_kinds:
        share = _CATEGORY_WEIGHTS.get(kind, 0.10) / total_weight
        allocated[kind] = max(1, int(limits.total_run_seconds * share))
    return allocated


def _process_pending_manual_intake(
    session_factory: sessionmaker[Session],
    *,
    provider: LLMProvider | None,
    allow_loopback_for_tests: bool,
) -> int:
    processed = 0
    with session_factory.begin() as session:
        pending_items = session.scalars(
            select(ManualIntakeItem)
            .where(ManualIntakeItem.status == "pending")
            .order_by(ManualIntakeItem.created_at.asc(), ManualIntakeItem.id.asc())
        ).all()
        for item in pending_items:
            if item.input_kind == "single_url" and item.source_url:
                res = intake_single_url(
                    session,
                    item.source_url,
                    allow_loopback_for_tests=allow_loopback_for_tests,
                )
                item.status = res.status
                item.detected_category = res.detected_category
                item.job_id = res.job_id
                item.note = res.note
            elif item.input_kind == "bulk_urls" and item.raw_text.strip():
                bulk = intake_bulk_urls(
                    session,
                    item.raw_text,
                    allow_loopback_for_tests=allow_loopback_for_tests,
                )
                item.status = "processed"
                item.note = (
                    f"Processed bulk URLs: {bulk.jobs_created_or_updated} jobs, "
                    f"{bulk.saved_source_reviews} source reviews, "
                    f"{bulk.restricted_count} restricted."
                )
            elif item.input_kind == "hiring_post" and item.raw_text.strip():
                res = intake_hiring_post(
                    session,
                    text=item.raw_text,
                    post_url=item.source_url,
                    provider=provider,
                    allow_loopback_for_tests=allow_loopback_for_tests,
                )
                item.status = res.status
                item.detected_category = res.detected_category
                item.job_id = res.job_id
                item.note = res.note
            else:
                item.status = "needs_review"
                item.note = "Pending item missing URL or text content."
            item.processed_at = utc_now()
            processed += 1
    return processed


def _default_ats_fetcher(source: SourceConfig) -> FetchResult:
    url = source.start_url or ""
    host = (urlparse(url).hostname or "").lower()
    path_parts = [p for p in urlparse(url).path.split("/") if p]
    board_token = path_parts[-1] if path_parts else source.id

    with httpx.Client(timeout=20.0, follow_redirects=False) as client:
        if "greenhouse" in host:
            return fetch_greenhouse_jobs(board_token, client=client)
        if "lever" in host:
            return fetch_lever_jobs(board_token, client=client)
        if "ashby" in host:
            return fetch_ashby_jobs(board_token, client=client)
    raise ValueError(f"Cannot infer ATS API provider for source '{source.id}' ({url})")


def _is_cancelled(settings: AppSettings, cancel_check: Callable[[], bool] | None) -> bool:
    if settings.kill_switch_path is not None and settings.kill_switch_path.is_file():
        return True
    if cancel_check is not None and cancel_check():
        return True
    return False


def reconcile_stale_running_runs(
    session: Session,
    *,
    stale_after_minutes: int = 30,
    force_all: bool = False,
) -> int:
    """Mark abandoned 'running' DiscoveryRun rows as 'interrupted' without deleting jobs."""
    cutoff = utc_now() - timedelta(minutes=max(0, stale_after_minutes))
    stale_rows = session.scalars(select(DiscoveryRun).where(DiscoveryRun.status == "running")).all()
    marked = 0
    for row in stale_rows:
        started = _normalize_dt(row.started_at)
        if force_all or started <= cutoff:
            row.status = "interrupted"
            row.stop_reason = "interrupted_or_stale"
            if row.ended_at is None:
                row.ended_at = utc_now()
            marked += 1
    if marked:
        session.flush()
    return marked


def run_multi_source_discovery(
    *,
    settings: AppSettings,
    session_factory: sessionmaker[Session],
    sources_cfg: SourcesFileConfig,
    profile: CandidateProfile,
    provider: LLMProvider | None = None,
    process_pending_intake: bool = True,
    headless: bool = True,
    allow_loopback_for_tests: bool = False,
    cancel_check: Callable[[], bool] | None = None,
    source_runner: Callable[..., BrowserDiscoveryReport] | None = None,
    ats_fetcher: Callable[[SourceConfig], FetchResult] | None = None,
    clock_fn: Callable[[], float] = time.monotonic,
) -> MultiSourceRunReport:
    """Run manual intake first, then approved sources by priority, isolation, and budgets."""
    report = MultiSourceRunReport()
    start_time = clock_fn()
    limits = sources_cfg.limits

    if _is_cancelled(settings, cancel_check):
        report.stopped_reason = "cancelled"
        return report

    with session_factory.begin() as session:
        reconcile_stale_running_runs(session)

    if process_pending_intake:
        report.manual_items_processed = _process_pending_manual_intake(
            session_factory,
            provider=provider,
            allow_loopback_for_tests=allow_loopback_for_tests,
        )

    with session_factory() as session:
        scheduled = select_scheduled_sources(session, sources_cfg)

    if not scheduled:
        report.stopped_reason = "no_approved_sources"
        return report

    category_time = compute_category_budgets(scheduled, limits)
    active_runner = source_runner or run_browser_discovery
    active_fetcher = ats_fetcher or _default_ats_fetcher

    for source in scheduled:
        if _is_cancelled(settings, cancel_check):
            report.stopped_reason = "cancelled"
            break
        elapsed = clock_fn() - start_time
        if elapsed >= limits.total_run_seconds:
            report.stopped_reason = "total_time_budget_exhausted"
            break
        if report.llm_calls_used >= limits.total_llm_calls and source.access_mode == "browser":
            report.stopped_reason = "total_llm_budget_exhausted"
            break

        remaining_secs = max(10, int(limits.total_run_seconds - elapsed))
        cat_secs = max(10, category_time.get(source.kind, limits.per_source_seconds))
        source_secs = min(limits.per_source_seconds, remaining_secs, cat_secs)
        remaining_llm = max(0, limits.total_llm_calls - report.llm_calls_used)
        source_limits = limits.model_copy(
            update={
                "per_source_seconds": source_secs,
                "per_source_llm_calls": min(limits.per_source_llm_calls, remaining_llm),
            }
        )

        report.sources_attempted += 1
        if source.access_mode == "api":
            with session_factory.begin() as session:
                run_row = DiscoveryRun(
                    source_id=source.id,
                    status="running",
                    started_at=utc_now(),
                )
                session.add(run_row)
                session.flush()
                run_id = run_row.id

            try:
                fetch_result = active_fetcher(source)
                if not fetch_result.complete and fetch_result.error:
                    with session_factory.begin() as session:
                        row = session.get(DiscoveryRun, run_id)
                        if row is not None:
                            row.status = "failed"
                            row.stop_reason = fetch_result.error[:120]
                            row.ended_at = utc_now()
                    report.sources_failed += 1
                    report.outcomes.append(
                        ScheduledSourceOutcome(
                            source_id=source.id,
                            kind=source.kind,
                            priority=source.priority,
                            access_mode="api",
                            status="failed",
                            run_id=run_id,
                            stop_reason=fetch_result.error,
                        )
                    )
                    continue

                with session_factory.begin() as session:
                    summary = apply_fetch_result(session, fetch_result)
                    row = session.get(DiscoveryRun, run_id)
                    if row is not None:
                        row.status = "completed"
                        row.jobs_inserted = summary.inserted_jobs
                        row.stop_reason = "completed"
                        row.ended_at = utc_now()
                report.sources_succeeded += 1
                report.total_jobs_inserted += summary.inserted_jobs
                report.total_jobs_updated += summary.updated_jobs
                report.total_sources_attached += summary.attached_sources
                report.outcomes.append(
                    ScheduledSourceOutcome(
                        source_id=source.id,
                        kind=source.kind,
                        priority=source.priority,
                        access_mode="api",
                        status="completed",
                        run_id=run_id,
                        jobs_inserted=summary.inserted_jobs,
                        jobs_updated=summary.updated_jobs,
                        attached_sources=summary.attached_sources,
                        stop_reason="completed",
                    )
                )
            except Exception as exc:
                with session_factory.begin() as session:
                    row = session.get(DiscoveryRun, run_id)
                    if row is not None:
                        row.status = "failed"
                        row.stop_reason = f"api_error:{type(exc).__name__}"[:120]
                        row.ended_at = utc_now()
                report.sources_failed += 1
                report.outcomes.append(
                    ScheduledSourceOutcome(
                        source_id=source.id,
                        kind=source.kind,
                        priority=source.priority,
                        access_mode="api",
                        status="failed",
                        run_id=run_id,
                        stop_reason=f"api_error:{type(exc).__name__}",
                    )
                )
            continue

        if provider is None and source_runner is None:
            with session_factory.begin() as session:
                run_row = DiscoveryRun(
                    source_id=source.id,
                    status="failed",
                    stop_reason="missing_llm_provider",
                    started_at=utc_now(),
                    ended_at=utc_now(),
                )
                session.add(run_row)
                session.flush()
                err_run_id = run_row.id
            report.sources_failed += 1
            report.outcomes.append(
                ScheduledSourceOutcome(
                    source_id=source.id,
                    kind=source.kind,
                    priority=source.priority,
                    access_mode="browser",
                    status="failed",
                    run_id=err_run_id,
                    stop_reason="missing_llm_provider",
                )
            )
            continue

        try:
            src_report = active_runner(
                settings=settings,
                session_factory=session_factory,
                source=source,
                profile=profile,
                provider=provider,
                limits=source_limits,
                headless=headless,
                allow_loopback_for_tests=allow_loopback_for_tests,
                cancel_check=cancel_check,
                clock_fn=clock_fn,
            )
        except Exception as exc:
            with session_factory.begin() as session:
                fail_row = DiscoveryRun(
                    source_id=source.id,
                    status="failed",
                    stop_reason=f"runner_error:{type(exc).__name__}"[:120],
                    started_at=utc_now(),
                    ended_at=utc_now(),
                )
                session.add(fail_row)
                session.flush()
                fail_run_id = fail_row.id
            report.sources_failed += 1
            report.outcomes.append(
                ScheduledSourceOutcome(
                    source_id=source.id,
                    kind=source.kind,
                    priority=source.priority,
                    access_mode="browser",
                    status="failed",
                    run_id=fail_run_id,
                    stop_reason=f"runner_error:{type(exc).__name__}",
                )
            )
            continue

        report.llm_calls_used += src_report.llm_calls_used
        report.total_jobs_inserted += src_report.jobs_inserted
        report.total_jobs_updated += src_report.jobs_updated
        if src_report.status in {"failed", "stopped"}:
            report.sources_failed += 1
        else:
            report.sources_succeeded += 1

        report.outcomes.append(
            ScheduledSourceOutcome(
                source_id=source.id,
                kind=source.kind,
                priority=source.priority,
                access_mode="browser",
                status=src_report.status,
                run_id=src_report.run_id,
                jobs_inserted=src_report.jobs_inserted,
                jobs_updated=src_report.jobs_updated,
                llm_calls_used=src_report.llm_calls_used,
                stop_reason=src_report.stop_reason,
            )
        )
        if src_report.status == "cancelled":
            report.stopped_reason = "cancelled"
            break

    return report
