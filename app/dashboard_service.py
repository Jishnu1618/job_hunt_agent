"""M5 dashboard backend helpers: sources YAML, safe uploads, worker state, and PII-free export."""

from __future__ import annotations

import base64
import csv
import io
import json
import os
import re
import threading
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.discovery.agent import BrowserDiscoveryReport, run_browser_discovery
from app.discovery.scheduler import (
    MultiSourceRunReport,
    reconcile_stale_running_runs,
    run_multi_source_discovery,
)
from app.llm import LLMProvider, ProviderUnavailableError, build_llm_provider, get_quota_summary
from app.models import (
    DiscoveryRun,
    Job,
    ManualIntakeItem,
    ProfileEvidence,
    ProfileSource,
    ProfileVersion,
    Resume,
)
from app.profile import (
    CandidateProfile,
    load_candidate_profile_from_snapshot,
    validate_profile_file,
)
from app.profile.validator import (
    ProfileEducation,
    ProfileIdentity,
    ProfilePreferences,
)
from app.ranking import RankingVerdict
from app.schemas import SourceConfig, SourcesFileConfig
from app.settings import AppSettings
from app.tracking import get_latest_cached_score

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_ALLOWED_UPLOAD_EXTS = frozenset({".pdf", ".docx", ".txt", ".md", ".csv"})
_MAX_UPLOAD_BYTES = 10 * 1024 * 1024


def current_profile_version(session: Session | None, settings: AppSettings) -> int:
    """Resolve active profile_version from profile.json or latest DB ProfileVersion."""
    if settings.profile_path is not None and settings.profile_path.is_file():
        validation = validate_profile_file(settings.profile_path, resumes_dir=settings.resumes_dir)
        if validation.profile is not None:
            return validation.profile.profile_version
    if session is not None:
        latest = session.scalar(
            select(ProfileVersion.version_number).order_by(
                ProfileVersion.version_number.desc(), ProfileVersion.id.desc()
            )
        )
        if latest is not None:
            return int(latest)
    return 1


def resolve_active_profile(session: Session, settings: AppSettings) -> CandidateProfile | None:
    """Load CandidateProfile from profile.json or verified DB snapshot, plus local identity."""
    from app.application.service import merge_identity_into_profile

    base: CandidateProfile | None = None
    if settings.profile_path is not None and settings.profile_path.is_file():
        validation = validate_profile_file(settings.profile_path, resumes_dir=settings.resumes_dir)
        if validation.valid and validation.profile is not None:
            base = validation.profile
    if base is None:
        base = load_candidate_profile_from_snapshot(session)
    if base is not None:
        return merge_identity_into_profile(base, settings)
    return None


def empty_profile_stub() -> CandidateProfile:
    """Return a minimal local placeholder when starting discovery before profile snapshot."""
    return CandidateProfile(
        schema_version=1,
        profile_version=1,
        identity=ProfileIdentity(name="Local Owner", email="local@owner.invalid"),
        education=ProfileEducation(degree="Unspecified"),
        preferences=ProfilePreferences(),
    )


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(text, encoding="utf-8")
    os.replace(tmp_path, path)


def load_sources_config_or_template(settings: AppSettings) -> tuple[SourcesFileConfig, bool]:
    """Load sources.yaml if present, else read-only sources.example.yaml template."""
    target = settings.sources_path
    if target is not None and target.is_file():
        raw = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
        return SourcesFileConfig.model_validate(raw), True

    template = settings.config_dir / "sources.example.yaml"
    if template.is_file():
        raw = yaml.safe_load(template.read_text(encoding="utf-8")) or {}
        return SourcesFileConfig.model_validate(raw), False

    return SourcesFileConfig(), False


def save_sources_config(settings: AppSettings, cfg: SourcesFileConfig) -> SourcesFileConfig:
    """Validate and atomically persist SourcesFileConfig into settings.sources_path."""
    if settings.sources_path is None:
        raise ValueError("sources_path is not configured.")
    serialized = yaml.safe_dump(cfg.model_dump(mode="json"), sort_keys=False)
    _atomic_write_text(settings.sources_path, serialized)
    return cfg


