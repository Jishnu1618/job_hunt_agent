"""Unit tests for PRIVATE email drafting, MIME attachments, OAuth exchange, and Gmail Drafts."""

from __future__ import annotations

import base64
import email
import hashlib
import json
import secrets
from pathlib import Path

import httpx
import pytest
from alembic import command

from app.db import create_session_factory, create_sqlite_engine
from app.discovery.policy import PolicyViolationError
from app.email_drafting import (
    GmailAuthError,
    build_mime_draft_bytes,
    create_gmail_draft,
    draft_email_with_profile,
    exchange_gmail_auth_code,
    generate_and_persist_draft,
    save_existing_draft_to_gmail,
    save_gmail_oauth_client,
    save_gmail_oauth_token,
    validate_email_address,
)
from app.llm import FakeLLMProvider, GroqProvider, PrivacyPolicyError
from app.models import Resume
from app.profile.validator import (
    CandidateProfile,
    ProfileEducation,
    ProfileIdentity,
    ProfilePreferences,
    ProfileProject,
    ProfileSkill,
)
from app.settings import AppSettings
from tests.unit.test_db_and_migrations import _alembic_config_for


def _fake_profile() -> CandidateProfile:
    return CandidateProfile(
        schema_version=1,
        profile_version=1,
        identity=ProfileIdentity(
            name="Example Candidate",
            email="candidate@example.invalid",
            phone="+91-9000000000",
            github_url="https://github.com/example",
            linkedin_url="https://linkedin.com/in/example",
        ),
        education=ProfileEducation(degree="B.Tech CSE", graduation_year=2027),
        preferences=ProfilePreferences(role_families=["backend"]),
        skills=[
            ProfileSkill(name="Python", level="ready", evidence=["proj1"]),
            ProfileSkill(name="FastAPI", level="ready", evidence=["proj1"]),
        ],
        projects=[
            ProfileProject(
                id="proj1",
                title="Order Service",
                skills=["Python", "FastAPI"],
                summary="Built REST microservice with SQLite.",
            )
        ],
    )


