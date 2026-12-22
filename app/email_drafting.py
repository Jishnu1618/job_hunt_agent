"""Custom PRIVATE email drafting and draft-only Gmail OAuth2 Drafts integration."""

from __future__ import annotations

import base64
import hashlib
import html
import http.server
import json
import os
import re
import secrets
import threading
import time
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.application.policy import validate_verified_resume_path
from app.jd_intelligence import extract_structured_jd_deterministic
from app.llm import (
    LLMProvider,
    LLMRequest,
    PrivacyPolicyError,
    ProviderUnavailableError,
    parse_structured_json,
)
from app.models import EmailDraft, Job, Resume, utc_now
from app.profile.validator import CandidateProfile
from app.settings import AppSettings

EmailTone = Literal["concise", "enthusiastic", "referral"]

_KEYRING_SERVICE = "hitl-job-engine"
_KEYRING_CLIENT_KEY = "gmail_oauth_client"
_KEYRING_TOKEN_ACCT = "gmail_oauth_token"  # noqa: S105

_GMAIL_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_GMAIL_TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105
_GMAIL_DRAFTS_URL = "https://gmail.googleapis.com/gmail/v1/users/me/drafts"
_GMAIL_COMPOSE_SCOPE = "https://www.googleapis.com/auth/gmail.compose"

_EMAIL_RE = re.compile(r"^[^\s@<>()\"']+@[^\s@<>()\"']+\.[^\s@<>()\"']+$")


class GmailAuthError(RuntimeError):
    """Raised when Gmail OAuth configuration, token exchange, or draft upload fails."""


class GeneratedEmailSchema(BaseModel):
    """Strict PRIVATE LLM output for drafting an outreach or application email."""

    model_config = ConfigDict(extra="forbid")

    subject: str = Field(min_length=3, max_length=250)
    body: str = Field(min_length=20, max_length=5000)
    evidence_used: list[str] = Field(default_factory=list, max_length=15)


def validate_email_address(raw_email: str) -> str:
    """Validate single recipient email and block header CRLF injection."""
    cleaned = raw_email.strip()
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        raise ValueError("Invalid control characters in email address.")
    if not _EMAIL_RE.match(cleaned) or len(cleaned) > 320:
        raise ValueError(f"Invalid recipient email address: {raw_email!r}")
    return cleaned


def _atomic_write_secret_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _store_secret_json(
    settings: AppSettings, account_key: str, fallback_filename: str, payload: dict[str, Any]
) -> None:
    serialized = json.dumps(payload)
    try:
        import keyring  # type: ignore[import-not-found]

        keyring.set_password(_KEYRING_SERVICE, account_key, serialized)
        return
    except Exception as exc:
        _ = exc
    _atomic_write_secret_json(settings.data_dir / fallback_filename, payload)