def upsert_source_config(settings: AppSettings, entry: SourceConfig) -> SourcesFileConfig:
    """Create or update one SourceConfig entry in sources.yaml."""
    cfg, _configured = load_sources_config_or_template(settings)
    updated = [s for s in cfg.sources if s.id != entry.id]
    updated.append(entry)
    next_cfg = cfg.model_copy(update={"sources": updated})
    return save_sources_config(settings, next_cfg)


def patch_source_config(
    settings: AppSettings,
    source_id: str,
    updates: dict[str, Any],
) -> SourceConfig:
    """Apply typed partial updates to one source in sources.yaml."""
    cfg, _ = load_sources_config_or_template(settings)
    found: SourceConfig | None = None
    next_sources: list[SourceConfig] = []
    for src in cfg.sources:
        if src.id == source_id:
            found = src.model_copy(update=updates)
            next_sources.append(found)
        else:
            next_sources.append(src)
    if found is None:
        raise LookupError(f"Source '{source_id}' not found.")
    save_sources_config(settings, cfg.model_copy(update={"sources": next_sources}))
    return found


def sanitize_uploaded_file(
    settings: AppSettings,
    *,
    source_type: str,
    file_name: str,
    file_base64: str,
) -> Path:
    """Decode and store an owner-uploaded profile document strictly inside managed runtime dirs."""
    clean_name = _SAFE_NAME_RE.sub("_", Path(file_name).name).strip("._") or "upload.txt"
    ext = Path(clean_name).suffix.lower()
    if ext not in _ALLOWED_UPLOAD_EXTS:
        raise ValueError(
            f"Unsupported upload extension {ext!r}; allowed: {sorted(_ALLOWED_UPLOAD_EXTS)}"
        )
    try:
        raw_bytes = base64.b64decode(file_base64.encode("ascii"), validate=True)
    except ValueError as exc:
        raise ValueError("Invalid base64 upload payload.") from exc
    if len(raw_bytes) > _MAX_UPLOAD_BYTES:
        raise ValueError("Uploaded file exceeds 10 MB limit.")

    target_dir = (
        settings.resumes_dir if source_type == "resume" else (settings.data_dir / "profile_uploads")
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = (target_dir / clean_name).resolve()
    dest.write_bytes(raw_bytes)
    return dest


def save_pasted_profile_material(
    settings: AppSettings,
    *,
    source_type: str,
    label: str | None,
    content: str,
) -> Path:
    """Persist pasted profile text cleanly inside managed data_dir/profile_uploads."""
    cleaned = content.strip()
    if not cleaned:
        raise ValueError("Pasted profile content must not be empty.")
    safe_label = _SAFE_NAME_RE.sub("_", (label or source_type).strip()).strip("._") or source_type
    target_dir = settings.data_dir / "profile_uploads"
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = (target_dir / f"{safe_label}.txt").resolve()
    dest.write_text(cleaned, encoding="utf-8")
    return dest


def build_profile_overview(session: Session) -> dict[str, object]:
    """Return profile sources, evidence items, resume inventory, and latest snapshot."""
    sources = session.scalars(select(ProfileSource).order_by(ProfileSource.id.desc())).all()
    source_map = {s.id: s for s in sources}
    ev_rows = session.scalars(select(ProfileEvidence).order_by(ProfileEvidence.id.asc())).all()
    resumes = session.scalars(select(Resume).order_by(Resume.label, Resume.version)).all()
    latest = session.scalar(
        select(ProfileVersion).order_by(
            ProfileVersion.version_number.desc(), ProfileVersion.id.desc()
        )
    )
    snapshot = None
    if latest is not None:
        snapshot = {
            "version_number": latest.version_number,
            "created_at": latest.created_at.isoformat(),
            "snapshot": json.loads(latest.snapshot_json),
            "preferences": json.loads(latest.preferences_json or "{}"),
        }

    return {
        "sources": [
            {
                "id": s.id,
                "source_type": s.source_type,
                "label": s.label,
                "version": s.version,
                "import_status": s.import_status,
                "created_at": s.created_at.isoformat(),
            }
            for s in sources
        ],
        "evidence": [
            {
                "id": ev.id,
                "source_id": ev.source_id,
                "source_type": source_map[ev.source_id].source_type
                if ev.source_id in source_map
                else "unknown",
                "source_label": source_map[ev.source_id].label
                if ev.source_id in source_map
                else "unknown",
                "fact_type": ev.fact_type,
                "fact_value": ev.fact_value,
                "context": ev.context,
                "locator": ev.locator,
                "excerpt": ev.excerpt,
                "verification_status": ev.verification_status,
            }
            for ev in ev_rows
        ],
        "resumes": [
            {
                "id": r.id,
                "label": r.label,
                "version": r.version,
                "active": r.active,
                "skill_tags": json.loads(r.skill_tags_json or "[]"),
                "evidence_ids": json.loads(r.evidence_ids_json or "[]"),
            }
            for r in resumes
        ],
        "latest_snapshot": snapshot,
    }


def serialize_job_summary(
    job: Job,
    verdict: RankingVerdict | None,
    stale: bool,
) -> dict[str, object]:
    """Serialize Job + RankingVerdict cleanly for dashboard list/detail views."""
    verdict_dict = None
    if verdict is not None:
        verdict_dict = {
            **verdict.model_dump(mode="json"),
            "stale": stale,
        }
    try:
        missing_fields = json.loads(job.missing_fields_json or "[]")
    except ValueError:
        missing_fields = []

    return {
        "id": job.id,
        "company": job.company,
        "title": job.title,
        "location": job.location,
        "remote_type": job.remote_type,
        "triage_status": job.triage_status,
        "queue_state": job.queue_state,
        "direct_job_url": job.direct_job_url,
        "post_url": job.post_url,
        "link_verification_state": job.link_verification_state,
        "missing_fields": missing_fields,
        "source_kind": job.source_kind,
        "active": job.active,
        "possible_duplicate_of_id": job.possible_duplicate_of_id,
        "canonical_url": job.canonical_url,
        "posted_at": job.posted_at.isoformat() if job.posted_at else None,
        "last_seen_at": job.last_seen_at.isoformat() if job.last_seen_at else None,
        "latest_score": verdict_dict,
    }


def build_pii_free_export(
    session: Session,
    settings: AppSettings,
    *,
    fmt: str = "csv",
    queue_state: str | None = None,
    eligibility: str | None = None,
    high_fit: bool = False,
) -> str:
    """Export ranked/discovered job records without any candidate PII or local paths."""
    profile_ver = current_profile_version(session, settings)
    stmt = select(Job).where(Job.active.is_(True)).order_by(Job.id.desc())
    if queue_state:
        stmt = stmt.where(Job.queue_state == queue_state)
    jobs = session.scalars(stmt).all()

    rows: list[dict[str, Any]] = []
    for job in jobs:
        score_info = get_latest_cached_score(session, job.id, profile_ver)
        verdict = score_info[0] if score_info is not None else None
        if eligibility and (verdict is None or verdict.eligibility != eligibility):
            continue
        if high_fit and (verdict is None or not verdict.high_fit):
            continue
        rows.append(
            {
                "job_id": job.id,
                "company": job.company,
                "title": job.title,
                "location": job.location,
                "remote_type": job.remote_type,
                "queue_state": job.queue_state,
                "triage_status": job.triage_status,
                "source_kind": job.source_kind,
                "direct_job_url": job.direct_job_url,
                "post_url": job.post_url,
                "canonical_url": job.canonical_url,
                "link_verification_state": job.link_verification_state,
                "eligibility": verdict.eligibility if verdict else "unscored",
                "fit_lower": verdict.fit_lower if verdict else None,
                "fit_score": verdict.score if verdict else None,
                "fit_upper": verdict.fit_upper if verdict else None,
                "evidence_coverage": verdict.evidence_coverage if verdict else None,
                "high_fit": verdict.high_fit if verdict else False,
                "recommended_resume_id": verdict.recommended_resume_id if verdict else None,
                "matched_skills": verdict.matched_skills if verdict else [],
                "missing_required_skills": verdict.missing_required_skills if verdict else [],
                "unknowns": verdict.unknowns if verdict else [],
                "rationale": verdict.rationale if verdict else "",
            }
        )

    if fmt == "json":
        return json.dumps(rows, indent=2)

    buf = io.StringIO()
    fieldnames = [
        "job_id",
        "company",
        "title",
        "location",
        "remote_type",
        "queue_state",
        "triage_status",
        "source_kind",
        "direct_job_url",
        "post_url",
        "eligibility",
        "fit_lower",
        "fit_score",
        "fit_upper",
        "evidence_coverage",
        "high_fit",
        "recommended_resume_id",
        "matched_skills",
        "missing_required_skills",
        "unknowns",
        "rationale",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for r in rows:
        writer.writerow(
            {
                **{k: r[k] for k in fieldnames},
                "matched_skills": "; ".join(r["matched_skills"]),
                "missing_required_skills": "; ".join(r["missing_required_skills"]),
                "unknowns": "; ".join(r["unknowns"]),
            }
        )
    return buf.getvalue()


class DiscoveryWorkerManager:
    """Single-active local discovery worker backed by durable SQLite DiscoveryRun rows."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._active = False
        self._mode: str | None = None
        self._target_source_id: str | None = None
        self._last_error: str | None = None
        self._last_summary: dict[str, object] | None = None
        self._thread: threading.Thread | None = None

    def start(
        self,
        *,
        settings: AppSettings,
        session_factory: sessionmaker[Session],
        source_id: str | None = None,
        provider_override: LLMProvider | None = None,
        allow_loopback_for_tests: bool = False,
        source_runner: Any | None = None,
        sync_for_test: bool = False,
    ) -> dict[str, object]:
        """Launch a single bounded background (or test-synchronous) discovery run."""
        cfg, _ = load_sources_config_or_template(settings)
        if source_id is not None:
            matched = next((s for s in cfg.sources if s.id == source_id), None)
            if matched is None:
                raise LookupError(f"Source '{source_id}' not found in sources config.")
            if not matched.enabled or matched.access_status != "approved":
                raise ValueError(
                    f"Source '{source_id}' must be enabled and access_status='approved'."
                )
        else:
            matched = None

        with session_factory() as session:
            profile = resolve_active_profile(session, settings) or empty_profile_stub()

        with self._lock:
            if self._active:
                raise RuntimeError("A discovery run is already in progress.")
            self._cancel_event.clear()
            if settings.kill_switch_path is not None and settings.kill_switch_path.is_file():
                settings.kill_switch_path.unlink(missing_ok=True)
            self._active = True
            self._mode = "single_source" if source_id else "multi_source"
            self._target_source_id = source_id
            self._last_error = None
            self._last_summary = None

        provider = provider_override
        if provider is None:
            try:
                provider = build_llm_provider(settings, classification="SANITIZED")
            except ProviderUnavailableError:
                provider = None

        def _execute() -> None:
            try:
                if matched is not None:
                    if provider is None and source_runner is None:
                        raise ProviderUnavailableError(
                            "No LLM provider enabled for browser discovery."
                        )
                    if source_runner is not None:
                        res: BrowserDiscoveryReport = source_runner(
                            settings=settings,
                            session_factory=session_factory,
                            source=matched,
                            profile=profile,
                            provider=provider,
                            limits=cfg.limits,
                            allow_loopback_for_tests=allow_loopback_for_tests,
                            cancel_check=self._cancel_event.is_set,
                        )
                    else:
                        if provider is None:
                            raise ProviderUnavailableError(
                                "No LLM provider enabled for browser discovery."
                            )
                        res = run_browser_discovery(
                            settings=settings,
                            session_factory=session_factory,
                            source=matched,
                            profile=profile,
                            provider=provider,
                            limits=cfg.limits,
                            allow_loopback_for_tests=allow_loopback_for_tests,
                            cancel_check=self._cancel_event.is_set,
                        )
                    summary: dict[str, object] = {
                        "mode": "single_source",
                        "run_id": res.run_id,
                        "source_id": res.source_id,
                        "status": res.status,
                        "stop_reason": res.stop_reason,
                        "jobs_inserted": res.jobs_inserted,
                        "llm_calls_used": res.llm_calls_used,
                    }
                else:
                    multi: MultiSourceRunReport = run_multi_source_discovery(
                        settings=settings,
                        session_factory=session_factory,
                        sources_cfg=cfg,
                        profile=profile,
                        provider=provider,
                        allow_loopback_for_tests=allow_loopback_for_tests,
                        cancel_check=self._cancel_event.is_set,
                        source_runner=source_runner,
                    )
                    summary = {
                        "mode": "multi_source",
                        "manual_items_processed": multi.manual_items_processed,
                        "sources_attempted": multi.sources_attempted,
                        "sources_succeeded": multi.sources_succeeded,
                        "sources_failed": multi.sources_failed,
                        "jobs_inserted": multi.total_jobs_inserted,
                        "llm_calls_used": multi.llm_calls_used,
                        "stopped_reason": multi.stopped_reason,
                    }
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
                "mode": self._mode,
                "target_source_id": self._target_source_id,
                "last_summary": self._last_summary,
                "last_error": self._last_error,
            }

    def cancel(self, settings: AppSettings) -> dict[str, object]:
        """Request clean cancellation between browser/scheduler steps."""
        self._cancel_event.set()
        if settings.kill_switch_path is not None:
            settings.kill_switch_path.parent.mkdir(parents=True, exist_ok=True)
            settings.kill_switch_path.write_text("cancelled_via_api", encoding="utf-8")
        with self._lock:
            return {
                "active": self._active,
                "cancel_requested": True,
            }

    def status(self, session: Session, settings: AppSettings | None = None) -> dict[str, object]:
        """Return live worker state, recent DiscoveryRun records, intake counts, and quota."""
        with self._lock:
            is_active = self._active
        if not is_active:
            reconcile_stale_running_runs(session, force_all=True)
            session.commit()
        runs = session.scalars(
            select(DiscoveryRun)
            .order_by(DiscoveryRun.started_at.desc(), DiscoveryRun.id.desc())
            .limit(25)
        ).all()
        intake_counts_rows = session.execute(
            select(ManualIntakeItem.status, func.count(ManualIntakeItem.id)).group_by(
                ManualIntakeItem.status
            )
        ).all()
        intake_counts = {str(st): int(cnt) for st, cnt in intake_counts_rows}
        source_reviews = session.scalars(
            select(ManualIntakeItem)
            .where(ManualIntakeItem.status.in_(["saved_source_review", "restricted"]))
            .order_by(ManualIntakeItem.id.desc())
            .limit(20)
        ).all()

        with self._lock:
            worker_state = {
                "active": self._active,
                "mode": self._mode,
                "target_source_id": self._target_source_id,
                "cancel_requested": self._cancel_event.is_set(),
                "last_error": self._last_error,
                "last_summary": self._last_summary,
            }

        return {
            "worker": worker_state,
            "quota": get_quota_summary(settings) if settings is not None else {},
            "runs": [
                {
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
                for r in runs
            ],
            "intake_counts": intake_counts,
            "intake_reviews": [
                {
                    "id": it.id,
                    "input_kind": it.input_kind,
                    "detected_category": it.detected_category,
                    "status": it.status,
                    "source_url": it.source_url,
                    "note": it.note,
                    "created_at": it.created_at.isoformat(),
                }
                for it in source_reviews
            ],
        }
