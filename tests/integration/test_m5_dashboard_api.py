"""M5 Gate integration tests for full API workflow without editing Python or YAML."""

from __future__ import annotations

import base64
import csv
import io
import json
import secrets
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.api import create_app
from app.discovery.agent import BrowserDiscoveryReport
from app.discovery.base import compute_jd_hash
from app.discovery.dedup import UpsertSummary, upsert_normalized_job
from app.schemas import NormalizedJob, SourceConfig
from app.settings import AppSettings

REPO_ROOT = Path(__file__).resolve().parents[2]


def _setup_m5(tmp_path: Path, **app_kwargs):
    settings = AppSettings(base_dir=tmp_path)
    settings.ensure_runtime_directories()
    assert settings.db_path is not None
    (settings.config_dir / "scoring.yaml").write_text(
        (REPO_ROOT / "config" / "scoring.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option(
        "sqlalchemy.url", f"sqlite+pysqlite:///{settings.db_path.resolve().as_posix()}"
    )
    command.upgrade(cfg, "head")

    api_token = secrets.token_urlsafe(16)
    csrf_token = secrets.token_urlsafe(16)
    app = create_app(
        settings,
        api_token=api_token,
        csrf_token=csrf_token,
        sync_discovery_for_test=True,
        allow_loopback_discovery_for_tests=True,
        **app_kwargs,
    )
    return settings, app, api_token, csrf_token


def test_m5_end_to_end_sources_profile_discovery_ranking_attach_link_and_export(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(
        "app.discovery.policy.socket.getaddrinfo",
        lambda *_a, **_kw: [(2, 1, 6, "", ("93.184.216.34", 0))],
    )

    def _fake_runner(*, session_factory, source: SourceConfig, **_kwargs) -> BrowserDiscoveryReport:
        with session_factory.begin() as session:
            summary = UpsertSummary()
            jd = (
                "Required:\nPython, PostgreSQL, FastAPI.\n"
                "Responsibilities: build backend APIs.\n"
                "0-1 years experience; Class of 2027."
            )
            upsert_normalized_job(
                session,
                NormalizedJob(
                    provider="browser",
                    board_id=source.id,
                    external_id="job_101",
                    source_url="https://careers.example.com/jobs/101",
                    canonical_url="https://careers.example.com/jobs/101",
                    company="ExampleTech",
                    title="Backend Engineering Intern",
                    location="Bengaluru",
                    jd_text=jd,
                    jd_hash=compute_jd_hash(jd),
                    source_kind=source.kind,
                    direct_job_url="https://careers.example.com/jobs/101",
                    queue_state="ready",
                    link_verification_state="verified",
                ),
                summary,
            )
        return BrowserDiscoveryReport(
            run_id=1,
            source_id=source.id,
            status="completed",
            stop_reason="finished",
            actions_used=3,
            pages_visited=1,
            detail_reads=1,
            llm_calls_used=2,
            jobs_inserted=1,
        )

    settings, app, api_token, csrf_token = _setup_m5(tmp_path, discovery_runner=_fake_runner)
    auth = {"Authorization": f"Bearer {api_token}"}
    headers = {
        **auth,
        "X-CSRF-Token": csrf_token,
        "Origin": "http://127.0.0.1:8000",
    }

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        # 1. Configure discovery source purely via API (writes sources.yaml cleanly)
        save_src = client.post(
            "/api/sources",
            headers=headers,
            json={
                "id": "acme_portal",
                "name": "Acme Careers",
                "kind": "company_portal",
                "priority": 1,
                "start_url": "https://careers.example.com/jobs",
                "allowed_hosts": ["careers.example.com"],
                "access_mode": "browser",
                "access_status": "pending_review",
                "enabled": False,
            },
        )
        assert save_src.status_code == 200
        patch_src = client.patch(
            "/api/sources/acme_portal",
            headers=headers,
            json={"access_status": "approved", "enabled": True},
        )
        assert patch_src.status_code == 200
        assert patch_src.json()["enabled"] is True
        assert settings.sources_path is not None and settings.sources_path.is_file()

        # 2. Import resume via base64 upload (rejects arbitrary server paths) + snapshot
        bad_path = client.post(
            "/api/profile/import",
            headers=headers,
            json={"source_type": "resume", "file_path": "/etc/passwd"},
        )
        assert bad_path.status_code == 422

        resume_b64 = base64.b64encode(
            b"Candidate Private Name\nsecret.person@example.com\n"
            b"Skills: Python, PostgreSQL, FastAPI.\n"
            b"Built REST API Project."
        ).decode("ascii")
        imp = client.post(
            "/api/profile/import",
            headers=headers,
            json={
                "source_type": "resume",
                "label": "backend_v1",
                "file_name": "backend_v1.txt",
                "file_base64": resume_b64,
            },
        )
        assert imp.status_code == 201
        ev_rows = client.get("/api/profile/evidence", headers=auth).json()["evidence"]
        approve_ids = [row["id"] for row in ev_rows if row["verification_status"] == "proposed"]
        assert approve_ids
        rev = client.post(
            "/api/profile/review",
            headers=headers,
            json={"approve_ids": approve_ids},
        )
        assert rev.status_code == 200
        snap = client.post(
            "/api/profile/snapshot",
            headers=headers,
            json={
                "role_families": ["backend"],
                "locations": ["Bengaluru"],
                "max_required_experience_years": 1,
            },
        )
        assert snap.status_code == 200
        assert snap.json()["version_number"] == 1

        # 3. Intake missing-link hiring post + run discovery + verify cancellation endpoint
        post_resp = client.post(
            "/api/intake/post",
            headers=headers,
            json={
                "text": "Hiring Backend Intern at SmallCo in Bengaluru. Python & SQL required.",
                "post_url": "https://www.linkedin.com/posts/smallco-123",
            },
        )
        assert post_resp.status_code == 201
        missing_job_id = post_resp.json()["job_id"]
        assert post_resp.json()["queue_state"] == "needs_link"

        run_resp = client.post("/api/discovery/runs", headers=headers, json={})
        assert run_resp.status_code == 200
        assert run_resp.json()["last_summary"]["jobs_inserted"] == 1

        cancel_resp = client.post("/api/discovery/cancel", headers=headers)
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["cancel_requested"] is True

        # 4. Rank active jobs using DB verified snapshot & inspect full breakdowns
        rank_resp = client.post("/api/rank", headers=headers)
        assert rank_resp.status_code == 200
        assert rank_resp.json()["ranked_count"] == 2

        ready_jobs = client.get("/api/jobs?queue_state=ready", headers=auth).json()
        assert len(ready_jobs) == 1
        assert ready_jobs[0]["company"] == "ExampleTech"
        assert ready_jobs[0]["latest_score"]["fit_lower"] >= 75

        # 5. Attach missing link via UI PATCH /api/jobs/{id} -> upgrades needs_link -> ready
        attach_resp = client.patch(
            f"/api/jobs/{missing_job_id}",
            headers=headers,
            json={"direct_job_url": "https://careers.smallco.example/jobs/intern-9?utm_source=ui"},
        )
        assert attach_resp.status_code == 200
        assert attach_resp.json()["queue_state"] == "ready"
        assert (
            attach_resp.json()["direct_job_url"] == "https://careers.smallco.example/jobs/intern-9"
        )

        # 6. Export CSV & JSON cleanly with zero candidate PII
        csv_resp = client.get("/api/export?format=csv", headers=auth)
        assert csv_resp.status_code == 200
        assert "secret.person@example.com" not in csv_resp.text
        parsed_csv = list(csv.DictReader(io.StringIO(csv_resp.text)))
        assert len(parsed_csv) == 2

        json_resp = client.get("/api/export?format=json&queue_state=ready", headers=auth)
        assert json_resp.status_code == 200
        exported = json.loads(json_resp.text)
        assert len(exported) == 2
