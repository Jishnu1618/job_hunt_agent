"""Local loopback FastAPI application with Host, Origin, session/Bearer, and CSRF guards."""

from __future__ import annotations

import hmac
import secrets
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.application.agent import (
    FieldApprovalDecision,
    approve_attempt_fields,
    confirm_application_submitted,
    prepare_application_attempt,
)
from app.application.qa_bank import delete_qa_entry, list_qa_entries, upsert_qa_entry
from app.application.service import (
    ApplicationWorkerManager,
    abort_application_attempt,
    list_attempts,
    load_local_identity,
    serialize_attempt,
    update_local_identity,
)
from app.dashboard_service import (
    DiscoveryWorkerManager,
    build_pii_free_export,
    build_profile_overview,
    current_profile_version,
    load_sources_config_or_template,
    patch_source_config,
    resolve_active_profile,
    sanitize_uploaded_file,
    save_pasted_profile_material,
    save_sources_config,
    serialize_job_summary,
    upsert_source_config,
)
from app.db import create_session_factory, create_sqlite_engine
from app.discovery.intake import (
    VALID_QUEUE_STATES,
    attach_job_link,
    intake_bulk_urls,
    intake_hiring_post,
    intake_pasted_jd,
    merge_duplicate_jobs,
    split_possible_duplicate,
    update_job_metadata,
)
from app.discovery.manual import UnsafeUrlError
from app.discovery.policy import PolicyViolationError
from app.discovery.service import import_manual_job
from app.email_drafting import (
    EmailTone,
    GmailAuthError,
    delete_email_draft,
    disconnect_gmail_oauth,
    generate_and_persist_draft,
    get_gmail_oauth_status,
    list_email_drafts,
    save_existing_draft_to_gmail,
    save_gmail_oauth_client,
    start_gmail_oauth_loopback,
    update_email_draft,
)
from app.inbox import list_inbox_review_items, resolve_inbox_item
from app.llm import LLMProvider, ProviderUnavailableError, build_llm_provider, get_quota_summary
from app.models import Application, ApplicationAttempt, DiscoveryRun, Job, Resume
from app.profile.ingestion import SourceType
from app.profile.review import (
    build_verified_profile_snapshot,
    delete_profile_source,
    import_profile_source,
    review_evidence,
)
from app.ranking import load_scoring_config
from app.schemas import DiscoveryLimitsConfig, SourceConfig, TriageStatus
from app.settings import AppSettings, _is_loopback_host, load_settings
from app.tracking import (
    DuplicateApplicationError,
    TaskStatus,
    add_application_event,
    compute_application_flags,
    get_latest_cached_score,
    list_tasks_sorted,
    rank_active_jobs,
    record_manual_application,
    set_job_triage,
    update_task_status,
)

_MUTATING_METHODS = frozenset({"POST", "PATCH", "PUT", "DELETE"})
_SESSION_COOKIE_NAME = "hitl_session"
_PUBLIC_READ_PATHS = frozenset({"/api/health", "/api/session"})


class ImportJobRequest(BaseModel):
    """Payload for POST /api/jobs/import."""

    model_config = ConfigDict(extra="forbid")

    company: str = Field(min_length=1, max_length=200)
    title: str | None = Field(default=None, max_length=300)
    url: str | None = None
    jd_text: str | None = None
    location: str | None = Field(default=None, max_length=200)


class TriageUpdateRequest(BaseModel):
    """Payload for PATCH /api/jobs/{id}/triage."""

    model_config = ConfigDict(extra="forbid")

    triage_status: TriageStatus


class CreateApplicationRequest(BaseModel):
    """Payload for POST /api/applications (explicit human confirmation required)."""

    model_config = ConfigDict(extra="forbid")

    job_id: int = Field(ge=1)
    confirmed: bool = False
    submitted_resume_id: int | None = Field(default=None, ge=1)
    submitted_at: datetime | None = None
    allow_reapply: bool = False


class CreateApplicationEventRequest(BaseModel):
    """Payload for POST /api/applications/{id}/events."""

    model_config = ConfigDict(extra="forbid")

    event_type: str = Field(min_length=1, max_length=64)
    summary: str = Field(min_length=1, max_length=1000)
    new_status: str | None = None
    occurred_at: datetime | None = None
    event_key: str | None = None


class ResolveInboxRequest(BaseModel):
    """Payload for PATCH /api/inbox/review/{id}."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["accept", "dismiss"]
    target_application_id: int | None = Field(default=None, ge=1)
    override_status: str | None = None
    create_off_system: bool = False
    off_system_company: str | None = None
    off_system_title: str | None = None


class UpdateTaskRequest(BaseModel):
    """Payload for PATCH /api/tasks/{id}."""

    model_config = ConfigDict(extra="forbid")

    status: TaskStatus


class RankJobsRequest(BaseModel):
    """Optional payload for POST /api/jobs/rank and POST /api/rank."""

    model_config = ConfigDict(extra="forbid")

    use_llm: bool = False
    use_cache: bool = True


class PatchJobRequest(BaseModel):
    """Payload for PATCH /api/jobs/{id} (attach missing link or update metadata)."""

    model_config = ConfigDict(extra="forbid")

    direct_job_url: str | None = None
    mark_verified: bool = False
    title: str | None = Field(default=None, max_length=300)
    company: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    jd_text: str | None = None
    queue_state: str | None = None


class SourcePatchRequest(BaseModel):
    """Payload for PATCH /api/sources/{source_id}."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    access_status: Literal["pending_review", "approved", "restricted"] | None = None
    priority: int | None = Field(default=None, ge=0, le=10)
    start_url: str | None = None
    allowed_hosts: list[str] | None = None


class ProfileImportRequest(BaseModel):
    """Payload for POST /api/profile/import using uploaded bytes, pasted text, or public URL."""

    model_config = ConfigDict(extra="forbid")

    source_type: SourceType
    label: str | None = Field(default=None, max_length=150)
    url: str | None = None
    content: str | None = None
    file_name: str | None = Field(default=None, max_length=200)
    file_base64: str | None = None


class ProfileReviewRequest(BaseModel):
    """Payload for POST /api/profile/review."""

    model_config = ConfigDict(extra="forbid")

    approve_ids: list[int] = Field(default_factory=list)
    reject_ids: list[int] = Field(default_factory=list)
    resolve_conflict_keep_id: int | None = Field(default=None, ge=1)