def _load_secret_json(
    settings: AppSettings, account_key: str, fallback_filename: str
) -> dict[str, Any] | None:
    try:
        import keyring  # type: ignore[import-not-found]

        raw = keyring.get_password(_KEYRING_SERVICE, account_key)
        if raw:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
    except Exception as exc:
        _ = exc
    fallback = settings.data_dir / fallback_filename
    if fallback.is_file():
        try:
            parsed = json.loads(fallback.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                return parsed
        except (OSError, ValueError):
            return None
    return None


def _delete_secret_json(settings: AppSettings, account_key: str, fallback_filename: str) -> None:
    try:
        import keyring  # type: ignore[import-not-found]

        keyring.delete_password(_KEYRING_SERVICE, account_key)
    except Exception as exc:
        _ = exc
    fallback = settings.data_dir / fallback_filename
    fallback.unlink(missing_ok=True)


def save_gmail_oauth_client(
    settings: AppSettings,
    *,
    client_id: str,
    client_secret: str = "",
) -> dict[str, object]:
    """Persist Gmail OAuth Desktop App client credentials securely in keyring/data_dir."""
    cid = client_id.strip()
    if not cid:
        raise ValueError("Google OAuth Client ID must not be empty.")
    _store_secret_json(
        settings,
        _KEYRING_CLIENT_KEY,
        "gmail_oauth_client.json",
        {"client_id": cid, "client_secret": client_secret.strip()},
    )
    return get_gmail_oauth_status(settings)


def save_gmail_oauth_token(
    settings: AppSettings,
    *,
    access_token: str,
    refresh_token: str | None = None,
    expires_in: int = 3600,
    scope: str = _GMAIL_COMPOSE_SCOPE,
) -> dict[str, object]:
    """Persist OAuth access and refresh tokens securely without exposing secrets."""
    existing = _load_secret_json(settings, _KEYRING_TOKEN_ACCT, "gmail_oauth_token.json") or {}
    merged_refresh = refresh_token or existing.get("refresh_token") or ""
    payload = {
        "access_token": access_token.strip(),
        "refresh_token": merged_refresh,
        "expires_at": int(time.time()) + max(60, int(expires_in)) - 30,
        "scope": scope,
    }
    _store_secret_json(settings, _KEYRING_TOKEN_ACCT, "gmail_oauth_token.json", payload)
    return get_gmail_oauth_status(settings)


def disconnect_gmail_oauth(settings: AppSettings) -> dict[str, object]:
    """Remove stored Gmail OAuth tokens."""
    _delete_secret_json(settings, _KEYRING_TOKEN_ACCT, "gmail_oauth_token.json")
    return get_gmail_oauth_status(settings)


def get_gmail_oauth_status(settings: AppSettings) -> dict[str, object]:
    """Return non-secret Gmail OAuth configuration and connection status."""
    client_cfg = _load_secret_json(settings, _KEYRING_CLIENT_KEY, "gmail_oauth_client.json")
    token_cfg = _load_secret_json(settings, _KEYRING_TOKEN_ACCT, "gmail_oauth_token.json")
    cid = str((client_cfg or {}).get("client_id") or "").strip()
    preview = f"{cid[:12]}...{cid[-14:]}" if len(cid) > 30 else cid
    has_token = bool(
        token_cfg and (token_cfg.get("refresh_token") or token_cfg.get("access_token"))
    )
    return {
        "client_configured": bool(cid),
        "client_id_preview": preview or None,
        "connected": has_token,
        "scope": str((token_cfg or {}).get("scope") or _GMAIL_COMPOSE_SCOPE),
    }


def _code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def exchange_gmail_auth_code(
    settings: AppSettings,
    *,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    http_client: httpx.Client | None = None,
) -> dict[str, object]:
    """Exchange OAuth authorization code for Gmail Draft tokens."""
    client_cfg = _load_secret_json(settings, _KEYRING_CLIENT_KEY, "gmail_oauth_client.json")
    if not client_cfg or not client_cfg.get("client_id"):
        raise GmailAuthError("Gmail OAuth client is not configured yet.")

    form = {
        "client_id": str(client_cfg["client_id"]),
        "code": code.strip(),
        "code_verifier": code_verifier,
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri,
    }
    secret = str(client_cfg.get("client_secret") or "").strip()
    if secret:
        form["client_secret"] = secret

    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=20.0)
    try:
        resp = client.post(_GMAIL_TOKEN_URL, data=form)
    except httpx.HTTPError as exc:
        raise GmailAuthError(f"Token exchange network error: {exc}") from exc
    finally:
        if owns_client:
            client.close()

    if resp.status_code != 200:
        raise GmailAuthError(
            f"Google token endpoint returned HTTP {resp.status_code}: {resp.text[:200]}"
        )
    body = resp.json()
    access = str(body.get("access_token") or "").strip()
    if not access:
        raise GmailAuthError("Google token response omitted access_token.")
    return save_gmail_oauth_token(
        settings,
        access_token=access,
        refresh_token=body.get("refresh_token"),
        expires_in=int(body.get("expires_in") or 3600),
        scope=str(body.get("scope") or _GMAIL_COMPOSE_SCOPE),
    )


