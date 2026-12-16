"""Greenhouse public job board adapter."""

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
from app.schemas import AdapterCapabilities, FetchResult, NormalizedJob, TargetConfig

GREENHOUSE_CAPABILITIES = AdapterCapabilities(
    list_board=True,
    search_query=False,
    get_description=True,
)


def greenhouse_board_url(board: str) -> str:
    """Return the official Greenhouse public job-board JSON URL for a board slug."""
    return f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"


def parse_greenhouse_payload(
    payload: Any,
    target: TargetConfig,
    observed_at: datetime | None = None,
) -> list[NormalizedJob]:
    """Map a Greenhouse JSON board response into NormalizedJob records."""
    if not isinstance(payload, dict):
        raise ValueError("Greenhouse payload must be a JSON object")
    raw_jobs = payload.get("jobs")
    if not isinstance(raw_jobs, list):
        raise ValueError("Greenhouse payload missing 'jobs' list")

    now = observed_at or datetime.now(UTC)
    normalized: list[NormalizedJob] = []

    for item in raw_jobs:
        if not isinstance(item, dict):
            continue
        raw_id = item.get("id")
        title = str(item.get("title") or "").strip()
        source_url = str(item.get("absolute_url") or "").strip()
        if raw_id is None or not title or not source_url:
            continue

        location_obj = item.get("location")
        location_name: str | None = None
        if isinstance(location_obj, dict):
            loc = str(location_obj.get("name") or "").strip()
            location_name = loc or None

        jd_text = clean_html_to_text(item.get("content"))
        req_id_raw = item.get("requisition_id")
        req_id = str(req_id_raw).strip() if req_id_raw is not None else None
        if req_id == "":
            req_id = None

        posted_at = parse_iso_datetime(item.get("first_published") or item.get("updated_at"))
        normalized.append(
            NormalizedJob(
                provider="greenhouse",
                board_id=target.board,
                external_id=str(raw_id),
                source_url=source_url,
                canonical_url=source_url,
                requisition_id=req_id,
                company=target.company,
                title=title,
                location=location_name,
                jd_text=jd_text,
                jd_hash=compute_jd_hash(jd_text or title),
                posted_at=posted_at,
                observed_at=now,
                remote_type=infer_remote_type(location_name, jd_text),
            )
        )

    return normalized


def fetch_greenhouse_jobs(
    target: TargetConfig,
    client: httpx.Client | None = None,
    *,
    sleep_fn: Callable[[float], None] | None = None,
) -> FetchResult:
    """Fetch and parse jobs from a Greenhouse board without writing to SQLite."""
    url = greenhouse_board_url(target.board)
    kwargs: dict[str, Any] = {"client": client}
    if sleep_fn is not None:
        kwargs["sleep_fn"] = sleep_fn

    payload, status_code, error = fetch_json_bounded(url, **kwargs)
    if error is not None:
        return FetchResult(
            provider="greenhouse",
            board_id=target.board,
            capabilities=GREENHOUSE_CAPABILITIES,
            jobs=[],
            complete=False,
            status_code=status_code,
            error=error,
        )

    try:
        jobs = parse_greenhouse_payload(payload, target)
    except ValueError as exc:
        return FetchResult(
            provider="greenhouse",
            board_id=target.board,
            capabilities=GREENHOUSE_CAPABILITIES,
            jobs=[],
            complete=False,
            status_code=status_code,
            error=str(exc),
        )

    return FetchResult(
        provider="greenhouse",
        board_id=target.board,
        capabilities=GREENHOUSE_CAPABILITIES,
        jobs=jobs,
        complete=True,
        status_code=status_code,
    )