class ProfileSnapshotRequest(BaseModel):
    """Payload for POST /api/profile/snapshot."""

    model_config = ConfigDict(extra="forbid")

    role_families: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    employment_types: list[str] = Field(default_factory=list)
    max_required_experience_years: int = Field(default=0, ge=0, le=50)
    avoid_roles: list[str] = Field(default_factory=list)
    remote_preferences: list[Literal["remote", "hybrid", "onsite"]] = Field(default_factory=list)


class StartDiscoveryRequest(BaseModel):
    """Payload for POST /api/discovery/runs."""

    model_config = ConfigDict(extra="forbid")

    source_id: str | None = None


class IntakeUrlsRequest(BaseModel):
    """Payload for POST /api/intake/urls."""

    model_config = ConfigDict(extra="forbid")

    urls_text: str = Field(min_length=1, max_length=20000)


class IntakeHiringPostRequest(BaseModel):
    """Payload for POST /api/intake/post."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=20000)
    post_url: str | None = None
    company: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=300)
    location: str | None = Field(default=None, max_length=200)


class IntakePasteRequest(BaseModel):
    """Payload for POST /api/intake/paste."""

    model_config = ConfigDict(extra="forbid")

    company: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=300)
    jd_text: str = Field(min_length=1, max_length=40000)
    direct_job_url: str | None = None
    location: str | None = Field(default=None, max_length=200)


class PrepareAttemptRequest(BaseModel):
    """Hard Stop 1 payload for POST /api/applications/attempts."""

    model_config = ConfigDict(extra="forbid")

    job_id: int = Field(ge=1)
    resume_id: int | None = Field(default=None, ge=1)
    extra_allowed_hosts: list[str] = Field(default_factory=list, max_length=10)


class RunAttemptRequest(BaseModel):
    """Payload for POST /api/applications/attempts/{attempt_id}/run."""

    model_config = ConfigDict(extra="forbid")

    headless: bool = False


class FieldDecisionInput(BaseModel):
    """One owner decision on a mapped field or screening draft."""

    model_config = ConfigDict(extra="forbid")

    field_fill_id: int = Field(ge=1)
    decision: Literal["approve", "reject", "skip"]
    approved_value: str | None = Field(default=None, max_length=4000)


class ApproveAttemptFieldsRequest(BaseModel):
    """Payload for POST /api/applications/attempts/{attempt_id}/approve-fields."""

    model_config = ConfigDict(extra="forbid")

    decisions: list[FieldDecisionInput] = Field(min_length=1, max_length=60)


class ConfirmSubmittedRequest(BaseModel):
    """Hard Stop 2 payload for POST /api/applications/attempts/{attempt_id}/confirm-submitted."""

    model_config = ConfigDict(extra="forbid")

    confirmed: bool = False
    submitted_at: datetime | None = None


class QaBankUpsertRequest(BaseModel):
    """Payload for POST /api/profile/qa-bank."""

    model_config = ConfigDict(extra="forbid")

    question_pattern: str = Field(min_length=1, max_length=300)
    answer_text: str = Field(min_length=1, max_length=4000)
    canonical_key: str | None = Field(default=None, max_length=120)
    scope: str = Field(default="global", max_length=32)
    evidence_ids: list[str] = Field(default_factory=list, max_length=10)
    approved: bool = True


class LocalIdentityPatchRequest(BaseModel):
    """Payload for PATCH /api/profile/identity (extended private form fields)."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1)
    email: str | None = Field(default=None, min_length=3)
    phone: str | None = None
    work_authorization: str | None = None
    notice_period_days: int | None = Field(default=None, ge=0)
    expected_salary_text: str | None = None
    portfolio_url: str | None = None
    address_line: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: str | None = None
    linkedin_url: str | None = None
    github_url: str | None = None
    highest_degree: str | None = None
    gpa_text: str | None = None


class EmailDraftGenerateRequest(BaseModel):
    """Payload for POST /api/email-drafts/generate."""

    model_config = ConfigDict(extra="forbid")

    recipient_email: str = Field(min_length=3, max_length=320)
    job_id: int | None = Field(default=None, ge=1)
    resume_id: int | None = Field(default=None, ge=1)
    company: str = Field(default="", max_length=200)
    role_title: str = Field(default="", max_length=300)
    job_description: str = Field(default="", max_length=40000)
    tone: EmailTone = "concise"
    save_to_gmail: bool = False


class EmailDraftPatchRequest(BaseModel):
    """Payload for PATCH /api/email-drafts/{draft_id}."""

    model_config = ConfigDict(extra="forbid")

    recipient_email: str | None = Field(default=None, min_length=3, max_length=320)
    subject: str | None = Field(default=None, min_length=1, max_length=500)
    body_text: str | None = Field(default=None, min_length=1, max_length=10000)
    resume_id: int | None = Field(default=None, ge=1)
    clear_resume: bool = False


class GmailOAuthClientRequest(BaseModel):
    """Payload for POST /api/gmail/oauth/client."""

    model_config = ConfigDict(extra="forbid")

    client_id: str = Field(min_length=1, max_length=400)
    client_secret: str = Field(default="", max_length=400)


def _extract_host_without_port(raw_host: str) -> str:
    stripped = raw_host.strip()
    if stripped.startswith("["):
        end = stripped.find("]")
        return stripped[1:end] if end != -1 else stripped
    if ":" in stripped:
        return stripped.split(":", 1)[0]
    return stripped


def _is_loopback_origin(raw_url: str) -> bool:
    parsed = urlparse(raw_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    return _is_loopback_host(parsed.hostname)


def _require_db(request: Request) -> sessionmaker[Session]:
    factory: sessionmaker[Session] | None = getattr(request.app.state, "session_factory", None)
    if factory is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database is not initialized. Run migrations first.",
        )
    return factory


DbFactory = Annotated[sessionmaker[Session], Depends(_require_db)]


