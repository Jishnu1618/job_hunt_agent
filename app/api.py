"""Local loopback FastAPI application with Host, Origin, session/Bearer, and CSRF guards."""

from __future__ import annotations

import hmac
import secrets
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db import create_session_factory, create_sqlite_engine
from app.discovery.manual import UnsafeUrlError
from app.discovery.service import import_manual_job, list_jobs
from app.inbox import list_inbox_review_items, resolve_inbox_item
from app.models import Application, Job, Resume
from app.profile import validate_profile_file
from app.ranking import load_scoring_config
from app.schemas import TriageStatus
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


def _current_profile_version(settings: AppSettings) -> int:
    if settings.profile_path is None or not settings.profile_path.is_file():
        return 1
    validation = validate_profile_file(settings.profile_path, resumes_dir=settings.resumes_dir)
    if validation.profile is not None:
        return validation.profile.profile_version
    return 1


def create_app(
    settings: AppSettings | None = None,
    *,
    api_token: str | None = None,
    csrf_token: str | None = None,
    frontend_dist_dir: Path | None = None,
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
        db_ready = getattr(request.app.state, "session_factory", None) is not None
        profile_ready = bool(
            active_settings.profile_path is not None and active_settings.profile_path.is_file()
        )
        scoring_ready = (active_settings.config_dir / "scoring.yaml").is_file()
        return {
            "status": "ok",
            "database_ready": db_ready,
            "profile_ready": profile_ready,
            "scoring_ready": scoring_ready,
            "config": active_settings.safe_summary(),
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
        limit: int = Query(default=50, ge=1, le=200),
    ) -> list[dict[str, object]]:
        rows = list_jobs(
            factory,
            active_only=active_only,
            triage_status=triage_status,
            limit=limit,
        )
        profile_ver = _current_profile_version(active_settings)
        with factory() as session:
            enriched: list[dict[str, object]] = []
            for r in rows:
                score_info = get_latest_cached_score(session, r.id, profile_ver)
                verdict_dict = None
                stale = False
                if score_info is not None:
                    verdict, stale = score_info
                    verdict_dict = {
                        "eligibility": verdict.eligibility,
                        "score": verdict.score,
                        "recommended_resume_id": verdict.recommended_resume_id,
                        "matched_skills": verdict.matched_skills,
                        "missing_required_skills": verdict.missing_required_skills,
                        "unknowns": verdict.unknowns,
                        "hard_blockers": verdict.hard_blockers,
                        "rationale": verdict.rationale,
                        "stale": stale,
                    }
                enriched.append(
                    {
                        "id": r.id,
                        "company": r.company,
                        "title": r.title,
                        "location": r.location,
                        "remote_type": r.remote_type,
                        "triage_status": r.triage_status,
                        "active": r.active,
                        "possible_duplicate_of_id": r.possible_duplicate_of_id,
                        "canonical_url": r.canonical_url,
                        "latest_score": verdict_dict,
                    }
                )
            return enriched

    @app.post("/api/jobs/rank")
    def api_rank_jobs(factory: DbFactory) -> dict[str, object]:
        profile_path = active_settings.profile_path
        scoring_path = active_settings.config_dir / "scoring.yaml"
        if profile_path is None or not profile_path.is_file():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Candidate profile.json is not configured in config_dir.",
            )
        validation = validate_profile_file(profile_path, resumes_dir=active_settings.resumes_dir)
        if not validation.valid or validation.profile is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid candidate profile: {'; '.join(validation.errors)}",
            )
        if not scoring_path.is_file():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="scoring.yaml not found in config_dir.",
            )
        scoring_cfg = load_scoring_config(scoring_path)
        ranked = rank_active_jobs(factory, validation.profile, scoring_cfg)
        return {
            "ranked_count": len(ranked),
            "cache_hits": sum(1 for item in ranked if item.cache_hit),
        }

    @app.get("/api/jobs/{job_id}")
    def api_get_job(
        job_id: int,
        factory: DbFactory,
    ) -> dict[str, object]:
        profile_ver = _current_profile_version(active_settings)
        with factory() as session:
            job = session.get(Job, job_id)
            if job is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
            score_info = get_latest_cached_score(session, job.id, profile_ver)
            return {
                "id": job.id,
                "company": job.company,
                "title": job.title,
                "location": job.location,
                "canonical_url": job.canonical_url,
                "requisition_id": job.requisition_id,
                "jd_text": job.jd_text,
                "remote_type": job.remote_type,
                "triage_status": job.triage_status,
                "active": job.active,
                "possible_duplicate_of_id": job.possible_duplicate_of_id,
                "sources": [
                    {
                        "id": src.id,
                        "provider": src.provider,
                        "board_id": src.board_id,
                        "external_id": src.external_id,
                        "source_url": src.source_url,
                        "active": src.active,
                    }
                    for src in job.sources
                ],
                "latest_score": (
                    {**score_info[0].model_dump(), "stale": score_info[1]}
                    if score_info is not None
                    else None
                ),
            }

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