def start_gmail_oauth_loopback(
    settings: AppSettings,
    *,
    timeout_seconds: float = 180.0,
) -> str:
    """Start a 127.0.0.1 PKCE callback listener and return the Google OAuth consent URL."""
    client_cfg = _load_secret_json(settings, _KEYRING_CLIENT_KEY, "gmail_oauth_client.json")
    if not client_cfg or not client_cfg.get("client_id"):
        raise GmailAuthError(
            "Configure your Google Desktop App OAuth Client ID first before connecting Gmail."
        )

    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    challenge = _code_challenge(verifier)

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            return

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/oauth/callback":
                self.send_response(404)
                self.end_headers()
                return
            qs = parse_qs(parsed.query)
            err = qs.get("error", [None])[0]
            got_state = qs.get("state", [None])[0]
            code = qs.get("code", [None])[0]
            if err or got_state != state or not code:
                msg = html.escape(str(err or "Authorization state mismatch or missing code."))
                body_html = (
                    f"<html><body><h3>Gmail authorization failed</h3><p>{msg}</p></body></html>"
                )
                self.send_response(400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body_html.encode("utf-8"))
            else:
                try:
                    exchange_gmail_auth_code(
                        settings,
                        code=str(code),
                        redirect_uri=redirect_uri,
                        code_verifier=verifier,
                    )
                    body_html = (
                        "<html><body><h3>Gmail Drafts Connected</h3>"
                        "<p>You may close this tab and return to Job Intelligence.</p>"
                        "</body></html>"
                    )
                    self.send_response(200)
                except Exception as exc:
                    msg = html.escape(str(exc))
                    body_html = (
                        f"<html><body><h3>Token exchange failed</h3><p>{msg}</p></body></html>"
                    )
                    self.send_response(500)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body_html.encode("utf-8"))
            threading.Thread(target=server.shutdown, daemon=True).start()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _CallbackHandler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/oauth/callback"

    def _serve_with_timeout() -> None:
        timer = threading.Timer(timeout_seconds, server.shutdown)
        timer.daemon = True
        timer.start()
        try:
            server.serve_forever()
        finally:
            timer.cancel()
            server.server_close()

    threading.Thread(target=_serve_with_timeout, daemon=True).start()

    params = urlencode(
        {
            "client_id": str(client_cfg["client_id"]),
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": _GMAIL_COMPOSE_SCOPE,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "access_type": "offline",
            "prompt": "consent",
        }
    )
    return f"{_GMAIL_AUTH_URL}?{params}"


def _resolve_valid_access_token(
    settings: AppSettings,
    *,
    http_client: httpx.Client | None = None,
) -> str:
    token_cfg = _load_secret_json(settings, _KEYRING_TOKEN_ACCT, "gmail_oauth_token.json")
    if not token_cfg:
        raise GmailAuthError("Gmail is not connected. Connect Gmail OAuth in Email Drafts first.")

    access = str(token_cfg.get("access_token") or "").strip()
    expires_at = int(token_cfg.get("expires_at") or 0)
    refresh = str(token_cfg.get("refresh_token") or "").strip()

    if access and int(time.time()) < expires_at:
        return access

    if not refresh:
        if access:
            return access
        raise GmailAuthError("Gmail token expired and no refresh_token is stored.")

    client_cfg = _load_secret_json(settings, _KEYRING_CLIENT_KEY, "gmail_oauth_client.json")
    if not client_cfg or not client_cfg.get("client_id"):
        raise GmailAuthError("Cannot refresh Gmail token without OAuth Client ID.")

    form = {
        "client_id": str(client_cfg["client_id"]),
        "refresh_token": refresh,
        "grant_type": "refresh_token",
    }
    secret = str(client_cfg.get("client_secret") or "").strip()
    if secret:
        form["client_secret"] = secret

    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=20.0)
    try:
        resp = client.post(_GMAIL_TOKEN_URL, data=form)
    except httpx.HTTPError as exc:
        raise GmailAuthError(f"Gmail token refresh failed: {exc}") from exc
    finally:
        if owns_client:
            client.close()

    if resp.status_code != 200:
        raise GmailAuthError(
            f"Gmail refresh token rejected (HTTP {resp.status_code}). Reconnect Gmail OAuth."
        )
    body = resp.json()
    new_access = str(body.get("access_token") or "").strip()
    if not new_access:
        raise GmailAuthError("Refresh response lacked access_token.")
    save_gmail_oauth_token(
        settings,
        access_token=new_access,
        refresh_token=body.get("refresh_token") or refresh,
        expires_in=int(body.get("expires_in") or 3600),
        scope=str(body.get("scope") or token_cfg.get("scope") or _GMAIL_COMPOSE_SCOPE),
    )
    return new_access