def create_app(
    settings: AppSettings | None = None,
    *,
    api_token: str | None = None,
    csrf_token: str | None = None,
    frontend_dist_dir: Path | None = None,
    discovery_runner: Any | None = None,
    llm_provider_override: LLMProvider | None = None,
    sync_discovery_for_test: bool = False,
    allow_loopback_discovery_for_tests: bool = False,
    http_client_override: httpx.Client | None = None,
    application_runner: Any | None = None,
    sync_application_for_test: bool = False,
    allow_loopback_application_for_tests: bool = False,
) -> FastAPI:
    """Create the local-only FastAPI application with Host, Origin, auth, and CSRF guards."""
    active_settings = settings or load_settings()
    resolved_api_token = api_token or secrets.token_urlsafe(32)
    resolved_csrf_token = csrf_token or secrets.token_urlsafe(32)
    resolved_dist = (
        frontend_dist_dir.resolve()
        if frontend_dist_dir is not None
        else (active_settings.base_dir / "frontend" / "dist").resolve()
    )

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        engine = None
        if active_settings.db_path is not None and active_settings.db_path.is_file():
            engine = create_sqlite_engine(active_settings.db_path)
            app_instance.state.engine = engine
            app_instance.state.session_factory = create_session_factory(engine)
        else:
            app_instance.state.engine = None
            app_instance.state.session_factory = None
        try:
            yield
        finally:
            if engine is not None:
                engine.dispose()

    app = FastAPI(title="Local-First HITL Job Engine", version="0.1.0", lifespan=lifespan)
    app.state.settings = active_settings
    app.state.api_token = resolved_api_token
    app.state.csrf_token = resolved_csrf_token
    app.state.worker = DiscoveryWorkerManager()
    app.state.app_worker = ApplicationWorkerManager()

    @app.middleware("http")
    async def enforce_local_security(request: Request, call_next):
        raw_host = request.headers.get("host", "")
        if not raw_host or not _is_loopback_host(_extract_host_without_port(raw_host)):
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "Non-loopback Host header rejected."},
            )

        path = request.url.path
        if path.startswith("/api/"):
            origin = request.headers.get("origin")
            if origin is not None and not _is_loopback_origin(origin):
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={"detail": "Cross-origin request rejected."},
                )
            referer = request.headers.get("referer")
            if referer is not None and not _is_loopback_origin(referer):
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={"detail": "Cross-origin referer rejected."},
                )

            if path not in _PUBLIC_READ_PATHS:
                auth_header = request.headers.get("authorization", "")
                cookie_token = request.cookies.get(_SESSION_COOKIE_NAME, "")
                bearer_ok = auth_header.startswith("Bearer ") and hmac.compare_digest(
                    auth_header[len("Bearer ") :], resolved_api_token
                )
                cookie_ok = bool(cookie_token) and hmac.compare_digest(
                    cookie_token, resolved_api_token
                )
                if not (bearer_ok or cookie_ok):
                    return JSONResponse(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        content={"detail": "Missing or invalid authorization."},
                    )

                if request.method in _MUTATING_METHODS:
                    supplied_csrf = request.headers.get("x-csrf-token", "")
                    if not hmac.compare_digest(supplied_csrf, resolved_csrf_token):
                        return JSONResponse(
                            status_code=status.HTTP_403_FORBIDDEN,
                            content={"detail": "Missing or invalid CSRF token."},
                        )

        return await call_next(request)

    @app.get("/api/health")
    def get_health(request: Request) -> dict[str, object]:
        factory: sessionmaker[Session] | None = getattr(request.app.state, "session_factory", None)
        db_ready = factory is not None
        profile_ready = bool(
            active_settings.profile_path is not None and active_settings.profile_path.is_file()
        )
        if not profile_ready and factory is not None:
            with factory() as session:
                profile_ready = resolve_active_profile(session, active_settings) is not None
        scoring_ready = (active_settings.config_dir / "scoring.yaml").is_file()
        return {
            "status": "ok",
            "database_ready": db_ready,
            "profile_ready": profile_ready,
            "scoring_ready": scoring_ready,
            "config": active_settings.safe_summary(),
            "quota": get_quota_summary(active_settings),
        }

    @app.get("/api/session")
    def get_local_session(request: Request, response: Response) -> dict[str, str]:
        """Issue an HttpOnly SameSite=Strict cookie + CSRF token to same-origin local UI."""
        sec_fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
        if sec_fetch_site == "cross-site":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-site session bootstrap rejected.",
            )
        response.set_cookie(
            key=_SESSION_COOKIE_NAME,
            value=resolved_api_token,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return {"csrf_token": resolved_csrf_token}

    @app.get("/api/resumes")
    def api_list_resumes(factory: DbFactory) -> list[dict[str, object]]:
        with factory() as session:
            rows = session.scalars(select(Resume).order_by(Resume.label, Resume.version)).all()
            return [
                {
                    "id": r.id,
                    "label": r.label,
                    "version": r.version,
                    "active": r.active,
                }
                for r in rows
            ]

    @app.get("/api/jobs")
    def api_list_jobs(
        factory: DbFactory,
        active_only: bool = True,
        triage_status: TriageStatus | None = None,
        queue_state: str | None = None,
        eligibility: str | None = None,
        min_score: int | None = Query(default=None, ge=0, le=100),
        high_fit: bool = False,
        search: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[dict[str, object]]:
        if queue_state is not None and queue_state not in VALID_QUEUE_STATES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid queue_state: {queue_state!r}",
            )
        q = search.strip().lower() if search and search.strip() else None
        with factory() as session:
            profile_ver = current_profile_version(session, active_settings)
            stmt = select(Job).order_by(Job.last_seen_at.desc(), Job.id.desc())
            if active_only and queue_state != "archived":
                stmt = stmt.where(Job.active.is_(True))
            if triage_status is not None:
                stmt = stmt.where(Job.triage_status == triage_status)
            if queue_state is not None:
                stmt = stmt.where(Job.queue_state == queue_state)
            rows = session.scalars(stmt.limit(limit)).all()
            enriched: list[dict[str, object]] = []
            for r in rows:
                if q and not (
                    q in r.company.lower()
                    or q in r.title.lower()
                    or q in (r.location or "").lower()
                ):
                    continue
                score_info = get_latest_cached_score(session, r.id, profile_ver)
                verdict = score_info[0] if score_info is not None else None
                stale = score_info[1] if score_info is not None else False
                if eligibility and (verdict is None or verdict.eligibility != eligibility):
                    continue
                if min_score is not None and (verdict is None or verdict.score < min_score):
                    continue
                if high_fit and (verdict is None or not verdict.high_fit):
                    continue
                enriched.append(serialize_job_summary(r, verdict, stale))
            return enriched

    @app.post("/api/jobs/rank")
    @app.post("/api/rank")
    def api_rank_jobs(
        factory: DbFactory,
        payload: RankJobsRequest | None = None,
    ) -> dict[str, object]:
        scoring_path = active_settings.config_dir / "scoring.yaml"
        if not scoring_path.is_file():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="scoring.yaml not found in config_dir.",
            )
        scoring_cfg = load_scoring_config(scoring_path)

        with factory() as session:
            profile = resolve_active_profile(session, active_settings)
        if profile is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Candidate profile.json is not configured and no verified snapshot exists."
                ),
            )

        provider = llm_provider_override
        if payload and payload.use_llm and provider is None:
            try:
                provider = build_llm_provider(active_settings, classification="PUBLIC")
            except ProviderUnavailableError:
                provider = None

        ranked = rank_active_jobs(
            factory,
            profile,
            scoring_cfg,
            use_cache=(True if payload is None else payload.use_cache),
            provider=provider,
        )
        return {
            "ranked_count": len(ranked),
            "cache_hits": sum(1 for item in ranked if item.cache_hit),
        }

    @app.get("/api/jobs/{job_id}")
    def api_get_job(
        job_id: int,
        factory: DbFactory,
    ) -> dict[str, object]:
        with factory() as session:
            profile_ver = current_profile_version(session, active_settings)
            job = session.get(Job, job_id)
            if job is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
            score_info = get_latest_cached_score(session, job.id, profile_ver)
            verdict = score_info[0] if score_info is not None else None
            stale = score_info[1] if score_info is not None else False
            base = serialize_job_summary(job, verdict, stale)
            base["requisition_id"] = job.requisition_id
            base["jd_text"] = job.jd_text
            base["sources"] = [
                {
                    "id": src.id,
                    "provider": src.provider,
                    "board_id": src.board_id,
                    "external_id": src.external_id,
                    "source_url": src.source_url,
                    "active": src.active,
                }
                for src in job.sources
            ]
            return base

    @app.patch("/api/jobs/{job_id}")
    def api_patch_job(
        job_id: int,
        payload: PatchJobRequest,
        factory: DbFactory,
    ) -> dict[str, object]:
        try:
            with factory.begin() as session:
                job = session.get(Job, job_id)
                if job is None:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND, detail="Job not found"
                    )
                if (
                    payload.title is not None
                    or payload.company is not None
                    or payload.location is not None
                    or payload.jd_text is not None
                    or payload.queue_state is not None
                ):
                    job = update_job_metadata(
                        session,
                        job_id,
                        title=payload.title,
                        company=payload.company,
                        location=payload.location,
                        jd_text=payload.jd_text,
                        queue_state=payload.queue_state,
                    )
                if payload.direct_job_url is not None and payload.direct_job_url.strip():
                    job = attach_job_link(
                        session,
                        job_id,
                        payload.direct_job_url,
                        mark_verified=payload.mark_verified,
                        allow_loopback_for_tests=allow_loopback_discovery_for_tests,
                    )
                score_info = get_latest_cached_score(
                    session, job.id, current_profile_version(session, active_settings)
                )
                return serialize_job_summary(
                    job,
                    score_info[0] if score_info else None,
                    score_info[1] if score_info else False,
                )
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except (PolicyViolationError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
            ) from exc

    @app.post("/api/jobs/{keep_id}/merge/{dup_id}")
    def api_merge_jobs(keep_id: int, dup_id: int, factory: DbFactory) -> dict[str, object]:
        try:
            with factory.begin() as session:
                keep = merge_duplicate_jobs(session, keep_job_id=keep_id, duplicate_job_id=dup_id)
                return {"keep_job_id": keep.id, "archived_duplicate_id": dup_id}
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.post("/api/jobs/{job_id}/split-duplicate")
    def api_split_duplicate(job_id: int, factory: DbFactory) -> dict[str, object]:
        try:
            with factory.begin() as session:
                job = split_possible_duplicate(session, job_id)
                return {"job_id": job.id, "possible_duplicate_of_id": job.possible_duplicate_of_id}
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @app.get("/api/sources")
    def api_get_sources(factory: DbFactory) -> dict[str, object]:
        cfg, configured = load_sources_config_or_template(active_settings)
        with factory() as session:
            runs = session.scalars(
                select(DiscoveryRun).order_by(DiscoveryRun.id.desc()).limit(100)
            ).all()
        latest_by_src: dict[str, dict[str, object]] = {}
        for r in runs:
            if r.source_id not in latest_by_src:
                latest_by_src[r.source_id] = {
                    "id": r.id,
                    "status": r.status,
                    "jobs_inserted": r.jobs_inserted,
                    "stop_reason": r.stop_reason,
                    "ended_at": r.ended_at.isoformat() if r.ended_at else None,
                }
        return {
            "configured": configured,
            "sources": [s.model_dump(mode="json") for s in cfg.sources],
            "limits": cfg.limits.model_dump(mode="json"),
            "latest_runs": latest_by_src,
        }

    @app.post("/api/sources")
    def api_save_source(payload: SourceConfig) -> dict[str, object]:
        try:
            cfg = upsert_source_config(active_settings, payload)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return {
            "configured": True,
            "sources": [s.model_dump(mode="json") for s in cfg.sources],
            "limits": cfg.limits.model_dump(mode="json"),
        }

    @app.patch("/api/sources/{source_id}")
    def api_patch_source(source_id: str, payload: SourcePatchRequest) -> dict[str, object]:
        updates = payload.model_dump(exclude_none=True)
        try:
            updated = patch_source_config(active_settings, source_id, updates)
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return updated.model_dump(mode="json")

    @app.put("/api/sources/limits")
    def api_update_source_limits(payload: DiscoveryLimitsConfig) -> dict[str, object]:
        cfg, _ = load_sources_config_or_template(active_settings)
        saved = save_sources_config(active_settings, cfg.model_copy(update={"limits": payload}))
        return {"limits": saved.limits.model_dump(mode="json")}

    @app.get("/api/profile/evidence")
    def api_profile_overview(
        factory: DbFactory,
        status_filter: str | None = Query(default=None, alias="status"),
    ) -> dict[str, object]:
        with factory() as session:
            overview = build_profile_overview(session)
        if status_filter:
            overview["evidence"] = [
                item
                for item in overview["evidence"]  # type: ignore[attr-defined]
                if item["verification_status"] == status_filter
            ]
        return overview

    @app.post("/api/profile/import", status_code=status.HTTP_201_CREATED)
    def api_profile_import(
        payload: ProfileImportRequest,
        factory: DbFactory,
    ) -> dict[str, object]:
        try:
            local_file: Path | None = None
            target_url: str | None = payload.url.strip() if payload.url else None
            if payload.file_name and payload.file_base64:
                local_file = sanitize_uploaded_file(
                    active_settings,
                    source_type=payload.source_type,
                    file_name=payload.file_name,
                    file_base64=payload.file_base64,
                )
            elif payload.content is not None and payload.content.strip():
                local_file = save_pasted_profile_material(
                    active_settings,
                    source_type=payload.source_type,
                    label=payload.label,
                    content=payload.content,
                )
            elif not target_url:
                raise ValueError(
                    "Provide an uploaded file, pasted content, or HTTPS portfolio/GitHub URL."
                )

            resolved_label = (
                (payload.label or "").strip()
                or (Path(payload.file_name).stem if payload.file_name else "")
                or payload.source_type
            )
            report = import_profile_source(
                factory,
                source_type=payload.source_type,
                label=resolved_label,
                local_path=local_file,
                url=target_url,
                client=http_client_override,
            )
            return {
                "source_id": report.source_id,
                "source_type": report.source_type,
                "label": report.label,
                "version": report.version,
                "import_status": report.import_status,
                "reused_unchanged": report.reused_unchanged,
                "proposed_count": report.proposed_count,
                "conflicting_count": report.conflicting_count,
                "warning": report.warning,
            }
        except (OSError, ValueError, RuntimeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
            ) from exc

    @app.post("/api/profile/review")
    def api_profile_review(
        payload: ProfileReviewRequest,
        factory: DbFactory,
    ) -> dict[str, object]:
        try:
            return review_evidence(
                factory,
                approve_ids=payload.approve_ids,
                reject_ids=payload.reject_ids,
                resolve_conflict_keep_id=payload.resolve_conflict_keep_id,
            )
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.post("/api/profile/snapshot")
    def api_profile_snapshot(
        factory: DbFactory,
        payload: ProfileSnapshotRequest | None = None,
    ) -> dict[str, object]:
        prefs = payload.model_dump(mode="json") if payload is not None else None
        snap = build_verified_profile_snapshot(factory, preferences=prefs)
        return {
            "version_number": snap.version_number,
            "master_verified_skills": snap.master_verified_skills,
            "projects": snap.projects,
            "coursework": snap.coursework,
            "resume_coverage": snap.resume_coverage,
            "missing_from_resumes": snap.missing_from_resumes,
        }

    @app.delete("/api/profile/sources/{source_id}")
    def api_delete_profile_source(source_id: int, factory: DbFactory) -> dict[str, int]:
        try:
            return delete_profile_source(factory, source_id)
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @app.get("/api/profile/identity")
    def api_get_profile_identity() -> dict[str, object]:
        return load_local_identity(active_settings).model_dump(mode="json")

    @app.patch("/api/profile/identity")
    def api_patch_profile_identity(payload: LocalIdentityPatchRequest) -> dict[str, object]:
        updates = payload.model_dump(exclude_unset=True)
        try:
            updated = update_local_identity(active_settings, updates)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return updated.model_dump(mode="json")

    @app.get("/api/profile/qa-bank")
    def api_list_qa_bank(factory: DbFactory) -> list[dict[str, object]]:
        items = list_qa_entries(factory)
        return [
            {
                "id": it.id,
                "question_pattern": it.question_pattern,
                "canonical_key": it.canonical_key,
                "answer_text": it.answer_text,
                "scope": it.scope,
                "evidence_ids": it.evidence_ids,
                "approved": it.approved,
            }
            for it in items
        ]

    @app.post("/api/profile/qa-bank", status_code=status.HTTP_201_CREATED)
    def api_upsert_qa_bank(
        payload: QaBankUpsertRequest,
        factory: DbFactory,
    ) -> dict[str, object]:
        try:
            it = upsert_qa_entry(
                factory,
                question_pattern=payload.question_pattern,
                answer_text=payload.answer_text,
                canonical_key=payload.canonical_key,
                scope=payload.scope,
                evidence_ids=payload.evidence_ids,
                approved=payload.approved,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return {
            "id": it.id,
            "question_pattern": it.question_pattern,
            "canonical_key": it.canonical_key,
            "answer_text": it.answer_text,
            "scope": it.scope,
            "evidence_ids": it.evidence_ids,
            "approved": it.approved,
        }

    @app.delete("/api/profile/qa-bank/{entry_id}")
    def api_delete_qa_bank(entry_id: int, factory: DbFactory) -> dict[str, int]:
        try:
            delete_qa_entry(factory, entry_id)
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return {"deleted_id": entry_id}

    @app.post("/api/discovery/runs")
    def api_start_discovery(
        request: Request,
        factory: DbFactory,
        payload: StartDiscoveryRequest | None = None,
    ) -> dict[str, object]:
        worker: DiscoveryWorkerManager = request.app.state.worker
        try:
            return worker.start(
                settings=active_settings,
                session_factory=factory,
                source_id=payload.source_id if payload else None,
                provider_override=llm_provider_override,
                allow_loopback_for_tests=allow_loopback_discovery_for_tests,
                source_runner=discovery_runner,
                sync_for_test=sync_discovery_for_test,
            )
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.get("/api/discovery/runs")
    def api_list_discovery_runs(request: Request, factory: DbFactory) -> dict[str, object]:
        worker: DiscoveryWorkerManager = request.app.state.worker
        with factory() as session:
            return worker.status(session, settings=active_settings)

    @app.get("/api/discovery/runs/{run_id}")
    def api_get_discovery_run(run_id: int, factory: DbFactory) -> dict[str, object]:
        with factory() as session:
            r = session.get(DiscoveryRun, run_id)
            if r is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="Discovery run not found"
                )
            return {
                "id": r.id,
                "source_id": r.source_id,
                "status": r.status,
                "actions_used": r.actions_used,
                "pages_visited": r.pages_visited,
                "detail_reads": r.detail_reads,
                "llm_calls_used": r.llm_calls_used,
                "jobs_inserted": r.jobs_inserted,
                "stop_reason": r.stop_reason,
                "started_at": r.started_at.isoformat() if r.started_at else None,
                "ended_at": r.ended_at.isoformat() if r.ended_at else None,
            }

    @app.post("/api/discovery/runs/{run_id}/cancel")
    @app.post("/api/discovery/cancel")
    def api_cancel_discovery(request: Request, run_id: int | None = None) -> dict[str, object]:
        _ = run_id
        worker: DiscoveryWorkerManager = request.app.state.worker
        return worker.cancel(active_settings)

    @app.post("/api/intake/urls", status_code=status.HTTP_201_CREATED)
    def api_intake_urls(payload: IntakeUrlsRequest, factory: DbFactory) -> dict[str, object]:
        with factory.begin() as session:
            bulk = intake_bulk_urls(
                session,
                payload.urls_text,
                allow_loopback_for_tests=allow_loopback_discovery_for_tests,
                client=http_client_override,
            )
            return {
                "submitted_count": bulk.submitted_count,
                "jobs_created_or_updated": bulk.jobs_created_or_updated,
                "saved_source_reviews": bulk.saved_source_reviews,
                "restricted_count": bulk.restricted_count,
                "items": [
                    {
                        "intake_id": it.intake_id,
                        "status": it.status,
                        "detected_category": it.detected_category,
                        "job_id": it.job_id,
                        "queue_state": it.queue_state,
                        "source_url": it.source_url,
                        "note": it.note,
                    }
                    for it in bulk.items
                ],
            }

    @app.post("/api/intake/post", status_code=status.HTTP_201_CREATED)
    def api_intake_hiring_post(
        payload: IntakeHiringPostRequest,
        factory: DbFactory,
    ) -> dict[str, object]:
        try:
            with factory.begin() as session:
                res = intake_hiring_post(
                    session,
                    text=payload.text,
                    post_url=payload.post_url,
                    company=payload.company,
                    title=payload.title,
                    location=payload.location,
                    provider=llm_provider_override,
                    allow_loopback_for_tests=allow_loopback_discovery_for_tests,
                )
                return {
                    "intake_id": res.intake_id,
                    "status": res.status,
                    "detected_category": res.detected_category,
                    "job_id": res.job_id,
                    "queue_state": res.queue_state,
                    "source_url": res.source_url,
                    "note": res.note,
                }
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.post("/api/intake/paste", status_code=status.HTTP_201_CREATED)
    def api_intake_paste(payload: IntakePasteRequest, factory: DbFactory) -> dict[str, object]:
        try:
            with factory.begin() as session:
                res = intake_pasted_jd(
                    session,
                    company=payload.company,
                    title=payload.title,
                    jd_text=payload.jd_text,
                    direct_job_url=payload.direct_job_url,
                    location=payload.location,
                    allow_loopback_for_tests=allow_loopback_discovery_for_tests,
                )
                return {
                    "intake_id": res.intake_id,
                    "status": res.status,
                    "job_id": res.job_id,
                    "queue_state": res.queue_state,
                    "note": res.note,
                }
        except (PolicyViolationError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
            ) from exc

    @app.get("/api/export")
    def api_export(
        factory: DbFactory,
        fmt: Literal["csv", "json"] = Query(default="csv", alias="format"),
        queue_state: str | None = None,
        eligibility: str | None = None,
        high_fit: bool = False,
    ) -> Response:
        with factory() as session:
            body = build_pii_free_export(
                session,
                active_settings,
                fmt=fmt,
                queue_state=queue_state,
                eligibility=eligibility,
                high_fit=high_fit,
            )
        media = "application/json" if fmt == "json" else "text/csv; charset=utf-8"
        filename = f"jobs_export.{fmt}"
        return Response(
            content=body,
            media_type=media,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.post("/api/jobs/import", status_code=status.HTTP_201_CREATED)
    def api_import_job(
        payload: ImportJobRequest,
        factory: DbFactory,
    ) -> dict[str, object]:
        try:
            job = import_manual_job(
                factory,
                company=payload.company,
                title=payload.title,
                url=payload.url,
                jd_text=payload.jd_text,
                location=payload.location,
            )
        except UnsafeUrlError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        return {
            "id": job.id,
            "company": job.company,
            "title": job.title,
            "triage_status": job.triage_status,
        }

    @app.patch("/api/jobs/{job_id}/triage")
    def api_triage_job(
        job_id: int,
        payload: TriageUpdateRequest,
        factory: DbFactory,
    ) -> dict[str, object]:
        try:
            job = set_job_triage(factory, job_id, payload.triage_status)
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return {"id": job.id, "triage_status": job.triage_status}

    @app.get("/api/applications/worker-status")
    def api_application_worker_status() -> dict[str, object]:
        app_worker: ApplicationWorkerManager = app.state.app_worker
        return app_worker.status()

    @app.get("/api/applications/attempts")
    def api_list_application_attempts(factory: DbFactory) -> list[dict[str, object]]:
        with factory() as session:
            return list_attempts(session)

    @app.get("/api/applications/attempts/{attempt_id}")
    def api_get_application_attempt(attempt_id: int, factory: DbFactory) -> dict[str, object]:
        with factory() as session:
            row = session.get(ApplicationAttempt, attempt_id)
            if row is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"ApplicationAttempt #{attempt_id} not found",
                )
            return serialize_attempt(session, row)

    @app.post("/api/applications/attempts", status_code=status.HTTP_201_CREATED)
    def api_prepare_application_attempt(
        payload: PrepareAttemptRequest,
        factory: DbFactory,
    ) -> dict[str, object]:
        try:
            attempt = prepare_application_attempt(
                factory,
                active_settings,
                job_id=payload.job_id,
                resume_id=payload.resume_id,
                extra_allowed_hosts=payload.extra_allowed_hosts,
                allow_loopback_for_tests=allow_loopback_application_for_tests,
            )
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except (PolicyViolationError, ValueError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        with factory() as session:
            row = session.get(ApplicationAttempt, attempt.id)
            if row is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="ApplicationAttempt not persisted",
                )
            return serialize_attempt(session, row)

    @app.post("/api/applications/attempts/{attempt_id}/run")
    def api_run_application_attempt(
        attempt_id: int,
        factory: DbFactory,
        payload: RunAttemptRequest | None = None,
    ) -> dict[str, object]:
        if not active_settings.enable_form_assistant:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Form assistant is disabled (JOB_ENGINE_ENABLE_FORM_ASSISTANT=false).",
            )
        app_worker: ApplicationWorkerManager = app.state.app_worker
        with factory() as session:
            row = session.get(ApplicationAttempt, attempt_id)
            if row is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"ApplicationAttempt #{attempt_id} not found",
                )
            active_profile = resolve_active_profile(session, active_settings)
            if active_profile is None:
                from app.dashboard_service import empty_profile_stub

                active_profile = empty_profile_stub()
                from app.application.service import merge_identity_into_profile

                active_profile = merge_identity_into_profile(active_profile, active_settings)

        req_headless = payload.headless if payload is not None else False
        try:
            state = app_worker.start(
                attempt_id=attempt_id,
                session_factory=factory,
                settings=active_settings,
                profile=active_profile,
                headless=req_headless,
                llm_provider=llm_provider_override,
                runner_fn=application_runner,
                sync_for_test=sync_application_for_test,
                allow_loopback_for_tests=allow_loopback_application_for_tests,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        return state

    @app.post("/api/applications/attempts/{attempt_id}/approve-fields")
    def api_approve_attempt_fields(
        attempt_id: int,
        payload: ApproveAttemptFieldsRequest,
        factory: DbFactory,
    ) -> dict[str, object]:
        decisions = [
            FieldApprovalDecision(
                field_fill_id=d.field_fill_id,
                decision=d.decision,
                approved_value=d.approved_value,
            )
            for d in payload.decisions
        ]
        try:
            approve_attempt_fields(factory, attempt_id, decisions)
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        with factory() as session:
            row = session.get(ApplicationAttempt, attempt_id)
            if row is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
            return serialize_attempt(session, row)

    @app.post("/api/applications/attempts/{attempt_id}/confirm-submitted")
    def api_confirm_attempt_submitted(
        attempt_id: int,
        payload: ConfirmSubmittedRequest,
        factory: DbFactory,
    ) -> dict[str, object]:
        try:
            res = confirm_application_submitted(
                factory,
                attempt_id,
                confirmed=payload.confirmed,
                submitted_at=payload.submitted_at,
            )
        except DuplicateApplicationError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return {
            "application_id": res.application_id,
            "job_id": res.job_id,
            "recruitment_status": res.recruitment_status,
            "submitted_resume_id": res.submitted_resume_id,
            "warnings": res.warnings,
        }

    @app.post("/api/applications/attempts/{attempt_id}/abort")
    def api_abort_attempt(attempt_id: int, factory: DbFactory) -> dict[str, object]:
        app_worker: ApplicationWorkerManager = app.state.app_worker
        app_worker.request_abort(active_settings)
        try:
            return abort_application_attempt(factory, attempt_id)
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.get("/api/applications")
    def api_list_applications(
        factory: DbFactory,
    ) -> list[dict[str, object]]:
        with factory() as session:
            apps = session.scalars(select(Application).order_by(Application.id.desc())).all()
            resume_labels = {
                r.id: f"{r.label} ({r.version})" for r in session.scalars(select(Resume)).all()
            }
            out: list[dict[str, object]] = []
            for app_row in apps:
                flags = compute_application_flags(app_row)
                out.append(
                    {
                        "id": app_row.id,
                        "job_id": app_row.job_id,
                        "submitted_resume_id": app_row.submitted_resume_id,
                        "submitted_resume_label": (
                            resume_labels.get(app_row.submitted_resume_id)
                            if app_row.submitted_resume_id is not None
                            else None
                        ),
                        "company_snapshot": app_row.company_snapshot,
                        "title_snapshot": app_row.title_snapshot,
                        "recruitment_status": app_row.recruitment_status,
                        "submitted_at": (
                            app_row.submitted_at.isoformat() if app_row.submitted_at else None
                        ),
                        "confirmation_type": app_row.confirmation_type,
                        "follow_up_due": flags.follow_up_due,
                        "likely_inactive": flags.likely_inactive,
                        "days_since_activity": flags.days_since_activity,
                        "events": [
                            {
                                "id": ev.id,
                                "event_type": ev.event_type,
                                "summary": ev.summary,
                                "source": ev.source,
                                "recorded_at": ev.recorded_at.isoformat(),
                            }
                            for ev in sorted(app_row.events, key=lambda e: e.id)
                        ],
                    }
                )
            return out

    @app.post("/api/applications", status_code=status.HTTP_201_CREATED)
    def api_create_application(
        payload: CreateApplicationRequest,
        factory: DbFactory,
    ) -> dict[str, object]:
        try:
            res = record_manual_application(
                factory,
                job_id=payload.job_id,
                confirmed=payload.confirmed,
                submitted_resume_id=payload.submitted_resume_id,
                submitted_at=payload.submitted_at,
                allow_reapply=payload.allow_reapply,
            )
        except DuplicateApplicationError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        return {
            "application_id": res.application_id,
            "job_id": res.job_id,
            "recruitment_status": res.recruitment_status,
            "submitted_resume_id": res.submitted_resume_id,
            "warnings": res.warnings,
        }

    @app.post("/api/applications/{application_id}/events", status_code=status.HTTP_201_CREATED)
    def api_add_application_event(
        application_id: int,
        payload: CreateApplicationEventRequest,
        factory: DbFactory,
    ) -> dict[str, object]:
        try:
            app_row, ev, created = add_application_event(
                factory,
                application_id=application_id,
                event_type=payload.event_type,
                summary=payload.summary,
                new_status=payload.new_status,
                occurred_at=payload.occurred_at,
                source="manual_api",
                event_key=payload.event_key,
            )
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        return {
            "application_id": app_row.id,
            "recruitment_status": app_row.recruitment_status,
            "event_id": ev.id,
            "created": created,
        }

    @app.get("/api/inbox/review")
    def api_list_inbox_review(
        factory: DbFactory,
        review_state: str | None = "PENDING",
    ) -> list[dict[str, object]]:
        items = list_inbox_review_items(factory, review_state=review_state)
        return [
            {
                "id": item.id,
                "gmail_message_id": item.gmail_message_id,
                "thread_id": item.thread_id,
                "received_at": item.received_at.isoformat(),
                "sender": item.sender,
                "subject": item.subject,
                "classification": item.classification,
                "review_state": item.review_state,
                "matched_application_id": item.matched_application_id,
                "proposal": item.proposal.model_dump(mode="json"),
            }
            for item in items
        ]

    @app.patch("/api/inbox/review/{email_id}")
    def api_resolve_inbox_item(
        email_id: int,
        payload: ResolveInboxRequest,
        factory: DbFactory,
    ) -> dict[str, object]:
        try:
            res = resolve_inbox_item(
                factory,
                email_id,
                action=payload.action,
                target_application_id=payload.target_application_id,
                override_status=payload.override_status,
                create_off_system=payload.create_off_system,
                off_system_company=payload.off_system_company,
                off_system_title=payload.off_system_title,
            )
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        return {
            "email_id": res.email_id,
            "review_state": res.review_state,
            "application_id": res.application_id,
            "created_off_system_application": res.created_off_system_application,
            "warnings": res.warnings,
        }

    @app.get("/api/tasks")
    def api_list_tasks(
        factory: DbFactory,
        open_only: bool = True,
    ) -> list[dict[str, object]]:
        tasks = list_tasks_sorted(factory, open_only=open_only)
        return [
            {
                "id": t.id,
                "application_id": t.application_id,
                "task_type": t.task_type,
                "title": t.title,
                "due_at": t.due_at.isoformat() if t.due_at else None,
                "timezone": t.timezone,
                "status": t.status,
                "event_id": t.event_id,
            }
            for t in tasks
        ]

    @app.patch("/api/tasks/{task_id}")
    def api_update_task(
        task_id: int,
        payload: UpdateTaskRequest,
        factory: DbFactory,
    ) -> dict[str, object]:
        try:
            task = update_task_status(factory, task_id, payload.status)
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return {"id": task.id, "status": task.status}

    @app.get("/api/email-drafts")
    def api_list_email_drafts(factory: DbFactory) -> list[dict[str, object]]:
        return list_email_drafts(factory)

    @app.post("/api/email-drafts/generate", status_code=status.HTTP_201_CREATED)
    def api_generate_email_draft(
        payload: EmailDraftGenerateRequest,
        factory: DbFactory,
    ) -> dict[str, object]:
        with factory() as session:
            active_profile = resolve_active_profile(session, active_settings)
            if active_profile is None:
                from app.application.service import merge_identity_into_profile
                from app.dashboard_service import empty_profile_stub

                active_profile = merge_identity_into_profile(empty_profile_stub(), active_settings)

        draft_provider = llm_provider_override
        if draft_provider is None and active_settings.enable_local_llm:
            try:
                draft_provider = build_llm_provider(active_settings, classification="PRIVATE")
            except ProviderUnavailableError:
                draft_provider = None

        try:
            return generate_and_persist_draft(
                factory,
                active_settings,
                recipient_email=payload.recipient_email,
                profile=active_profile,
                job_id=payload.job_id,
                resume_id=payload.resume_id,
                company=payload.company,
                role_title=payload.role_title,
                job_description=payload.job_description,
                tone=payload.tone,
                provider=draft_provider,
                save_to_gmail_now=payload.save_to_gmail,
                http_client=http_client_override,
            )
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except GmailAuthError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except (PolicyViolationError, ValueError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.patch("/api/email-drafts/{draft_id}")
    def api_patch_email_draft(
        draft_id: int,
        payload: EmailDraftPatchRequest,
        factory: DbFactory,
    ) -> dict[str, object]:
        try:
            return update_email_draft(
                factory,
                draft_id,
                recipient_email=payload.recipient_email,
                subject=payload.subject,
                body_text=payload.body_text,
                resume_id=payload.resume_id,
                clear_resume=payload.clear_resume,
            )
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.post("/api/email-drafts/{draft_id}/save-to-gmail")
    def api_save_email_draft_to_gmail(
        draft_id: int,
        factory: DbFactory,
    ) -> dict[str, object]:
        with factory() as session:
            active_profile = resolve_active_profile(session, active_settings)
        try:
            return save_existing_draft_to_gmail(
                factory,
                active_settings,
                draft_id=draft_id,
                profile=active_profile,
                http_client=http_client_override,
            )
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except (GmailAuthError, PolicyViolationError, ValueError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.delete("/api/email-drafts/{draft_id}")
    def api_delete_email_draft(draft_id: int, factory: DbFactory) -> dict[str, int]:
        try:
            delete_email_draft(factory, draft_id)
        except LookupError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return {"deleted_id": draft_id}

    @app.get("/api/gmail/oauth/status")
    def api_gmail_oauth_status() -> dict[str, object]:
        return get_gmail_oauth_status(active_settings)

    @app.post("/api/gmail/oauth/client")
    def api_save_gmail_oauth_client(payload: GmailOAuthClientRequest) -> dict[str, object]:
        try:
            return save_gmail_oauth_client(
                active_settings,
                client_id=payload.client_id,
                client_secret=payload.client_secret,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.post("/api/gmail/oauth/start")
    def api_start_gmail_oauth() -> dict[str, str]:
        try:
            auth_url = start_gmail_oauth_loopback(active_settings)
            return {"auth_url": auth_url}
        except GmailAuthError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    @app.post("/api/gmail/oauth/disconnect")
    def api_disconnect_gmail_oauth() -> dict[str, object]:
        return disconnect_gmail_oauth(active_settings)

    index_html = resolved_dist / "index.html"
    if resolved_dist.is_dir() and index_html.is_file():
        assets_dir = resolved_dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> FileResponse:
            if full_path.startswith("api/") or full_path == "api":
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
            return FileResponse(index_html)

    return app


app = create_app()
