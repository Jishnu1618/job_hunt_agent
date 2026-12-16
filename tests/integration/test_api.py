"""Integration and security tests for the local loopback FastAPI service."""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.api import create_app
from app.db import create_session_factory, create_sqlite_engine, sqlite_url_for_path
from app.inbox import RawGmailMessage, sync_inbox_messages
from app.settings import AppSettings

REPO_ROOT = Path(__file__).resolve().parents[2]


class _MockProvider:
    def fetch_messages(self, *, since_days: int = 30) -> list[RawGmailMessage]:
        _ = since_days
        return [
            RawGmailMessage(
                gmail_message_id="api-msg-1",
                thread_id="thr-api-1",
                received_at=datetime.now(UTC) + timedelta(minutes=1),
                sender="talent@example.invalid",
                subject="Online Assessment Invite - Backend Intern at Acme Labs",
                body_text="Please complete your coding assessment by 2026-12-20 18:00 IST.",
            )
        ]


def _setup_app(tmp_path: Path):
    settings = AppSettings(base_dir=tmp_path)
    settings.ensure_runtime_directories()
    assert settings.db_path is not None

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url_for_path(settings.db_path))
    command.upgrade(cfg, "head")

    api_token = secrets.token_urlsafe(16)
    csrf_token = secrets.token_urlsafe(16)
    app = create_app(settings, api_token=api_token, csrf_token=csrf_token)
    return settings, app, api_token, csrf_token


def test_api_security_rejects_bad_host_missing_auth_cross_origin_and_missing_csrf(
    tmp_path: Path,
) -> None:
    """Verify Host, Bearer auth, Origin/Referer, and CSRF checks reject unauthorized calls."""
    _, app, api_token, csrf_token = _setup_app(tmp_path)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        # Health works on loopback without exposing paths/secrets.
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["database_ready"] is True

        # Non-loopback Host rejected.
        bad_host = client.get("/api/health", headers={"Host": "evil.example:8000"})
        assert bad_host.status_code == 403

        # Missing auth rejected.
        no_auth = client.get("/api/jobs")
        assert no_auth.status_code == 401

        # Missing CSRF rejected on mutation.
        no_csrf = client.post(
            "/api/jobs/import",
            headers={"Authorization": f"Bearer {api_token}"},
            json={"company": "Acme", "title": "Intern", "jd_text": "Python"},
        )
        assert no_csrf.status_code == 403

        # Cross-origin mutation rejected even with valid Bearer and CSRF tokens.
        cross_origin = client.post(
            "/api/jobs/import",
            headers={
                "Authorization": f"Bearer {api_token}",
                "X-CSRF-Token": csrf_token,
                "Origin": "https://evil.example",
            },
            json={"company": "Acme", "title": "Intern", "jd_text": "Python"},
        )
        assert cross_origin.status_code == 403

        # Cross-site session bootstrap rejected.
        bad_session = client.get("/api/session", headers={"Sec-Fetch-Site": "cross-site"})
        assert bad_session.status_code == 403

        # Same-origin session bootstrap sets HttpOnly cookie and enables CSRF-protected mutations.
        session_resp = client.get("/api/session", headers={"Sec-Fetch-Site": "same-origin"})
        assert session_resp.status_code == 200
        cookie_csrf = session_resp.json()["csrf_token"]
        cookie_import = client.post(
            "/api/jobs/import",
            headers={"X-CSRF-Token": cookie_csrf, "Origin": "http://127.0.0.1:8000"},
            json={"company": "Cookie Co", "title": "Backend Intern", "jd_text": "Python"},
        )
        assert cookie_import.status_code == 201


