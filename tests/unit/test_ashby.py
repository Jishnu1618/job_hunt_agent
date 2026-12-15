"""Unit tests for the Ashby public board adapter."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx

from app.discovery.ashby import fetch_ashby_jobs, parse_ashby_payload
from app.schemas import TargetConfig

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "ashby_jobs.json"


def _ashby_target() -> TargetConfig:
    return TargetConfig(provider="ashby", board="exampleco", company="Example Co", enabled=True)


def test_parse_ashby_payload_normalizes_fields() -> None:
    """Verify Ashby JSON mapper parses HTML, salary, remote flag, and timestamps."""
    payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    observed = datetime(2026, 12, 16, 4, 0, tzinfo=UTC)
    jobs = parse_ashby_payload(payload, _ashby_target(), observed_at=observed)

    assert len(jobs) == 1
    job = jobs[0]
    assert job.provider == "ashby"
    assert job.external_id == "ashby-77"
    assert job.remote_type == "remote"
    assert job.salary_text == "INR 12L - 16L"
    assert "Python and SQLite" in job.jd_text
    assert job.posted_at == datetime(2026, 12, 14, 8, 30, tzinfo=UTC)


def test_fetch_ashby_jobs_handles_oversized_response_safely() -> None:
    """Verify oversized response is rejected cleanly with complete=False."""
    fixture_bytes = FIXTURE_PATH.read_bytes()

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=fixture_bytes)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        ok_res = fetch_ashby_jobs(_ashby_target(), client=client, sleep_fn=lambda _s: None)
    finally:
        client.close()

    assert ok_res.complete is True
    assert len(ok_res.jobs) == 1

    def huge_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"{}" * (3 * 1024 * 1024))

    huge_client = httpx.Client(transport=httpx.MockTransport(huge_handler))
    try:
        bad_res = fetch_ashby_jobs(_ashby_target(), client=huge_client, sleep_fn=lambda _s: None)
    finally:
        huge_client.close()

    assert bad_res.complete is False
    assert bad_res.error is not None and "max size" in bad_res.error
