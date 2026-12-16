"""Lever public job board adapter."""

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

LEVER_CAPABILITIES = AdapterCapabilities(
    list_board=True,
    search_query=False,
    get_description=True,
)


def lever_board_url(board: str) -> str:
    """Return the official Lever public postings JSON URL for a board slug."""
    return f"https://api.lever.co/v0/postings/{board}?mode=json"


def _lever_remote_type(raw_workplace: object, location: str | None, jd_text: str) -> RemoteType:
    if isinstance(raw_workplace, str):
        lowered = raw_workplace.strip().lower()
        if lowered in {"remote", "hybrid", "onsite"}:
            return lowered  # type: ignore[return-value]
        if lowered == "on-site":
            return "onsite"
    return infer_remote_type(location, jd_text)


def parse_lever_payload(
    payload: Any,
    target: TargetConfig,
    observed_at: datetime | None = None,
) -> list[NormalizedJob]:
    """Map a Lever JSON postings list into NormalizedJob records."""
    if not isinstance(payload, list):
        raise ValueError("Lever payload must be a JSON list")

    now = observed_at or datetime.now(UTC)
    normalized: list[NormalizedJob] = []

    for item in payload:
        if not isinstance(item, dict):
            continue
        raw_id = item.get("id")
        title = str(item.get("text") or "").strip()
        source_url = str(item.get("hostedUrl") or item.get("applyUrl") or "").strip()
        if raw_id is None or not title or not source_url:
            continue

        categories = item.get("categories")
        location_name: str | None = None
        if isinstance(categories, dict):
            loc = str(categories.get("location") or "").strip()
            location_name = loc or None

        parts: list[str] = []
        plain_desc = str(item.get("descriptionPlain") or "").strip()
        if plain_desc:
            parts.append(plain_desc)
        elif item.get("description"):
            parts.append(clean_html_to_text(str(item.get("description"))))

        lists = item.get("lists")
        if isinstance(lists, list):
            for section in lists:
                if not isinstance(section, dict):
                    continue
                sec_title = str(section.get("text") or "").strip()
                sec_content = clean_html_to_text(section.get("content"))
                if sec_title and sec_content:
                    parts.append(f"{sec_title}\n{sec_content}")
                elif sec_content:
                    parts.append(sec_content)

        jd_text = "\n\n".join(part for part in parts if part)
        canonical_url = str(item.get("applyUrl") or source_url).strip() or source_url
        posted_at = parse_iso_datetime(item.get("createdAt"))

        normalized.append(
            NormalizedJob(
                provider="lever",
                board_id=target.board,
                external_id=str(raw_id),
                source_url=source_url,
                canonical_url=canonical_url,
                company=target.company,
                title=title,
                location=location_name,
                jd_text=jd_text,
                jd_hash=compute_jd_hash(jd_text or title),
                posted_at=posted_at,
                observed_at=now,
                remote_type=_lever_remote_type(item.get("workplaceType"), location_name, jd_text),
            )
        )

    return normalized


def fetch_lever_jobs(
    target: TargetConfig,
    client: httpx.Client | None = None,
    *,
    sleep_fn: Callable[[float], None] | None = None,
) -> FetchResult:
    """Fetch and parse postings from a Lever board without writing to SQLite."""
    url = lever_board_url(target.board)
    kwargs: dict[str, Any] = {"client": client}
    if sleep_fn is not None:
        kwargs["sleep_fn"] = sleep_fn

    payload, status_code, error = fetch_json_bounded(url, **kwargs)
    if error is not None:
        return FetchResult(
            provider="lever",
            board_id=target.board,
            capabilities=LEVER_CAPABILITIES,
            jobs=[],
            complete=False,
            status_code=status_code,
            error=error,
        )

    try:
        jobs = parse_lever_payload(payload, target)
    except ValueError as exc:
        return FetchResult(
            provider="lever",
            board_id=target.board,
            capabilities=LEVER_CAPABILITIES,
            jobs=[],
            complete=False,
            status_code=status_code,
            error=str(exc),
        )

    return FetchResult(
        provider="lever",
        board_id=target.board,
        capabilities=LEVER_CAPABILITIES,
        jobs=jobs,
        complete=True,
        status_code=status_code,
    )