def build_mime_draft_bytes(
    *,
    recipient_email: str,
    subject: str,
    body_text: str,
    sender_name: str | None = None,
    sender_email: str | None = None,
    attachment_path: Path | None = None,
) -> bytes:
    """Construct an RFC-2822 MIME email safely with optional verified resume attachment."""
    clean_to = validate_email_address(recipient_email)
    clean_subject = subject.replace("\r", " ").replace("\n", " ").strip()
    msg = EmailMessage()
    msg["To"] = clean_to
    msg["Subject"] = clean_subject or "Job Application"
    if sender_email and _EMAIL_RE.match(sender_email.strip()):
        clean_sender = sender_email.strip()
        msg["From"] = f"{sender_name.strip()} <{clean_sender}>" if sender_name else clean_sender
    msg.set_content(body_text)

    if attachment_path is not None:
        raw_bytes = attachment_path.read_bytes()
        ext = attachment_path.suffix.lower()
        if ext == ".pdf":
            maintype, subtype = "application", "pdf"
        elif ext == ".docx":
            maintype, subtype = (
                "application",
                "vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        else:
            maintype, subtype = "text", "plain"
        msg.add_attachment(
            raw_bytes,
            maintype=maintype,
            subtype=subtype,
            filename=attachment_path.name,
        )

    return msg.as_bytes()


def create_gmail_draft(
    settings: AppSettings,
    *,
    recipient_email: str,
    subject: str,
    body_text: str,
    sender_name: str | None = None,
    sender_email: str | None = None,
    attachment_path: Path | None = None,
    http_client: httpx.Client | None = None,
) -> tuple[str, str | None]:
    """Upload a draft ONLY (never send) to Gmail Drafts API and return (draft_id, message_id)."""
    token = _resolve_valid_access_token(settings, http_client=http_client)
    mime_bytes = build_mime_draft_bytes(
        recipient_email=recipient_email,
        subject=subject,
        body_text=body_text,
        sender_name=sender_name,
        sender_email=sender_email,
        attachment_path=attachment_path,
    )
    raw_b64 = base64.urlsafe_b64encode(mime_bytes).decode("ascii")

    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=20.0)
    try:
        resp = client.post(
            _GMAIL_DRAFTS_URL,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={"message": {"raw": raw_b64}},
        )
    except httpx.HTTPError as exc:
        raise GmailAuthError(f"Gmail draft request failed: {exc}") from exc
    finally:
        if owns_client:
            client.close()

    if resp.status_code not in {200, 201}:
        raise GmailAuthError(
            f"Gmail Drafts API returned HTTP {resp.status_code}: {resp.text[:250]}"
        )
    body = resp.json()
    draft_id = str(body.get("id") or "").strip()
    message_obj = body.get("message") if isinstance(body.get("message"), dict) else {}
    message_id = str(message_obj.get("id") or "").strip() or None
    if not draft_id:
        raise GmailAuthError("Gmail Drafts API succeeded without returning draft id.")
    return draft_id, message_id