def _isolate_keyring(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    store: dict[tuple[str, str], str] = {}

    class FakeKeyring:
        @staticmethod
        def set_password(service: str, user: str, val: str) -> None:
            store[(service, user)] = val

        @staticmethod
        def get_password(service: str, user: str) -> str | None:
            return store.get((service, user))

        @staticmethod
        def delete_password(service: str, user: str) -> None:
            store.pop((service, user), None)

    import sys

    monkeypatch.setitem(sys.modules, "keyring", FakeKeyring)
    return store


def test_validate_email_blocks_crlf_injection() -> None:
    assert validate_email_address("  hr@company.in  ") == "hr@company.in"
    with pytest.raises(ValueError, match="control characters"):
        validate_email_address("hr@company.in\r\nBcc: evil@attacker.net")
    with pytest.raises(ValueError, match="Invalid recipient email"):
        validate_email_address("not-an-email")


def test_draft_email_privacy_boundary_and_deterministic_fallback(tmp_path: Path) -> None:
    profile = _fake_profile()
    cloud_settings = AppSettings(
        base_dir=tmp_path,
        enable_public_llm=True,
        public_llm_provider="groq",
    )
    cloud = GroqProvider(cloud_settings)
    with pytest.raises(PrivacyPolicyError):
        draft_email_with_profile(
            profile=profile,
            company="FinCore",
            role_title="Backend Intern",
            job_description="Need Python & FastAPI",
            provider=cloud,
        )

    fake_llm = FakeLLMProvider(
        [
            json.dumps(
                {
                    "subject": "Backend Intern Application — Example Candidate",
                    "body": (
                        "Hello Team,\n\nI built Order Service using Python and FastAPI "
                        "and would love to contribute.\n\nBest,\nExample Candidate"
                    ),
                    "evidence_used": ["proj1"],
                }
            )
        ]
    )
    llm_draft, src1 = draft_email_with_profile(
        profile=profile,
        company="FinCore",
        role_title="Backend Intern",
        job_description="Need Python & FastAPI",
        provider=fake_llm,
    )
    assert src1 == "fake_llm"
    assert llm_draft.evidence_used == ["proj1"]

    det_draft, src2 = draft_email_with_profile(
        profile=profile,
        company="FinCore",
        role_title="Backend Intern",
        job_description="Need Python & FastAPI",
        tone="referral",
        resume_label="backend (v1)",
        provider=None,
    )
    assert src2 == "deterministic_template"
    assert "Referral" in det_draft.subject
    assert "Order Service" in det_draft.body
    assert "https://github.com/example" in det_draft.body


def test_gmail_oauth_exchange_refresh_and_draft_upload_with_pdf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_keyring(monkeypatch)
    settings = AppSettings(base_dir=tmp_path)
    settings.ensure_runtime_directories()
    command.upgrade(_alembic_config_for(settings.db_path), "head")

    resume_pdf = settings.resumes_dir / "backend_v1.pdf"
    pdf_bytes = b"%PDF-1.4\nhello resume"
    resume_pdf.write_bytes(pdf_bytes)
    resume_sha = hashlib.sha256(pdf_bytes).hexdigest()

    seen_urls: list[str] = []
    uploaded_raw: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if str(request.url) == "https://oauth2.googleapis.com/token":
            body_text = request.content.decode("utf-8")
            if "grant_type=authorization_code" in body_text:
                return httpx.Response(
                    200,
                    json={
                        "access_token": "acc_1",
                        "refresh_token": "ref_1",
                        "expires_in": 3600,
                    },
                )
            return httpx.Response(
                200,
                json={"access_token": "acc_refreshed", "expires_in": 3600},
            )
        if str(request.url) == "https://gmail.googleapis.com/gmail/v1/users/me/drafts":
            payload = json.loads(request.content.decode("utf-8"))
            uploaded_raw.append(payload["message"]["raw"])
            return httpx.Response(
                200,
                json={"id": "r_draft_99", "message": {"id": "msg_77"}},
            )
        raise AssertionError(f"Unexpected request URL (must never call send): {request.url}")

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        test_secret = secrets.token_hex(6)
        save_gmail_oauth_client(settings, client_id="cid_123", client_secret=test_secret)
        status_after_code = exchange_gmail_auth_code(
            settings,
            code="auth_code_1",
            redirect_uri="http://127.0.0.1:9999/oauth/callback",
            code_verifier="verif_123",
            http_client=client,
        )
        assert status_after_code["connected"] is True

        # Force expired token to verify automatic refresh_token flow.
        test_acc = secrets.token_hex(6)
        test_ref = secrets.token_hex(6)
        save_gmail_oauth_token(
            settings,
            access_token=test_acc,
            refresh_token=test_ref,
            expires_in=-100,
        )

        # Explicitly set expires_at in the past via direct payload update.
        import keyring

        tok_obj = json.loads(keyring.get_password("hitl-job-engine", "gmail_oauth_token") or "{}")
        tok_obj["expires_at"] = 1
        keyring.set_password("hitl-job-engine", "gmail_oauth_token", json.dumps(tok_obj))

        engine = create_sqlite_engine(settings.db_path)
        try:
            sf = create_session_factory(engine)
            with sf.begin() as session:
                res = Resume(
                    label="backend",
                    version="v1",
                    sha256=resume_sha,
                    local_path="backend_v1.pdf",
                    skill_tags_json='["Python"]',
                    active=True,
                )
                session.add(res)
                session.flush()
                resume_id = res.id

            saved = generate_and_persist_draft(
                sf,
                settings,
                recipient_email="recruiter@company.in",
                profile=_fake_profile(),
                resume_id=resume_id,
                company="ScaleUp India",
                role_title="Backend Engineer",
                job_description="FastAPI, Python, SQLite experience.",
                save_to_gmail_now=True,
                http_client=client,
            )
            assert saved["status"] == "saved_to_gmail"
            assert saved["gmail_draft_id"] == "r_draft_99"
            assert saved["gmail_message_id"] == "msg_77"
            assert any("messages/send" in u for u in seen_urls) is False

            # Parse raw RFC 2822 MIME payload sent to Gmail Drafts API and verify PDF attachment.
            parsed_msg = email.message_from_bytes(base64.urlsafe_b64decode(uploaded_raw[0]))
            assert parsed_msg["To"] == "recruiter@company.in"
            attachments = [
                part.get_payload(decode=True)
                for part in parsed_msg.walk()
                if part.get_content_disposition() == "attachment"
            ]
            assert attachments == [pdf_bytes]

            # Corrupt resume file -> PolicyViolationError before sending to Gmail.
            resume_pdf.write_bytes(b"%PDF-1.4\ntampered")
            with pytest.raises(PolicyViolationError, match="SHA-256"):
                save_existing_draft_to_gmail(sf, settings, draft_id=saved["id"], http_client=client)
        finally:
            engine.dispose()


def test_create_gmail_draft_requires_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_keyring(monkeypatch)
    settings = AppSettings(base_dir=tmp_path)
    mime = build_mime_draft_bytes(
        recipient_email="hr@example.in", subject="Test", body_text="Hello body"
    )
    assert b"To: hr@example.in" in mime
    with pytest.raises(GmailAuthError, match="not connected"):
        create_gmail_draft(
            settings, recipient_email="hr@example.in", subject="Test", body_text="Hello body"
        )
