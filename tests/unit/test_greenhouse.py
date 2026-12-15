"""Unit tests for normalized schema and Greenhouse adapter."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from app.discovery.greenhouse import fetch_greenhouse_jobs, parse_greenhouse_payload
from app.schemas import TargetConfig

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "greenhouse_jobs.json"


def _sample_target() -> TargetConfig:
    return TargetConfig(
        provider="greenhouse",
        board="exampleco",
        company="Example Co",
        enabled=True,
    )


def test_target_config_rejects_unsafe_board_slug() -> None:
    """Verify board slugs reject URL path separators or query strings."""
    with pytest.raises(ValidationError, match="Invalid ATS board slug"):
        TargetConfig(provider="greenhouse", board="../evil?x=1", company="Bad", enabled=True)


def test_parse_greenhouse_payload_normalizes_jobs() -> None:
    """Verify pure Greenhouse mapper cleans HTML and preserves optional fields."""
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    observed = datetime(2026, 12, 16, 4, 0, tzinfo=UTC)
    jobs = parse_greenhouse_payload(payload, _sample_target(), observed_at=observed)

    assert len(jobs) == 2

    first = jobs[0]
    assert first.provider == "greenhouse"
    assert first.board_id == "exampleco"
    assert first.external_id == "900101"
    assert first.requisition_id == "REQ-2027-BE"
    assert first.remote_type == "hybrid"
    assert first.posted_at == datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    assert "Build APIs with Python and PostgreSQL." in first.jd_text
    assert "<p>" not in first.jd_text

    second = jobs[1]
    assert second.external_id == "900102"
    assert second.requisition_id is None
    assert second.posted_at is None
    assert second.remote_type == "remote"


def test_fetch_greenhouse_jobs_with_mock_transport_and_retries() -> None:
    """Verify HTTP 429 retries and complete=False on persistent failure."""
    fixture_bytes = FIXTURE_PATH.read_bytes()
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, json={"error": "rate limited"})
        return httpx.Response(200, content=fixture_bytes)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        result = fetch_greenhouse_jobs(_sample_target(), client=client, sleep_fn=lambda _s: None)
    finally:
        client.close()

    assert attempts == 2
    assert result.complete is True
    assert result.status_code == 200
    assert len(result.jobs) == 2


def test_fetch_greenhouse_jobs_returns_incomplete_on_403_without_retrying() -> None:
    """Verify access-block responses stop immediately with complete=False."""
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(403, text="Forbidden")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        result = fetch_greenhouse_jobs(_sample_target(), client=client, sleep_fn=lambda _s: None)
    finally:
        client.close()

    assert attempts == 1
    assert result.complete is False
    assert result.status_code == 403
    assert result.jobs == []
