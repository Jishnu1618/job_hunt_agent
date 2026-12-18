"""Shared service helpers for HITL application attempts, local identity, and worker control (A4)."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.application.agent import ApplicationRunReport, run_application_agent
from app.llm import LLMProvider, ProviderUnavailableError, build_llm_provider
from app.models import ApplicationAttempt, Job, Resume, utc_now
from app.profile.validator import (
    CandidateProfile,
    ProfileIdentity,
    save_profile_atomic,
    validate_profile_file,
)
from app.settings import AppSettings


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, path)


def _local_identity_path(settings: AppSettings) -> Path:
    return settings.data_dir / "local_identity.json"


def load_local_identity(settings: AppSettings) -> ProfileIdentity:
    """Load extended private form identity from profile.json or data_dir/local_identity.json."""
    base = ProfileIdentity(name="Local Owner", email="local@owner.invalid")
    if settings.profile_path is not None and settings.profile_path.is_file():
        validation = validate_profile_file(settings.profile_path, resumes_dir=settings.resumes_dir)
        if validation.valid and validation.profile is not None:
            base = validation.profile.identity

    local_path = _local_identity_path(settings)
    if local_path.is_file():
        try:
            raw = json.loads(local_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                merged = {**base.model_dump(mode="json"), **raw}
                return ProfileIdentity.model_validate(merged)
        except (OSError, ValueError):
            pass
    return base


def update_local_identity(settings: AppSettings, updates: dict[str, Any]) -> ProfileIdentity:
    """Validate and atomically save extended private form identity fields locally."""
    current = load_local_identity(settings)
    merged_dict = {**current.model_dump(mode="json"), **updates}
    validated = ProfileIdentity.model_validate(merged_dict)

    _atomic_write_json(_local_identity_path(settings), validated.model_dump(mode="json"))

    if settings.profile_path is not None and settings.profile_path.is_file():
        validation = validate_profile_file(settings.profile_path, resumes_dir=settings.resumes_dir)
        if validation.valid and validation.profile is not None:
            updated_profile = validation.profile.model_copy(update={"identity": validated})
            save_profile_atomic(updated_profile, settings.profile_path)

    return validated


def merge_identity_into_profile(
    profile: CandidateProfile, settings: AppSettings
) -> CandidateProfile:
    """Apply saved local_identity.json overrides cleanly onto a CandidateProfile."""
    local_path = _local_identity_path(settings)
    if not local_path.is_file():
        return profile
    identity = load_local_identity(settings)
    return profile.model_copy(update={"identity": identity})


def serialize_attempt(session: Session, attempt: ApplicationAttempt) -> dict[str, Any]:
    """Serialize one ApplicationAttempt along with its mapped/pending field fills."""
    job = session.get(Job, attempt.job_id)
    resume = session.get(Resume, attempt.resume_id) if attempt.resume_id is not None else None
    try:
        allowed_hosts = json.loads(attempt.allowed_hosts_json or "[]")
    except ValueError:
        allowed_hosts = []
    try:
        history = json.loads(attempt.history_json or "[]")
    except ValueError:
        history = []

    fields_out: list[dict[str, Any]] = []
    for f in sorted(attempt.fields, key=lambda item: (item.page_step, item.id)):
        try:
            ev_ids = json.loads(f.evidence_ids_json or "[]")
        except ValueError:
            ev_ids = []
        fields_out.append(
            {
                "id": f.id,
                "page_step": f.page_step,
                "element_id": f.element_id,
                "field_key": f.field_key,
                "field_label": f.field_label,
                "field_kind": f.field_kind,
                "source_type": f.source_type,
                "evidence_ids": ev_ids,
                "proposed_value": f.proposed_value,
                "approved_value": f.approved_value,
                "approval_status": f.approval_status,
                "fill_status": f.fill_status,
                "error_message": f.error_message,
            }
        )

    return {
        "id": attempt.id,
        "job_id": attempt.job_id,
        "job_title": job.title if job is not None else "",
        "job_company": job.company if job is not None else "",
        "resume_id": attempt.resume_id,
        "resume_label": f"{resume.label} ({resume.version})" if resume is not None else None,
        "target_url": attempt.target_url,
        "allowed_hosts": allowed_hosts,
        "status": attempt.status,
        "current_page_url": attempt.current_page_url,
        "wizard_step": attempt.wizard_step,
        "actions_used": attempt.actions_used,
        "llm_calls_used": attempt.llm_calls_used,
        "stop_reason": attempt.stop_reason,
        "human_reason": attempt.human_reason,
        "history": history,
        "confirmed_application_id": attempt.confirmed_application_id,
        "started_at": attempt.started_at.isoformat() if attempt.started_at else None,
        "ended_at": attempt.ended_at.isoformat() if attempt.ended_at else None,
        "updated_at": attempt.updated_at.isoformat() if attempt.updated_at else None,
        "fields": fields_out,
    }


def list_attempts(session: Session, *, limit: int = 30) -> list[dict[str, Any]]:
    """List application attempts ordered most-recent first."""
    rows = session.scalars(
        select(ApplicationAttempt).order_by(ApplicationAttempt.id.desc()).limit(limit)
    ).all()
    return [serialize_attempt(session, row) for row in rows]


def abort_application_attempt(
    session_factory: sessionmaker[Session],
    attempt_id: int,
    *,
    reason: str = "owner_aborted",
) -> dict[str, Any]:
    """Transition an ApplicationAttempt cleanly to aborted without submitting."""
    with session_factory.begin() as session:
        row = session.get(ApplicationAttempt, attempt_id)
        if row is None:
            raise LookupError(f"ApplicationAttempt #{attempt_id} not found")
        if row.status == "submitted_confirmed":
            raise ValueError(f"Attempt #{attempt_id} is already confirmed submitted.")
        now = utc_now()
        row.status = "aborted"
        row.stop_reason = reason[:160]
        row.ended_at = now
        row.updated_at = now
        session.flush()
        return serialize_attempt(session, row)


class ApplicationWorkerManager:
    """Thread-safe single-active-run controller for HITL application browser sessions."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active = False
        self._attempt_id: int | None = None
        self._last_error: str | None = None
        self._last_summary: dict[str, Any] | None = None
        self._cancel_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(
        self,
        *,
        attempt_id: int,
        session_factory: sessionmaker[Session],
        settings: AppSettings,
        profile: CandidateProfile,
        headless: bool = False,
        llm_provider: LLMProvider | None = None,
        runner_fn: Any | None = None,
        sync_for_test: bool = False,
        allow_loopback_for_tests: bool = False,
    ) -> dict[str, Any]:
        """Start one bounded application session, rejecting concurrent browser runs."""
        with self._lock:
            if self._active:
                raise RuntimeError(
                    f"Application worker already active for attempt #{self._attempt_id}."
                )
            self._active = True
            self._attempt_id = attempt_id
            self._last_error = None
            self._cancel_event.clear()

        if settings.kill_switch_path is not None and settings.kill_switch_path.is_file():
            settings.kill_switch_path.unlink(missing_ok=True)

        def _execute() -> None:
            try:
                active_provider = llm_provider
                if active_provider is None:
                    try:
                        active_provider = build_llm_provider("ollama", settings)
                    except ProviderUnavailableError:
                        # If local LLM isn't configured, degrade cleanly inside runner/mapper.
                        if runner_fn is None:
                            raise

                if runner_fn is not None:
                    report = runner_fn(
                        settings=settings,
                        session_factory=session_factory,
                        attempt_id=attempt_id,
                        profile=profile,
                        provider=active_provider,
                        headless=headless,
                        allow_loopback_for_tests=allow_loopback_for_tests,
                        cancel_check=self._cancel_event.is_set,
                    )
                else:
                    if active_provider is None:
                        raise ProviderUnavailableError(
                            "Local Ollama provider is disabled or unavailable."
                        )
                    report = run_application_agent(
                        settings=settings,
                        session_factory=session_factory,
                        attempt_id=attempt_id,
                        profile=profile,
                        provider=active_provider,
                        headless=headless,
                        allow_loopback_for_tests=allow_loopback_for_tests,
                        cancel_check=self._cancel_event.is_set,
                    )
                if isinstance(report, ApplicationRunReport):
                    summary = {
                        "attempt_id": report.attempt_id,
                        "status": report.status,
                        "stop_reason": report.stop_reason,
                        "human_reason": report.human_reason,
                        "wizard_step": report.wizard_step,
                        "filled_count": report.filled_count,
                        "pending_approval_count": report.pending_approval_count,
                    }
                else:
                    summary = dict(report)
                with self._lock:
                    self._last_summary = summary
            except Exception as exc:
                with self._lock:
                    self._last_error = f"{type(exc).__name__}: {exc}"
            finally:
                with self._lock:
                    self._active = False

        if sync_for_test:
            _execute()
        else:
            thread = threading.Thread(target=_execute, daemon=True)
            with self._lock:
                self._thread = thread
            thread.start()

        with self._lock:
            return {
                "active": self._active,
                "attempt_id": self._attempt_id,
                "last_summary": self._last_summary,
                "last_error": self._last_error,
            }

    def request_abort(self, settings: AppSettings) -> None:
        """Signal cooperative cancellation to an active application browser loop."""
        self._cancel_event.set()
        if settings.kill_switch_path is not None:
            settings.kill_switch_path.parent.mkdir(parents=True, exist_ok=True)
            settings.kill_switch_path.write_text("application_aborted", encoding="utf-8")

    def status(self) -> dict[str, Any]:
        """Return live worker execution state."""
        with self._lock:
            return {
                "active": self._active,
                "attempt_id": self._attempt_id,
                "last_error": self._last_error,
                "last_summary": self._last_summary,
            }
