"""Unit tests for the Lever public board adapter."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx

from app.discovery.lever import fetch_lever_jobs, parse_lever_payload
from app.schemas import TargetConfig

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "lever_jobs.json"


def _lever_target() -> TargetConfig:
    return TargetConfig(provider="lever", board="exampleco", company="Example Co", enabled=True)


def test_parse_lever_payload_normalizes_fields() -> None:
    """Verify Lever JSON mapping cleans sections, timestamps, and remote type."""
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    observed = datetime(2026, 12, 16, 4, 0, tzinfo=UTC)
    jobs = parse_lever_payload(payload, _lever_target(), observed_at=observed)

    assert len(jobs) == 1
    job = jobs[0]
    assert job.provider == "lever"
    assert job.external_id == "lever-001"
    assert job.location == "Bengaluru, India"
    assert job.remote_type == "hybrid"
    assert "Requirements" in job.jd_text
    assert "PostgreSQL" in job.jd_text
    assert job.posted_at is not None


def test_fetch_lever_jobs_handles_timeout_and_success() -> None:
    """Verify Lever retries on timeout and handles malformed payloads safely."""
    fixture_bytes = FIXTURE_PATH.read_bytes()
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ReadTimeout("timed out")
        return httpx.Response(200, content=fixture_bytes)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        result = fetch_lever_jobs(_lever_target(), client=client, sleep_fn=lambda _s: None)
    finally:
        client.close()

    assert attempts == 2
    assert result.complete is True
    assert len(result.jobs) == 1


def test_fetch_lever_jobs_rejects_invalid_payload_shape() -> None:
    """Verify non-list Lever JSON returns complete=False without raising."""
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"bad": True}))
    )
    try:
        result = fetch_lever_jobs(_lever_target(), client=client, sleep_fn=lambda _s: None)
    finally:
        client.close()

    assert result.complete is False
    assert result.jobs == []