def _deterministic_email_draft(
    *,
    profile: CandidateProfile,
    company: str,
    role_title: str,
    job_description: str,
    tone: EmailTone,
    resume_label: str | None = None,
) -> GeneratedEmailSchema:
    """Create a factual, well-structured email template from verified profile evidence."""
    jd_text = job_description or role_title
    jd_facts = extract_structured_jd_deterministic(jd_text, {})
    jd_skills = [g[0] for g in jd_facts.required_skill_groups if g] + jd_facts.preferred_skills
    jd_low = jd_text.lower()
    jd_skill_low = {s.lower() for s in jd_skills}

    ready_skills = [s.name for s in profile.skills if s.level == "ready"]
    matched_skills = [
        s for s in ready_skills if s.lower() in jd_skill_low or s.lower() in jd_low
    ] or ready_skills[:5]
    top_projects = profile.projects[:2]

    evidence_used: list[str] = []
    project_lines: list[str] = []
    for proj in top_projects:
        evidence_used.append(proj.id)
        summary = f" — {proj.summary}" if proj.summary else ""
        skills_str = f" ({', '.join(proj.skills[:4])})" if proj.skills else ""
        project_lines.append(f"- {proj.title}{skills_str}{summary}")

    role_phrase = role_title.strip() or "the engineering opening"
    company_phrase = f" at {company.strip()}" if company.strip() else ""
    if tone == "referral":
        subject = f"Referral / Application inquiry: {role_phrase}{company_phrase}"
        opening = (
            f"I hope you're doing well. I am reaching out regarding the {role_phrase} role"
            f"{company_phrase} and would welcome the chance to be considered or referred."
        )
    elif tone == "enthusiastic":
        subject = f"Application for {role_phrase}{company_phrase} — {profile.identity.name}"
        opening = (
            f"I am excited to apply for the {role_phrase} position{company_phrase}. "
            "The role aligns closely with my hands-on technical work."
        )
    else:
        subject = f"Application: {role_phrase}{company_phrase} ({profile.identity.name})"
        opening = (
            f"I am writing to express my interest in the {role_phrase} opening{company_phrase}."
        )

    skill_line = (
        f"Relevant technical skills from my verified work include {', '.join(matched_skills[:6])}."
        if matched_skills
        else ""
    )
    proj_block = "\n".join(project_lines)
    links: list[str] = []
    if profile.identity.github_url:
        links.append(f"GitHub: {profile.identity.github_url}")
    if profile.identity.linkedin_url:
        links.append(f"LinkedIn: {profile.identity.linkedin_url}")
    if profile.identity.portfolio_url:
        links.append(f"Portfolio: {profile.identity.portfolio_url}")
    links_block = "\n".join(links)

    resume_note = (
        f"I have attached my {resume_label} resume for your review."
        if resume_label
        else "I would be glad to share my resume and discuss how I can contribute."
    )

    sections = [
        "Hello,",
        opening,
        skill_line,
        f"Highlighted projects:\n{proj_block}" if proj_block else "",
        resume_note,
        links_block,
        f"Best regards,\n{profile.identity.name}\n{profile.identity.email}"
        + (f"\n{profile.identity.phone}" if profile.identity.phone else ""),
    ]
    body = "\n\n".join(part for part in sections if part.strip())
    return GeneratedEmailSchema(
        subject=subject[:250], body=body[:5000], evidence_used=evidence_used
    )


def draft_email_with_profile(
    *,
    profile: CandidateProfile,
    company: str,
    role_title: str,
    job_description: str,
    tone: EmailTone = "concise",
    resume_label: str | None = None,
    provider: LLMProvider | None = None,
) -> tuple[GeneratedEmailSchema, str]:
    """Generate email via local PRIVATE LLM when available, else deterministic verified template."""
    if provider is not None:
        if provider.provider_kind not in {"ollama", "fake"}:
            raise PrivacyPolicyError(
                "Email drafting contains PRIVATE candidate data and cannot use "
                f"'{provider.provider_kind}'."
            )
        evidence_list = [
            {
                "id": p.id,
                "title": p.title,
                "skills": p.skills,
                "summary": p.summary or "",
            }
            for p in profile.projects[:12]
        ] + [
            {
                "id": e.id,
                "title": f"{e.title} at {e.company} ({e.months} months)",
                "skills": e.skills,
            }
            for e in profile.experience[:8]
        ]
        prompt_payload = {
            "tone": tone,
            "company": company,
            "role_title": role_title,
            "job_description": job_description[:4000],
            "resume_attached": resume_label,
            "candidate": {
                "name": profile.identity.name,
                "email": profile.identity.email,
                "phone": profile.identity.phone,
                "github_url": profile.identity.github_url,
                "linkedin_url": profile.identity.linkedin_url,
                "portfolio_url": profile.identity.portfolio_url,
                "degree": profile.education.degree,
                "graduation_year": profile.education.graduation_year,
                "ready_skills": [s.name for s in profile.skills if s.level == "ready"][:20],
                "coursework": profile.coursework[:10],
                "evidence": evidence_list,
            },
        }
        try:
            resp = provider.generate_json(
                LLMRequest(
                    task_name="custom_email_draft",
                    classification="PRIVATE",
                    sanitized_approved=False,
                    system_prompt=(
                        "Draft a truthful, concise, professional outreach email "
                        "using ONLY verified candidate evidence and the job description. "
                        "Never fabricate employers, experience years, degrees, or projects. "
                        "Respond strictly with ONE JSON object (NO extra keys):\n"
                        '{"subject": "<concise subject>", '
                        '"body": "<plain text email body including sign-off>", '
                        '"evidence_used": ["<project/experience id>"]}'
                    ),
                    user_prompt=json.dumps(prompt_payload),
                    max_tokens=1200,
                    timeout_seconds=90.0 if provider.provider_kind == "ollama" else 30.0,
                )
            )
            parsed = parse_structured_json(resp.raw_text, GeneratedEmailSchema)
            gen_src = "fake_llm" if provider.provider_kind == "fake" else "ollama_private"
            return parsed, gen_src
        except (ProviderUnavailableError, ValidationError, ValueError):
            pass

    return (
        _deterministic_email_draft(
            profile=profile,
            company=company,
            role_title=role_title,
            job_description=job_description,
            tone=tone,
            resume_label=resume_label,
        ),
        "deterministic_template",
    )


