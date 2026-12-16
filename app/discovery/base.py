"""Shared helpers for bounded HTTP fetching, HTML normalization, and adapter contracts."""

from __future__ import annotations

import hashlib
import html
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx
from bs4 import BeautifulSoup

from app.schemas import AdapterCapabilities, FetchResult, RemoteType, TargetConfig

DEFAULT_TIMEOUT_SECONDS = 15.0
DEFAULT_MAX_RESPONSE_BYTES = 5 * 1024 * 1024
DEFAULT_MAX_RETRIES = 2
USER_AGENT = "hitl-job-engine/0.1 (local-first; read-only)"


class SourceAdapter(Protocol):
    """Minimal adapter interface for public ATS job feed sources."""

    capabilities: AdapterCapabilities

    def fetch_jobs(
        self,
        target: TargetConfig,
        client: httpx.Client | None = None,
    ) -> FetchResult:
        """Fetch and normalize postings for a single target without DB writes."""
        ...


def clean_html_to_text(raw_content: str | None) -> str:
    """Convert raw or entity-escaped HTML into normalized plain text."""
    if not raw_content:
        return ""
    unescaped = html.unescape(raw_content)
    soup = BeautifulSoup(unescaped, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    non_empty = [line for line in lines if line]
    return "\n".join(non_empty)


def compute_jd_hash(jd_text: str) -> str:
    """Compute stable SHA-256 hash of normalized job description text."""
    normalized = re.sub(r"\s+", " ", jd_text.strip().lower())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def parse_iso_datetime(raw_value: object) -> datetime | None:
    """Parse an ISO-8601 timestamp or Unix millisecond/second value into UTC datetime."""
    if raw_value is None:
        return None
    if isinstance(raw_value, (int, float)):
        seconds = float(raw_value) / 1000.0 if raw_value > 1e11 else float(raw_value)
        return datetime.fromtimestamp(seconds, tz=UTC)
    if not isinstance(raw_value, str):
        return None
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def infer_remote_type(location: str | None, text: str = "") -> RemoteType:
    """Heuristically classify remote/hybrid/onsite without fabricating certainty."""
    combined = f"{location or ''} {text[:1000]}".lower()
    if re.search(r"\bhybrid\b", combined):
        return "hybrid"
    if re.search(r"\bremote\b|\bwork from home\b|\bwfh\b", combined):
        return "remote"
    if re.search(r"\bon-?site\b|\bin-?office\b", combined):
        return "onsite"
    return "unknown"


def fetch_json_bounded(
    url: str,
    *,
    client: httpx.Client | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
    max_retries: int = DEFAULT_MAX_RETRIES,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[Any | None, int | None, str | None]:
    """Fetch JSON over HTTPS with size bounds, timeouts, and limited 429/5xx retries."""
    owns_client = client is None
    active_client = (
        httpx.Client(
            timeout=timeout_seconds,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )
        if client is None
        else client
    )

    try:
        last_status: int | None = None
        last_error: str | None = None

        for attempt in range(max_retries + 1):
            try:
                response = active_client.get(url)
            except httpx.TimeoutException:
                last_error = "Request timed out"
                if attempt < max_retries:
                    sleep_fn(0.5 * (2**attempt))
                    continue
                return None, None, last_error
            except httpx.HTTPError as exc:
                return None, None, f"HTTP transport error: {type(exc).__name__}"

            last_status = response.status_code

            if response.status_code in {401, 403, 404}:
                return None, last_status, f"HTTP {last_status} access/missing resource"

            if response.status_code == 429 or 500 <= response.status_code < 600:
                last_error = f"HTTP {last_status} transient error"
                if attempt < max_retries:
                    sleep_fn(0.5 * (2**attempt))
                    continue
                return None, last_status, last_error

            if response.status_code != 200:
                return None, last_status, f"Unexpected HTTP status {last_status}"

            raw_bytes = response.content
            if len(raw_bytes) > max_bytes:
                return None, last_status, f"Response exceeded max size ({max_bytes} bytes)"

            try:
                payload = response.json()
            except ValueError:
                return None, last_status, "Invalid JSON payload"

            return payload, last_status, None

        return None, last_status, last_error or "Unknown fetch failure"
    finally:
        if owns_client:
            active_client.close()