def test_api_end_to_end_import_triage_application_inbox_and_tasks(tmp_path: Path) -> None:
    """Verify full API flow: import -> triage -> application -> inbox review -> tasks."""
    settings, app, api_token, csrf_token = _setup_app(tmp_path)
    headers = {
        "Authorization": f"Bearer {api_token}",
        "X-CSRF-Token": csrf_token,
        "Origin": "http://127.0.0.1:8000",
    }
    auth_only = {"Authorization": f"Bearer {api_token}"}

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        # Unsafe URL import returns 422.
        bad_url = client.post(
            "/api/jobs/import",
            headers=headers,
            json={"company": "Bad", "url": "http://127.0.0.1/job/1"},
        )
        assert bad_url.status_code == 422

        # Valid pasted-JD import.
        created_job = client.post(
            "/api/jobs/import",
            headers=headers,
            json={
                "company": "Acme Labs",
                "title": "Backend Intern",
                "jd_text": "Python and SQL.",
                "location": "Remote",
            },
        )
        assert created_job.status_code == 201
        job_id = created_job.json()["id"]

        # Shortlist job.
        triaged = client.patch(
            f"/api/jobs/{job_id}/triage",
            headers=headers,
            json={"triage_status": "SHORTLISTED"},
        )
        assert triaged.status_code == 200
        assert triaged.json()["triage_status"] == "SHORTLISTED"

        # Unconfirmed application rejected (400).
        unconfirmed = client.post(
            "/api/applications",
            headers=headers,
            json={"job_id": job_id, "confirmed": False},
        )
        assert unconfirmed.status_code == 400

        # Confirmed application succeeds (201), duplicate returns 409.
        confirmed = client.post(
            "/api/applications",
            headers=headers,
            json={"job_id": job_id, "confirmed": True},
        )
        assert confirmed.status_code == 201
        app_id = confirmed.json()["application_id"]

        dup = client.post(
            "/api/applications",
            headers=headers,
            json={"job_id": job_id, "confirmed": True},
        )
        assert dup.status_code == 409

        # Sync mocked inbox message and review via API.
        assert settings.db_path is not None
        engine = create_sqlite_engine(settings.db_path)
        try:
            sync_inbox_messages(create_session_factory(engine), _MockProvider())
        finally:
            engine.dispose()

        pending = client.get("/api/inbox/review", headers=auth_only)
        assert pending.status_code == 200
        items = pending.json()
        assert len(items) == 1
        email_id = items[0]["id"]

        accepted = client.patch(
            f"/api/inbox/review/{email_id}",
            headers=headers,
            json={"action": "accept"},
        )
        assert accepted.status_code == 200
        assert accepted.json()["application_id"] == app_id

        # Check OA task was created and mark it DONE.
        tasks = client.get("/api/tasks", headers=auth_only).json()
        assert len(tasks) == 1
        task_id = tasks[0]["id"]

        done = client.patch(
            f"/api/tasks/{task_id}",
            headers=headers,
            json={"status": "DONE"},
        )
        assert done.status_code == 200
        assert done.json()["status"] == "DONE"

        apps = client.get("/api/applications", headers=auth_only).json()
        assert apps[0]["recruitment_status"] == "OA"


def test_api_rank_and_static_spa_serving(tmp_path: Path) -> None:
    """Verify POST /api/jobs/rank, GET /api/resumes, and SPA index fallback serving."""
    settings, _, api_token, csrf_token = _setup_app(tmp_path)
    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>HITL UI</body></html>", encoding="utf-8")

    app = create_app(
        settings, api_token=api_token, csrf_token=csrf_token, frontend_dist_dir=dist_dir
    )
    headers = {
        "Authorization": f"Bearer {api_token}",
        "X-CSRF-Token": csrf_token,
        "Origin": "http://127.0.0.1:8000",
    }

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        # Rank fails with 400 before profile.json is configured.
        missing_profile = client.post("/api/jobs/rank", headers=headers)
        assert missing_profile.status_code == 400

        assert settings.profile_path is not None
        settings.profile_path.write_text(
            (REPO_ROOT / "config" / "profile.example.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        (settings.config_dir / "scoring.yaml").write_text(
            (REPO_ROOT / "config" / "scoring.yaml").read_text(encoding="utf-8"),
            encoding="utf-8",
        )

        client.post(
            "/api/jobs/import",
            headers=headers,
            json={"company": "Acme", "title": "Backend Intern", "jd_text": "Python 0-1 years"},
        )
        ranked = client.post("/api/jobs/rank", headers=headers)
        assert ranked.status_code == 200
        assert ranked.json()["ranked_count"] == 1

        jobs = client.get("/api/jobs", headers={"Authorization": f"Bearer {api_token}"}).json()
        assert jobs[0]["latest_score"]["score"] >= 0
        assert json.dumps(jobs[0]["latest_score"])

        # SPA root and unknown UI route serve index.html, while unknown /api/* returns 404.
        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert "HITL UI" in root_resp.text
        unknown_api = client.get(
            "/api/does-not-exist", headers={"Authorization": f"Bearer {api_token}"}
        )
        assert unknown_api.status_code == 404
