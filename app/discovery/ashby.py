"""Ashby public job board adapter."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx

from app.discovery.base import (
    clean_html_to_text,
    compute_jd_hash,
    fetch_json_bounded,
    infer_remote_type,
    parse_iso_datetime,
)
from app.schemas import AdapterCapabilities, FetchResult, NormalizedJob, RemoteType, TargetConfig

ASHBY_CAPABILITIES = AdapterCapabilities(
    list_board=True,
    search_query=False,
    get_description=True,
)


def ashby_board_url(board: str) -> str:
    """Return the official Ashby public job-board JSON URL for a board slug."""
    return f"https://api.ashbyhq.com/posting-api/job-board/{board}"


def _ashby_remote_type(item: dict[str, Any], location: str | None, jd_text: str) -> RemoteType:
    workplace = str(item.get("workplaceType") or "").strip().lower()
    if workplace in {"remote", "hybrid", "onsite"}:
        return workplace  # type: ignore[return-value]
    if item.get("isRemote") is True:
        return "remote"
    return infer_remote_type(location, jd_text)


def parse_ashby_payload(
    payload: Any,
    target: TargetConfig,
    observed_at: datetime | None = None,
) -> list[NormalizedJob]:
    """Map an Ashby job-board JSON response into NormalizedJob records."""
    if not isinstance(payload, dict):
        raise ValueError("Ashby payload must be a JSON object")
    raw_jobs = payload.get("jobs")
    if not isinstance(raw_jobs, list):
        raise ValueError("Ashby payload missing 'jobs' list")

    now = observed_at or datetime.now(UTC)
    normalized: list[NormalizedJob] = []

    for item in raw_jobs:
        if not isinstance(item, dict):
            continue
        raw_id = item.get("id")
        title = str(item.get("title") or "").strip()
        source_url = str(item.get("jobUrl") or item.get("applyUrl") or "").strip()
        if raw_id is None or not title or not source_url:
            continue

        location_name = str(item.get("location") or "").strip() or None
        jd_text = str(item.get("descriptionPlain") or "").strip()
        if not jd_text and item.get("descriptionHtml"):
            jd_text = clean_html_to_text(str(item.get("descriptionHtml")))

        salary_raw = item.get("compensationTierSummary")
        salary_text = str(salary_raw).strip() if salary_raw else None
        canonical_url = str(item.get("applyUrl") or source_url).strip() or source_url

        normalized.append(
            NormalizedJob(
                provider="ashby",
                board_id=target.board,
                external_id=str(raw_id),
                source_url=source_url,
                canonical_url=canonical_url,
                company=target.company,
                title=title,
                location=location_name,
                jd_text=jd_text,
                jd_hash=compute_jd_hash(jd_text or title),
                posted_at=parse_iso_datetime(item.get("publishedAt")),
                observed_at=now,
                remote_type=_ashby_remote_type(item, location_name, jd_text),
                salary_text=salary_text,
            )
        )

    return normalized


def fetch_ashby_jobs(
    target: TargetConfig,
    client: httpx.Client | None = None,
    *,
    sleep_fn: Callable[[float], None] | None = None,
) -> FetchResult:
    """Fetch and parse postings from an Ashby board without writing to SQLite."""
    url = ashby_board_url(target.board)
    kwargs: dict[str, Any] = {"client": client}
    if sleep_fn is not None:
        kwargs["sleep_fn"] = sleep_fn

    payload, status_code, error = fetch_json_bounded(url, **kwargs)
    if error is not None:
        return FetchResult(
            provider="ashby",
            board_id=target.board,
            capabilities=ASHBY_CAPABILITIES,
            jobs=[],
            complete=False,
            status_code=status_code,
            error=error,
        )

    try:
        jobs = parse_ashby_payload(payload, target)
    except ValueError as exc:
        return FetchResult(
            provider="ashby",
            board_id=target.board,
            capabilities=ASHBY_CAPABILITIES,
            jobs=[],
            complete=False,
            status_code=status_code,
            error=str(exc),
        )

    return FetchResult(
        provider="ashby",
        board_id=target.board,
        capabilities=ASHBY_CAPABILITIES,
        jobs=jobs,
        complete=True,
        status_code=status_code,
    )
