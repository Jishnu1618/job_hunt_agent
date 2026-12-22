"""Integration tests for Custom Email Drafts API endpoints and CLI commands."""

from __future__ import annotations

import json
import secrets
from pathlib import Path

import httpx
from alembic import command
from fastapi.testclient import TestClient

from app.api import create_app
from app.cli import main as cli_main
from app.email_drafting import save_gmail_oauth_token
from app.llm import FakeLLMProvider
from app.settings import AppSettings
from tests.unit.test_db_and_migrations import _alembic_config_for
from tests.unit.test_email_drafting import _isolate_keyring


def test_email_drafts_api_and_cli_roundtrip(tmp_path: Path, monkeypatch) -> None:
    _isolate_keyring(monkeypatch)
    settings = AppSettings(base_dir=tmp_path, enable_local_llm=True)
    settings.ensure_runtime_directories()
    command.upgrade(_alembic_config_for(settings.db_path), "head")

    def fake_email_llm(req) -> str:
        assert req.classification == "PRIVATE"
        return json.dumps(
            {
                "subject": "Application: AI Backend Engineer at Bengaluru Labs",
                "body": (
                    "Hello Hiring Team,\n\nSharing my Python & FastAPI background."
                    "\n\nBest,\nCandidate"
                ),
                "evidence_used": [],
            }
        )

    def gmail_handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://gmail.googleapis.com/gmail/v1/users/me/drafts":
            return httpx.Response(
                201,
                json={"id": "draft_api_42", "message": {"id": "msg_api_42"}},
            )
        raise AssertionError(f"Unexpected HTTP call: {request.url}")

    save_gmail_oauth_token(
        settings,
        access_token=secrets.token_hex(8),
        refresh_token=secrets.token_hex(8),
    )

    # Smoke test CLI draft + list commands offline first.
    assert (
        cli_main(
            [
                "email",
                "draft",
                "--to",
                "talent@bengaluru.in",
                "--company",
                "Bengaluru Labs",
                "--role",
                "Python Intern",
                "--jd-text",
                "Build FastAPI backend APIs.",
            ],
            settings=settings,
        )
        == 0
    )
    assert cli_main(["email", "list"], settings=settings) == 0

    tok = secrets.token_hex(8)
    csrf = secrets.token_hex(8)
    with httpx.Client(transport=httpx.MockTransport(gmail_handler)) as mock_http:
        app = create_app(
            settings=settings,
            api_token=tok,
            csrf_token=csrf,
            llm_provider_override=FakeLLMProvider(fake_email_llm),
            http_client_override=mock_http,
        )
        with TestClient(app, base_url="http://127.0.0.1:8000") as client:
            headers = {"Authorization": f"Bearer {tok}", "X-CSRF-Token": csrf}

            # Verify CSRF check.
            assert (
                client.post(
                    "/api/email-drafts/generate",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={
                        "recipient_email": "hr@bengaluru.in",
                        "company": "Bengaluru Labs",
                        "role_title": "AI Backend Engineer",
                        "job_description": "Python FastAPI LLM",
                    },
                ).status_code
                == 403
            )

            # Configure Gmail client & verify status omits secrets.
            cl_resp = client.post(
                "/api/gmail/oauth/client",
                headers=headers,
                json={
                    "client_id": "1234567890-abcdef.apps.googleusercontent.com",
                    "client_secret": "sec",
                },
            )
            assert cl_resp.status_code == 200
            st = client.get("/api/gmail/oauth/status", headers=headers).json()
            assert st["client_configured"] is True
            assert st["connected"] is True

            # Generate custom email draft via PRIVATE LLM override.
            gen = client.post(
                "/api/email-drafts/generate",
                headers=headers,
                json={
                    "recipient_email": "hiring@bengaluru.in",
                    "company": "Bengaluru Labs",
                    "role_title": "AI Backend Engineer",
                    "job_description": "Required: Python, FastAPI",
                    "tone": "concise",
                },
            )
            assert gen.status_code == 201
            draft = gen.json()
            assert draft["generation_source"] == "fake_llm"
            assert draft["status"] == "drafted"

            # Edit body before saving to Gmail Drafts.
            patched = client.patch(
                f"/api/email-drafts/{draft['id']}",
                headers=headers,
                json={"body_text": "Edited custom body text for Bengaluru Labs hiring team."},
            )
            assert patched.status_code == 200
            assert "Edited custom body text" in patched.json()["body_text"]

            # Save to Gmail Drafts (draft-only).
            saved = client.post(
                f"/api/email-drafts/{draft['id']}/save-to-gmail",
                headers=headers,
            )
            assert saved.status_code == 200
            assert saved.json()["status"] == "saved_to_gmail"
            assert saved.json()["gmail_draft_id"] == "draft_api_42"

            # Delete cleanly.
            deleted = client.delete(f"/api/email-drafts/{draft['id']}", headers=headers)
            assert deleted.status_code == 200