def serialize_email_draft(row: EmailDraft) -> dict[str, Any]:
    """Serialize an EmailDraft ORM row cleanly for API/CLI consumption."""
    try:
        ev = json.loads(row.grounded_evidence_json or "[]")
        ev_list = [str(x) for x in ev] if isinstance(ev, list) else []
    except ValueError:
        ev_list = []
    return {
        "id": row.id,
        "job_id": row.job_id,
        "resume_id": row.resume_id,
        "recipient_email": row.recipient_email,
        "company": row.company,
        "role_title": row.role_title,
        "job_description": row.job_description,
        "tone": row.tone,
        "subject": row.subject,
        "body_text": row.body_text,
        "grounded_evidence": ev_list,
        "generation_source": row.generation_source,
        "gmail_draft_id": row.gmail_draft_id,
        "gmail_message_id": row.gmail_message_id,
        "status": row.status,
        "error_message": row.error_message,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


def generate_and_persist_draft(
    session_factory: sessionmaker[Session],
    settings: AppSettings,
    *,
    recipient_email: str,
    profile: CandidateProfile,
    job_id: int | None = None,
    resume_id: int | None = None,
    company: str = "",
    role_title: str = "",
    job_description: str = "",
    tone: EmailTone = "concise",
    provider: LLMProvider | None = None,
    save_to_gmail_now: bool = False,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Generate a tailored email draft, persist it locally, and optionally push to Gmail Drafts."""
    clean_email = validate_email_address(recipient_email)
    resolved_company = company.strip()
    resolved_role = role_title.strip()
    resolved_jd = job_description.strip()
    resume_label: str | None = None

    with session_factory() as session:
        if job_id is not None:
            job = session.get(Job, job_id)
            if job is None:
                raise LookupError(f"Job #{job_id} not found")
            if not resolved_company:
                resolved_company = job.company
            if not resolved_role:
                resolved_role = job.title
            if not resolved_jd:
                resolved_jd = job.jd_text

        if resume_id is not None:
            resume = session.get(Resume, resume_id)
            if resume is None:
                raise LookupError(f"Resume #{resume_id} not found")
            validate_verified_resume_path(
                resume.local_path,
                settings,
                expected_sha256=resume.sha256 if resume.sha256 else None,
            )
            resume_label = f"{resume.label} ({resume.version})"

    generated, gen_src = draft_email_with_profile(
        profile=profile,
        company=resolved_company,
        role_title=resolved_role,
        job_description=resolved_jd,
        tone=tone,
        resume_label=resume_label,
        provider=provider,
    )

    now = utc_now()
    with session_factory.begin() as session:
        row = EmailDraft(
            job_id=job_id,
            resume_id=resume_id,
            recipient_email=clean_email,
            company=resolved_company,
            role_title=resolved_role,
            job_description=resolved_jd,
            tone=tone,
            subject=generated.subject,
            body_text=generated.body,
            grounded_evidence_json=json.dumps(generated.evidence_used),
            generation_source=gen_src,
            status="drafted",
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        session.flush()
        draft_id = row.id
        serialized = serialize_email_draft(row)

    if save_to_gmail_now:
        return save_existing_draft_to_gmail(
            session_factory,
            settings,
            draft_id=draft_id,
            profile=profile,
            http_client=http_client,
        )
    return serialized


def update_email_draft(
    session_factory: sessionmaker[Session],
    draft_id: int,
    *,
    recipient_email: str | None = None,
    subject: str | None = None,
    body_text: str | None = None,
    resume_id: int | None = None,
    clear_resume: bool = False,
) -> dict[str, Any]:
    """Edit an existing local email draft before pushing to Gmail."""
    with session_factory.begin() as session:
        row = session.get(EmailDraft, draft_id)
        if row is None:
            raise LookupError(f"EmailDraft #{draft_id} not found")
        if recipient_email is not None:
            row.recipient_email = validate_email_address(recipient_email)
        if subject is not None:
            cleaned_subj = subject.replace("\r", " ").replace("\n", " ").strip()
            if not cleaned_subj:
                raise ValueError("subject must not be empty")
            row.subject = cleaned_subj[:500]
        if body_text is not None:
            if not body_text.strip():
                raise ValueError("body_text must not be empty")
            row.body_text = body_text
        if clear_resume:
            row.resume_id = None
        elif resume_id is not None:
            if session.get(Resume, resume_id) is None:
                raise LookupError(f"Resume #{resume_id} not found")
            row.resume_id = resume_id
        row.updated_at = utc_now()
        session.flush()
        return serialize_email_draft(row)


def save_existing_draft_to_gmail(
    session_factory: sessionmaker[Session],
    settings: AppSettings,
    *,
    draft_id: int,
    profile: CandidateProfile | None = None,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Push a local EmailDraft into the owner's Gmail Drafts (never sends)."""
    attachment_path: Path | None = None
    with session_factory() as session:
        row = session.get(EmailDraft, draft_id)
        if row is None:
            raise LookupError(f"EmailDraft #{draft_id} not found")
        recipient = row.recipient_email
        subject = row.subject
        body_text = row.body_text
        if row.resume_id is not None:
            res = session.get(Resume, row.resume_id)
            if res is not None:
                attachment_path = validate_verified_resume_path(
                    res.local_path,
                    settings,
                    expected_sha256=res.sha256 if res.sha256 else None,
                )

    sender_name = profile.identity.name if profile is not None else None
    sender_email = profile.identity.email if profile is not None else None

    try:
        g_draft_id, g_msg_id = create_gmail_draft(
            settings,
            recipient_email=recipient,
            subject=subject,
            body_text=body_text,
            sender_name=sender_name,
            sender_email=sender_email,
            attachment_path=attachment_path,
            http_client=http_client,
        )
    except GmailAuthError as exc:
        with session_factory.begin() as session:
            row = session.get(EmailDraft, draft_id)
            if row is not None:
                row.status = "gmail_error"
                row.error_message = str(exc)[:500]
                row.updated_at = utc_now()
                session.flush()
        raise

    with session_factory.begin() as session:
        row = session.get(EmailDraft, draft_id)
        if row is None:
            raise LookupError(f"EmailDraft #{draft_id} not found")
        row.gmail_draft_id = g_draft_id
        row.gmail_message_id = g_msg_id
        row.status = "saved_to_gmail"
        row.error_message = None
        row.updated_at = utc_now()
        session.flush()
        return serialize_email_draft(row)


def list_email_drafts(
    session_factory: sessionmaker[Session], *, limit: int = 50
) -> list[dict[str, Any]]:
    """Return local and Gmail-synced email drafts ordered newest first."""
    with session_factory() as session:
        rows = session.scalars(select(EmailDraft).order_by(EmailDraft.id.desc()).limit(limit)).all()
        return [serialize_email_draft(row) for row in rows]


def delete_email_draft(session_factory: sessionmaker[Session], draft_id: int) -> None:
    """Delete a local email draft record by ID."""
    with session_factory.begin() as session:
        row = session.get(EmailDraft, draft_id)
        if row is None:
            raise LookupError(f"EmailDraft #{draft_id} not found")
        session.delete(row)
