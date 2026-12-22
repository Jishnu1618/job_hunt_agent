"""Command-line interface for the Local-First HITL Job Engine."""

from __future__ import annotations

import argparse
import csv
import json
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

import yaml
from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import select

from app.application.agent import (
    FieldApprovalDecision,
    approve_attempt_fields,
    confirm_application_submitted,
    prepare_application_attempt,
    run_application_agent,
)
from app.application.qa_bank import delete_qa_entry, list_qa_entries, upsert_qa_entry
from app.application.service import (
    abort_application_attempt,
    list_attempts,
    merge_identity_into_profile,
    serialize_attempt,
)
from app.backup import create_backup, restore_backup_to_dir
from app.db import create_session_factory, create_sqlite_engine, sqlite_url_for_path
from app.discovery.agent import run_browser_discovery
from app.discovery.intake import (
    VALID_QUEUE_STATES,
    attach_job_link,
    intake_bulk_urls,
    intake_hiring_post,
    intake_pasted_jd,
    list_queue_jobs,
    merge_duplicate_jobs,
    split_possible_duplicate,
)
from app.discovery.manual import UnsafeUrlError
from app.discovery.planner import get_or_build_search_plan, preview_search_profile_payload
from app.discovery.policy import PolicyViolationError
from app.discovery.relevance import screen_active_jobs
from app.discovery.scheduler import reconcile_stale_running_runs, run_multi_source_discovery
from app.discovery.search import RefinementBudget, run_bounded_discovery
from app.discovery.service import import_manual_job, list_jobs, load_targets_config, run_discovery
from app.email_drafting import (
    GmailAuthError,
    generate_and_persist_draft,
    get_gmail_oauth_status,
    list_email_drafts,
    save_existing_draft_to_gmail,
    save_gmail_oauth_client,
    start_gmail_oauth_loopback,
)
from app.llm import ProviderUnavailableError, build_llm_provider, get_quota_summary
from app.models import ApplicationAttempt, Resume
from app.profile import load_candidate_profile_from_snapshot, validate_profile_file
from app.profile.ingestion import SourceType
from app.profile.review import (
    build_verified_profile_snapshot,
    delete_profile_source,
    import_profile_source,
    list_profile_evidence,
    review_evidence,
)
from app.ranking import load_scoring_config
from app.schemas import SourcesFileConfig
from app.settings import AppSettings, load_settings
from app.tracking import (
    DuplicateApplicationError,
    rank_active_jobs,
    record_manual_application,
    set_job_triage,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _alembic_config_for(db_path: Path) -> Config:
    cfg = Config(str(_REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(_REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url_for_path(db_path))
    return cfg


def _handle_init(settings: AppSettings) -> int:
    if settings.db_path is None:
        print("Init FAILED: db_path is not configured.")
        return 1
    settings.ensure_runtime_directories()
    command.upgrade(_alembic_config_for(settings.db_path), "head")
    print(f"Initialized local workspace and database schema at {settings.db_path.name}.")
    return 0


def _handle_health(settings: AppSettings) -> int:
    if settings.db_path is None:
        print("Health FAIL: db_path is not configured.")
        return 1

    db_exists = settings.db_path.is_file()
    current_rev: str | None = None
    head_rev: str | None = None
    if db_exists:
        cfg = _alembic_config_for(settings.db_path)
        head_rev = ScriptDirectory.from_config(cfg).get_current_head()
        engine = create_sqlite_engine(settings.db_path)
        try:
            with engine.connect() as conn:
                current_rev = MigrationContext.configure(conn).get_current_revision()
            if head_rev is None or current_rev == head_rev:
                factory = create_session_factory(engine)
                with factory.begin() as session:
                    reconcile_stale_running_runs(session)
        finally:
            engine.dispose()

    profile_ok = bool(settings.profile_path is not None and settings.profile_path.is_file())
    sources_ok = bool(settings.sources_path is not None and settings.sources_path.is_file())
    scoring_ok = (settings.config_dir / "scoring.yaml").is_file()
    summary = settings.safe_summary()
    quota = get_quota_summary(settings)

    print(
        f"Health status: db_exists={db_exists}, schema_rev={current_rev}, "
        f"head_rev={head_rev}, profile_present={profile_ok}, "
        f"sources_present={sources_ok}, scoring_present={scoring_ok}, "
        f"local_llm={summary['enable_local_llm']}, "
        f"public_llm={summary['public_llm_provider']}, "
        f"cloud_quota={quota['cloud_requests_used']}/{quota['cloud_requests_budget']}"
    )
    if not db_exists or (head_rev is not None and current_rev != head_rev):
        print("Health FAIL: database is not initialized or migrations are pending. Run 'init'.")
        return 1
    return 0


def _handle_sources_list(settings: AppSettings, override_path: Path | None) -> int:
    target = override_path.resolve() if override_path is not None else settings.sources_path
    if target is None or not target.is_file():
        print(f"No sources config found at {target}.")
        return 1
    raw = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    cfg = SourcesFileConfig.model_validate(raw)
    for src in cfg.sources:
        print(
            f"- {src.id} [P{src.priority}, {src.kind}, mode={src.access_mode}, "
            f"status={src.access_status}, enabled={src.enabled}] {src.name}"
        )
    print(
        f"Limits: total_run_seconds={cfg.limits.total_run_seconds}, "
        f"total_llm_calls={cfg.limits.total_llm_calls}, "
        f"per_source_actions={cfg.limits.per_source_actions}"
    )
    return 0


def _session_factory_for(settings: AppSettings):
    if settings.db_path is None:
        raise ValueError("db_path is not configured")
    if not settings.db_path.is_file():
        raise FileNotFoundError(
            f"Database not found at {settings.db_path}. Run 'uv run alembic upgrade head' first."
        )
    engine = create_sqlite_engine(settings.db_path)
    return engine, create_session_factory(engine)


def _handle_profile_validate(settings: AppSettings, override_path: Path | None) -> int:
    target_path = override_path.resolve() if override_path is not None else settings.profile_path
    if target_path is None:
        print("ERROR: profile_path is not configured.")
        return 1

    result = validate_profile_file(target_path, resumes_dir=settings.resumes_dir)
    for warning in result.warnings:
        print(f"WARNING: {warning}")
    for error in result.errors:
        print(f"ERROR: {error}")

    if not result.valid or result.profile is None:
        print("Profile validation FAILED.")
        return 1

    profile = result.profile
    print(
        "Profile valid: "
        f"schema_version={profile.schema_version}, "
        f"profile_version={profile.profile_version}, "
        f"skills={len(profile.skills)}, "
        f"projects={len(profile.projects)}, "
        f"resumes={len(profile.resumes)}, "
        f"warnings={len(result.warnings)}"
    )
    return 0


def _handle_profile_import(settings: AppSettings, args: argparse.Namespace) -> int:
    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Profile import FAILED: {exc}")
        return 1

    local_path = Path(args.path).resolve() if args.path is not None else None
    label = args.label or (local_path.stem if local_path is not None else args.type)
    source_type: SourceType = args.type
    try:
        res = import_profile_source(
            factory,
            source_type=source_type,
            label=label,
            local_path=local_path,
            url=args.url,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"Profile import FAILED: {exc}")
        return 1
    finally:
        engine.dispose()

    if res.warning:
        print(f"WARNING: {res.warning}")
    print(
        f"Imported source #{res.source_id} ({res.source_type}:{res.label} v{res.version}): "
        f"status={res.import_status}, reused={res.reused_unchanged}, "
        f"proposed={res.proposed_count}, conflicts={res.conflicting_count}"
    )
    return 0


def _handle_profile_review(settings: AppSettings, args: argparse.Namespace) -> int:
    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Profile review FAILED: {exc}")
        return 1

    try:
        if args.approve or args.reject or args.resolve_conflict:
            res = review_evidence(
                factory,
                approve_ids=args.approve,
                reject_ids=args.reject,
                resolve_conflict_keep_id=args.resolve_conflict,
            )
            print(f"Review updated: approved={res['approved']}, rejected={res['rejected']}")
            return 0

        items = list_profile_evidence(factory, verification_status=args.status)
        if not items:
            print("No profile evidence items match filter.")
            return 0
        for ev in items:
            print(
                f"#{ev.id} [{ev.verification_status}] {ev.fact_type}={ev.fact_value} "
                f"(context={ev.context}, source=#{ev.source_id}, locator={ev.locator})"
            )
        return 0
    except (LookupError, ValueError) as exc:
        print(f"Profile review FAILED: {exc}")
        return 1
    finally:
        engine.dispose()


def _handle_profile_snapshot(settings: AppSettings) -> int:
    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Profile snapshot FAILED: {exc}")
        return 1

    try:
        snap = build_verified_profile_snapshot(factory)
    finally:
        engine.dispose()

    print(
        f"Snapshot v{snap.version_number}: verified_skills={len(snap.master_verified_skills)}, "
        f"projects={len(snap.projects)}, experience={len(snap.experience)}, "
        f"coursework={len(snap.coursework)}, resumes={len(snap.resume_coverage)}"
    )
    return 0


def _handle_profile_delete(settings: AppSettings, source_id: int) -> int:
    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Profile delete FAILED: {exc}")
        return 1

    try:
        res = delete_profile_source(factory, source_id)
    except LookupError as exc:
        print(f"Profile delete FAILED: {exc}")
        return 1
    finally:
        engine.dispose()

    print(
        f"Deleted source #{res['source_id']}: stale_claims={res['stale_claims']}, "
        f"invalidated_scores={res['invalidated_scores']}"
    )
    return 0


def _handle_backup(settings: AppSettings, include_resumes: bool, verify_restore: bool) -> int:
    try:
        result = create_backup(
            settings,
            include_resumes=include_resumes,
            verify_restore=verify_restore,
        )
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"Backup FAILED: {exc}")
        return 1

    print(
        f"Backup created: {result.archive_path.name} "
        f"(files={len(result.included_files)}, "
        f"verified={result.verified_restore}, "
        f"integrity_ok={result.integrity_ok}, "
        f"pruned={result.pruned_count})"
    )
    return 0


def _handle_restore(archive_path: Path, restore_dir: Path) -> int:
    try:
        res = restore_backup_to_dir(archive_path.resolve(), restore_dir.resolve())
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"Restore FAILED: {exc}")
        return 1
    print(
        f"Restore OK: dir={res.restore_dir}, db={res.db_path.name}, "
        f"integrity_ok={res.integrity_ok}, files={len(res.verified_files)}"
    )
    return 0


def _handle_browser_discover(
    settings: AppSettings,
    *,
    source_id: str,
    sources_path: Path | None,
    headless: bool,
) -> int:
    target = sources_path.resolve() if sources_path is not None else settings.sources_path
    if target is None or not target.is_file():
        print(f"Browser discovery FAILED: sources config not found at {target}.")
        return 1
    raw = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    cfg = SourcesFileConfig.model_validate(raw)
    source = next((item for item in cfg.sources if item.id == source_id), None)
    if source is None:
        print(f"Browser discovery FAILED: source '{source_id}' not found in {target}.")
        return 1
    if not source.enabled or source.access_status != "approved":
        print(
            f"Browser discovery blocked: source '{source.id}' must be enabled and "
            f"access_status='approved' (got enabled={source.enabled}, "
            f"access_status={source.access_status})."
        )
        return 1

    if settings.profile_path is None or not settings.profile_path.is_file():
        print("Browser discovery FAILED: profile_path is missing.")
        return 1
    validation = validate_profile_file(settings.profile_path, resumes_dir=settings.resumes_dir)
    if not validation.valid or validation.profile is None:
        print("Browser discovery FAILED: invalid profile.")
        return 1

    try:
        provider = build_llm_provider(settings, classification="SANITIZED")
    except ProviderUnavailableError as exc:
        print(f"Browser discovery FAILED: {exc}")
        return 1

    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Browser discovery FAILED: {exc}")
        return 1

    try:
        report = run_browser_discovery(
            settings=settings,
            session_factory=factory,
            source=source,
            profile=validation.profile,
            provider=provider,
            limits=cfg.limits,
            headless=headless,
        )
    finally:
        engine.dispose()

    print(
        f"Browser discovery complete: run_id={report.run_id}, source={report.source_id}, "
        f"status={report.status}, stop_reason={report.stop_reason}, "
        f"actions={report.actions_used}, pages={report.pages_visited}, "
        f"details={report.detail_reads}, llm_calls={report.llm_calls_used}, "
        f"inserted={report.jobs_inserted}, updated={report.jobs_updated}"
    )
    return 1 if report.status == "failed" else 0


def _handle_multi_source_discover(
    settings: AppSettings,
    *,
    sources_path: Path | None,
    headless: bool,
) -> int:
    target = sources_path.resolve() if sources_path is not None else settings.sources_path
    if target is None or not target.is_file():
        print(f"Multi-source discovery FAILED: sources config not found at {target}.")
        return 1
    raw = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    cfg = SourcesFileConfig.model_validate(raw)

    if settings.profile_path is None or not settings.profile_path.is_file():
        print("Multi-source discovery FAILED: profile_path is missing.")
        return 1
    validation = validate_profile_file(settings.profile_path, resumes_dir=settings.resumes_dir)
    if not validation.valid or validation.profile is None:
        print("Multi-source discovery FAILED: invalid profile.")
        return 1

    try:
        provider = build_llm_provider(settings, classification="SANITIZED")
    except ProviderUnavailableError:
        provider = None

    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Multi-source discovery FAILED: {exc}")
        return 1

    try:
        report = run_multi_source_discovery(
            settings=settings,
            session_factory=factory,
            sources_cfg=cfg,
            profile=validation.profile,
            provider=provider,
            headless=headless,
        )
    finally:
        engine.dispose()

    print(
        f"Multi-source discovery complete: manual_processed={report.manual_items_processed}, "
        f"attempted={report.sources_attempted}, succeeded={report.sources_succeeded}, "
        f"failed={report.sources_failed}, inserted={report.total_jobs_inserted}, "
        f"updated={report.total_jobs_updated}, attached={report.total_sources_attached}, "
        f"stop_reason={report.stopped_reason}"
    )
    for outcome in report.outcomes:
        print(
            f"- {outcome.source_id} [P{outcome.priority}, {outcome.kind}, {outcome.access_mode}]: "
            f"status={outcome.status}, inserted={outcome.jobs_inserted}, "
            f"updated={outcome.jobs_updated}, reason={outcome.stop_reason}"
        )
    if report.sources_attempted > 0 and report.sources_succeeded == 0:
        return 1
    return 0


def _handle_discover(
    settings: AppSettings,
    targets_path: Path | None,
    dry_run: bool,
    refresh_plan: bool = False,
    preview_plan: bool = False,
    refine: bool = False,
    source_id: str | None = None,
    sources_path: Path | None = None,
    headless: bool = True,
    run_all_sources: bool = False,
) -> int:
    if run_all_sources:
        return _handle_multi_source_discover(
            settings,
            sources_path=sources_path,
            headless=headless,
        )
    if source_id is not None:
        return _handle_browser_discover(
            settings,
            source_id=source_id,
            sources_path=sources_path,
            headless=headless,
        )
    resolved_targets = targets_path.resolve() if targets_path is not None else settings.targets_path
    if refine:
        if settings.profile_path is None or not settings.profile_path.is_file():
            print("Discovery refinement FAILED: profile_path is missing.")
            return 1
        validation = validate_profile_file(settings.profile_path, resumes_dir=settings.resumes_dir)
        if not validation.valid or validation.profile is None:
            print("Discovery refinement FAILED: invalid profile.")
            return 1
        if resolved_targets is None or not resolved_targets.is_file():
            print("Discovery refinement FAILED: targets_path is missing.")
            return 1
        targets_cfg = load_targets_config(resolved_targets)
        try:
            engine, factory = _session_factory_for(settings)
        except (FileNotFoundError, ValueError) as exc:
            print(f"Discovery FAILED: {exc}")
            return 1
        try:
            bounded = run_bounded_discovery(
                settings=settings,
                session_factory=factory,
                profile=validation.profile,
                approved_targets=targets_cfg.targets,
                budget=RefinementBudget(max_model_requests=settings.daily_cloud_request_budget),
                refine=True,
            )
        finally:
            engine.dispose()
        print(
            f"Bounded discovery complete: rounds={bounded.rounds_executed}, "
            f"boards={bounded.boards_polled}, inserted={bounded.total_inserted_jobs}, "
            f"relevant={bounded.coverage.relevant}, stop_reason={bounded.stop_reason}"
        )
        return 0

    if (refresh_plan or preview_plan) and settings.profile_path and settings.profile_path.is_file():
        validation = validate_profile_file(settings.profile_path, resumes_dir=settings.resumes_dir)
        if validation.valid and validation.profile is not None:
            if preview_plan:
                print("Sanitized search profile preview:")
                print(preview_search_profile_payload(validation.profile))
            if resolved_targets is not None and resolved_targets.is_file():
                targets_cfg = load_targets_config(resolved_targets)
                plan = get_or_build_search_plan(
                    settings=settings,
                    profile=validation.profile,
                    approved_targets=targets_cfg.targets,
                    refresh=refresh_plan,
                )
                print(
                    f"Search plan ({plan.source}, cached={plan.from_cache}): "
                    f"aliases={len(plan.role_aliases)}, queries={len(plan.skill_queries)}, "
                    f"targets={len(plan.target_ids)}"
                )

    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Discovery FAILED: {exc}")
        return 1

    try:
        report = run_discovery(
            settings,
            factory,
            targets_path=resolved_targets,
            dry_run=dry_run,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"Discovery FAILED: {exc}")
        return 1
    finally:
        engine.dispose()

    print(
        f"Discovery complete: targets={report.targets_processed}, "
        f"dry_run={report.dry_run}, errors={len(report.errors)}, "
        f"coverage={'board_only' if report.board_only_coverage else 'board_and_query'}"
    )
    if report.board_only_coverage:
        print(
            "Note: Configured adapters are board-only (no query search connector); "
            "use 'import-job' for external listings."
        )
    for outcome in report.outcomes:
        status = "ok" if outcome.complete else f"error: {outcome.error}"
        print(
            f"- {outcome.provider}/{outcome.board} ({outcome.company}): "
            f"fetched={outcome.fetched_count}, inserted={outcome.inserted_jobs}, "
            f"updated={outcome.updated_jobs}, closed={outcome.closed_jobs} [{status}]"
        )
    return 0 if not report.errors or any(o.complete for o in report.outcomes) else 1


def _handle_import_job(settings: AppSettings, args: argparse.Namespace) -> int:
    jd_text: str | None = args.jd_text
    if args.jd_file is not None:
        jd_text = Path(args.jd_file).read_text(encoding="utf-8")

    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Import FAILED: {exc}")
        return 1

    try:
        job = import_manual_job(
            factory,
            company=args.company,
            title=args.title,
            url=args.url,
            jd_text=jd_text,
            location=args.location,
        )
    except (UnsafeUrlError, ValueError, RuntimeError) as exc:
        print(f"Import FAILED: {exc}")
        return 1
    finally:
        engine.dispose()

    print(
        f"Imported job #{job.id}: {job.title} @ {job.company} "
        f"(remote={job.remote_type}, status={job.triage_status})"
    )
    return 0


def _handle_jobs_list(settings: AppSettings, args: argparse.Namespace) -> int:
    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Jobs list FAILED: {exc}")
        return 1

    try:
        rows = list_jobs(
            factory,
            active_only=not args.all,
            triage_status=args.status,
            relevance=args.relevance,
            limit=args.limit,
        )
    finally:
        engine.dispose()

    if not rows:
        print("No matching jobs found.")
        return 0

    for job in rows:
        dup_note = (
            f" [possible_dup:#{job.possible_duplicate_of_id}]"
            if job.possible_duplicate_of_id is not None
            else ""
        )
        loc = job.location or "unspecified"
        rel_note = f" rel={job.relevance}" if job.relevance else ""
        print(
            f"#{job.id} [{job.triage_status}]{rel_note} {job.title} @ {job.company} "
            f"({loc}, {job.remote_type}, active={job.active}){dup_note}"
        )
    return 0


def _handle_screen(settings: AppSettings, args: argparse.Namespace) -> int:
    profile_path = args.profile.resolve() if args.profile is not None else settings.profile_path
    if profile_path is None:
        print("Screen FAILED: profile_path is not configured.")
        return 1
    validation = validate_profile_file(profile_path, resumes_dir=settings.resumes_dir)
    if not validation.valid or validation.profile is None:
        for err in validation.errors:
            print(f"ERROR: {err}")
        return 1

    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Screen FAILED: {exc}")
        return 1

    try:
        summary = screen_active_jobs(
            settings=settings,
            session_factory=factory,
            profile=validation.profile,
            remaining_budget=args.budget,
        )
    finally:
        engine.dispose()

    mode = "rules_degraded" if summary.degraded_mode else "llm_verified"
    print(
        f"Screening complete ({mode}): total={summary.total_active_jobs}, "
        f"cached={summary.screened_from_cache}, newly_screened={summary.newly_screened}, "
        f"relevant={summary.relevant}, uncertain={summary.uncertain}, "
        f"unlikely={summary.unlikely}, not_screened={summary.not_screened}"
    )
    return 0


def _handle_jobs_triage(settings: AppSettings, job_id: int, status: str) -> int:
    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Triage FAILED: {exc}")
        return 1

    try:
        job = set_job_triage(factory, job_id, status)  # type: ignore[arg-type]
    except LookupError as exc:
        print(f"Triage FAILED: {exc}")
        return 1
    finally:
        engine.dispose()

    print(f"Job #{job.id} triage updated to {job.triage_status} (preparation only, not applied).")
    return 0


def _handle_intake(settings: AppSettings, args: argparse.Namespace) -> int:
    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Intake FAILED: {exc}")
        return 1

    try:
        with factory.begin() as session:
            if args.intake_command == "urls":
                chunks: list[str] = list(args.url or [])
                if args.urls_file is not None:
                    chunks.append(args.urls_file.read_text(encoding="utf-8"))
                raw_text = "\n".join(chunks).strip()
                if not raw_text:
                    print("Intake FAILED: supply --url or --urls-file.")
                    return 1
                bulk = intake_bulk_urls(session, raw_text)
                print(
                    f"URL intake complete: submitted={bulk.submitted_count}, "
                    f"jobs={bulk.jobs_created_or_updated}, "
                    f"source_reviews={bulk.saved_source_reviews}, "
                    f"restricted={bulk.restricted_count}"
                )
                return 0

            if args.intake_command == "post":
                raw_post = (
                    args.file.read_text(encoding="utf-8") if args.file is not None else args.text
                )
                if not raw_post or not raw_post.strip():
                    print("Intake FAILED: supply --text or --file.")
                    return 1
                res = intake_hiring_post(
                    session,
                    text=raw_post,
                    post_url=args.post_url,
                    company=args.company,
                    title=args.title,
                    location=args.location,
                )
                print(
                    f"Hiring post imported: intake_id={res.intake_id}, job_id={res.job_id}, "
                    f"queue_state={res.queue_state}"
                )
                return 0

            if args.intake_command == "paste":
                raw_jd = (
                    args.jd_file.read_text(encoding="utf-8")
                    if args.jd_file is not None
                    else args.jd_text
                )
                if not raw_jd or not raw_jd.strip():
                    print("Intake FAILED: supply --jd-text or --jd-file.")
                    return 1
                res = intake_pasted_jd(
                    session,
                    company=args.company,
                    title=args.title,
                    jd_text=raw_jd,
                    direct_job_url=args.url,
                    location=args.location,
                )
                print(
                    f"Pasted JD imported: intake_id={res.intake_id}, job_id={res.job_id}, "
                    f"queue_state={res.queue_state}"
                )
                return 0
    except (OSError, PolicyViolationError, ValueError) as exc:
        print(f"Intake FAILED: {exc}")
        return 1
    finally:
        engine.dispose()
    return 1


def _handle_jobs_queue(settings: AppSettings, args: argparse.Namespace) -> int:
    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Queue query FAILED: {exc}")
        return 1

    try:
        with factory() as session:
            jobs = list_queue_jobs(session, queue_state=args.state, limit=args.limit)
            if not jobs:
                print("No jobs in selected queue.")
                return 0
            for job in jobs:
                link_info = job.direct_job_url or job.post_url or "(missing link)"
                print(
                    f"#{job.id} [{job.queue_state}] {job.company} — {job.title} | "
                    f"link={link_info} ({job.link_verification_state})"
                )
            return 0
    finally:
        engine.dispose()


def _handle_jobs_attach_link(settings: AppSettings, job_id: int, url: str) -> int:
    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Attach link FAILED: {exc}")
        return 1
    try:
        with factory.begin() as session:
            job = attach_job_link(session, job_id, url)
            print(
                f"Attached link to job #{job.id}: direct_job_url={job.direct_job_url}, "
                f"queue_state={job.queue_state}"
            )
            return 0
    except (LookupError, PolicyViolationError) as exc:
        print(f"Attach link FAILED: {exc}")
        return 1
    finally:
        engine.dispose()


def _handle_jobs_merge(settings: AppSettings, keep_id: int, dup_id: int) -> int:
    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Merge FAILED: {exc}")
        return 1
    try:
        with factory.begin() as session:
            keep = merge_duplicate_jobs(session, keep_job_id=keep_id, duplicate_job_id=dup_id)
            print(f"Merged duplicate #{dup_id} into #{keep.id} ({keep.company} — {keep.title}).")
            return 0
    except (LookupError, ValueError) as exc:
        print(f"Merge FAILED: {exc}")
        return 1
    finally:
        engine.dispose()


def _handle_jobs_split(settings: AppSettings, job_id: int) -> int:
    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Split FAILED: {exc}")
        return 1
    try:
        with factory.begin() as session:
            job = split_possible_duplicate(session, job_id)
            print(f"Cleared possible_duplicate flag on job #{job.id}.")
            return 0
    except LookupError as exc:
        print(f"Split FAILED: {exc}")
        return 1
    finally:
        engine.dispose()


def _export_ranked_results(ranked: list, export_path: Path) -> None:
    export_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for item in ranked:
        v = item.verdict
        rows.append(
            {
                "job_id": item.job_id,
                "title": item.title,
                "company": item.company,
                "location": item.location,
                "eligibility": v.eligibility,
                "fit_score": v.score,
                "fit_lower": v.fit_lower,
                "fit_upper": v.fit_upper,
                "evidence_coverage": v.evidence_coverage,
                "score_status": v.score_status,
                "high_fit": v.high_fit,
                "matched_skills": v.matched_skills,
                "missing_required_skills": v.missing_required_skills,
                "unknown_requirements": v.unknowns,
                "missing_preferred_skills": v.missing_preferred_skills,
                "hard_blockers": v.hard_blockers,
                "evidence_pairs": [p.model_dump(mode="json") for p in v.evidence_pairs],
                "synonym_matches": v.synonym_matches,
                "recommended_resume_id": v.recommended_resume_id,
                "runner_up_resume_id": v.runner_up_resume_id,
                "missing_from_recommended_resume": v.missing_from_recommended_resume,
                "resume_scores": v.resume_scores,
                "queue": item.queue_state,
                "source_url": item.canonical_url,
                "job_url": item.direct_job_url,
                "rationale": v.rationale,
            }
        )

    if export_path.suffix.lower() == ".csv":
        fieldnames = [
            "job_id",
            "company",
            "title",
            "location",
            "eligibility",
            "queue",
            "fit_lower",
            "fit_score",
            "fit_upper",
            "evidence_coverage",
            "score_status",
            "high_fit",
            "recommended_resume_id",
            "runner_up_resume_id",
            "matched_skills",
            "missing_required_skills",
            "unknown_requirements",
            "job_url",
            "rationale",
        ]
        with export_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                writer.writerow(
                    {
                        **{k: row[k] for k in fieldnames},
                        "matched_skills": "; ".join(row["matched_skills"]),
                        "missing_required_skills": "; ".join(row["missing_required_skills"]),
                        "unknown_requirements": "; ".join(row["unknown_requirements"]),
                    }
                )
        return

    export_path.write_text(json.dumps(rows, indent=2), encoding="utf-8")


def _handle_rank(settings: AppSettings, args: argparse.Namespace) -> int:
    profile_path = args.profile.resolve() if args.profile is not None else settings.profile_path
    scoring_path = (
        args.scoring.resolve()
        if args.scoring is not None
        else (settings.config_dir / "scoring.yaml")
    )

    if not scoring_path.is_file():
        print(f"Rank FAILED: scoring config not found at {scoring_path}")
        return 1
    scoring_cfg = load_scoring_config(scoring_path)

    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Rank FAILED: {exc}")
        return 1

    try:
        active_profile = None
        if profile_path is not None and profile_path.is_file():
            validation = validate_profile_file(profile_path, resumes_dir=settings.resumes_dir)
            if not validation.valid or validation.profile is None:
                for err in validation.errors:
                    print(f"ERROR: {err}")
                print("Rank FAILED: invalid profile.")
                return 1
            active_profile = validation.profile
        else:
            with factory() as session:
                active_profile = load_candidate_profile_from_snapshot(session)

        if active_profile is None:
            print(
                "Rank FAILED: neither profile.json nor a verified ProfileVersion snapshot exists."
            )
            return 1

        llm_provider = None
        if getattr(args, "use_llm", False):
            try:
                llm_provider = build_llm_provider(settings, classification="PUBLIC")
            except ProviderUnavailableError:
                llm_provider = None

        ranked = rank_active_jobs(
            factory,
            active_profile,
            scoring_cfg,
            use_cache=not args.no_cache,
            provider=llm_provider,
        )
    finally:
        engine.dispose()

    if args.eligibility:
        ranked = [item for item in ranked if item.verdict.eligibility == args.eligibility]
    if args.queue:
        ranked = [item for item in ranked if item.queue_state == args.queue]
    if args.min_score is not None:
        ranked = [item for item in ranked if item.verdict.score >= args.min_score]
    if args.high_fit:
        ranked = [item for item in ranked if item.verdict.high_fit]

    if args.export is not None:
        _export_ranked_results(ranked, args.export.resolve())
        print(f"Exported {len(ranked)} ranked job(s) to {args.export}.")

    if not ranked:
        print("No active jobs match the selected ranking filters.")
        return 0

    for item in ranked:
        v = item.verdict
        resume_txt = v.recommended_resume_id or "manual_select"
        cache_txt = "cached" if item.cache_hit else "fresh"
        fit_tag = " [HIGH_FIT]" if v.high_fit else ""
        print(
            f"#{item.job_id} [{v.eligibility} | {item.queue_state}]{fit_tag} "
            f"score={v.score} range=[{v.fit_lower}-{v.fit_upper}] cov={v.evidence_coverage:.0%} "
            f"({cache_txt}) {item.title} @ {item.company} | resume={resume_txt} | {v.rationale}"
        )
        if args.explain:
            if v.matched_skills:
                print(f"   matched: {', '.join(v.matched_skills)}")
            if v.evidence_pairs:
                pairs_txt = ", ".join(
                    f"{p.requirement}[{p.match_state}]<-{p.candidate_evidence_ids}"
                    for p in v.evidence_pairs
                )
                print(f"   evidence: {pairs_txt}")
            if v.synonym_matches:
                print(f"   aliases: {', '.join(v.synonym_matches)}")
            if v.runner_up_resume_id:
                print(
                    f"   resumes: recommended={v.recommended_resume_id}, "
                    f"runner_up={v.runner_up_resume_id}, scores={v.resume_scores}"
                )
            if v.missing_from_recommended_resume:
                print(
                    "   missing_from_recommended_resume: "
                    f"{', '.join(v.missing_from_recommended_resume)}"
                )
    return 0


def _handle_applications_record(
    settings: AppSettings,
    args: argparse.Namespace,
    prompt_fn: Callable[[str], str] = input,
) -> int:
    confirmed = bool(args.confirm)
    if not confirmed:
        answer = prompt_fn(
            f"Confirm you personally submitted job #{args.job_id} on the employer portal [yes/no]: "
        )
        confirmed = answer.strip().lower() in {"y", "yes"}
    if not confirmed:
        print("Application NOT recorded: explicit confirmation required.")
        return 1

    try:
        engine, factory = _session_factory_for(settings)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Record FAILED: {exc}")
        return 1

    try:
        resume_id: int | None = args.resume_id
        if resume_id is None and args.resume_label and args.resume_version:
            with factory() as session:
                resume_row = session.scalar(
                    select(Resume).where(
                        Resume.label == args.resume_label,
                        Resume.version == args.resume_version,
                    )
                )
                if resume_row is None:
                    print(
                        f"Record FAILED: resume {args.resume_label} {args.resume_version} "
                        "not found in database."
                    )
                    return 1
                resume_id = resume_row.id

        submitted_at = datetime.now(UTC) if args.submitted_now else None
        result = record_manual_application(
            factory,
            job_id=args.job_id,
            confirmed=True,
            submitted_resume_id=resume_id,
            submitted_at=submitted_at,
            allow_reapply=bool(args.confirm_reapply),
        )
    except (DuplicateApplicationError, LookupError, ValueError) as exc:
        print(f"Record FAILED: {exc}")
        return 1
    finally:
        engine.dispose()

    for warning in result.warnings:
        print(f"WARNING: {warning}")
    print(
        f"Recorded application #{result.application_id} for job #{result.job_id}: "
        f"status={result.recruitment_status}, resume_id={result.submitted_resume_id}"
    )
    return 0


def _handle_apply(settings: AppSettings, args: argparse.Namespace) -> int:
    if settings.db_path is None or not settings.db_path.is_file():
        print("Apply FAILED: database not initialized. Run `app.cli init` first.")
        return 1

    engine = create_sqlite_engine(settings.db_path)
    factory = create_session_factory(engine)
    try:
        cmd = args.apply_command
        if cmd == "prepare":
            attempt = prepare_application_attempt(
                factory,
                settings,
                job_id=args.job_id,
                resume_id=args.resume_id,
                extra_allowed_hosts=args.allow_host or None,
            )
            print(
                f"Prepared ApplicationAttempt #{attempt.id} for job #{attempt.job_id}: "
                f"status={attempt.status}, target_url={attempt.target_url}"
            )
            return 0

        if cmd == "list":
            with factory() as session:
                items = list_attempts(session)
            if not items:
                print("No application attempts recorded.")
                return 0
            for item in items:
                print(
                    f"attempt={item['id']} job={item['job_id']} "
                    f"[{item['status']}] {item['job_company']} - {item['job_title']} "
                    f"(step={item['wizard_step']})"
                )
            return 0

        if cmd == "show":
            with factory() as session:
                row = session.get(ApplicationAttempt, args.attempt_id)
                if row is None:
                    print(f"Apply FAILED: ApplicationAttempt #{args.attempt_id} not found.")
                    return 1
                data = serialize_attempt(session, row)
            print(json.dumps(data, indent=2))
            return 0

        if cmd == "approve":
            dec = FieldApprovalDecision(
                field_fill_id=args.field_id,
                decision=args.decision,
                approved_value=args.value,
            )
            updated = approve_attempt_fields(factory, args.attempt_id, [dec])
            print(
                f"Updated Attempt #{updated.id}: status={updated.status}, "
                f"field #{args.field_id} -> {args.decision}"
            )
            return 0

        if cmd == "run":
            from app.dashboard_service import empty_profile_stub, resolve_active_profile

            with factory() as session:
                profile = resolve_active_profile(session, settings)
            if profile is None:
                profile = merge_identity_into_profile(empty_profile_stub(), settings)
            provider = build_llm_provider("ollama", settings)
            report = run_application_agent(
                settings=settings,
                session_factory=factory,
                attempt_id=args.attempt_id,
                profile=profile,
                provider=provider,
                headless=bool(args.headless),
            )
            print(
                f"Attempt #{report.attempt_id}: status={report.status}, "
                f"stop_reason={report.stop_reason}, filled={report.filled_count}, "
                f"pending_approval={report.pending_approval_count}"
            )
            if report.human_reason:
                print(f"Action Required: {report.human_reason}")
            return 0

        if cmd == "confirm":
            submitted_at = datetime.now(UTC) if args.submitted_now else None
            res = confirm_application_submitted(
                factory,
                args.attempt_id,
                confirmed=bool(args.confirm),
                submitted_at=submitted_at,
            )
            print(
                f"Confirmed submission: application=#{res.application_id}, "
                f"job=#{res.job_id}, resume_id={res.submitted_resume_id}"
            )
            return 0

        if cmd == "abort":
            aborted = abort_application_attempt(factory, args.attempt_id)
            print(f"Aborted Attempt #{aborted['id']}: status={aborted['status']}")
            return 0
    except (LookupError, PolicyViolationError, ProviderUnavailableError, ValueError) as exc:
        print(f"Apply FAILED: {exc}")
        return 1
    finally:
        engine.dispose()
    return 1


def _handle_qa(settings: AppSettings, args: argparse.Namespace) -> int:
    if settings.db_path is None or not settings.db_path.is_file():
        print("QA FAILED: database not initialized. Run `app.cli init` first.")
        return 1
    engine = create_sqlite_engine(settings.db_path)
    factory = create_session_factory(engine)
    try:
        if args.qa_command == "list":
            entries = list_qa_entries(factory)
            for it in entries:
                print(
                    f"id={it.id} approved={it.approved} key={it.canonical_key or '-'} "
                    f"Q={it.question_pattern!r} -> A={it.answer_text!r}"
                )
            return 0
        if args.qa_command == "add":
            entry = upsert_qa_entry(
                factory,
                question_pattern=args.question,
                answer_text=args.answer,
                canonical_key=args.canonical_key,
                approved=True,
            )
            print(f"Saved QA entry #{entry.id}: {entry.question_pattern!r}")
            return 0
        if args.qa_command == "delete":
            delete_qa_entry(factory, args.entry_id)
            print(f"Deleted QA entry #{args.entry_id}")
            return 0
    except (LookupError, ValueError) as exc:
        print(f"QA FAILED: {exc}")
        return 1
    finally:
        engine.dispose()
    return 1


def _handle_email(settings: AppSettings, args: argparse.Namespace) -> int:
    cmd = args.email_command
    if cmd == "gmail-setup":
        try:
            st = save_gmail_oauth_client(
                settings,
                client_id=args.client_id,
                client_secret=args.client_secret or "",
            )
            print(f"Saved Gmail OAuth Client ({st['client_id_preview']}).")
            return 0
        except ValueError as exc:
            print(f"Email FAILED: {exc}")
            return 1

    if cmd == "gmail-connect":
        try:
            auth_url = start_gmail_oauth_loopback(settings)
            print("Open this URL in your browser to authorize Gmail Drafts:")
            print(auth_url)
            input("Press Enter after completing authorization in your browser...")
            st = get_gmail_oauth_status(settings)
            print(f"Gmail connected={st['connected']}")
            return 0 if st["connected"] else 1
        except GmailAuthError as exc:
            print(f"Email FAILED: {exc}")
            return 1

    if settings.db_path is None or not settings.db_path.is_file():
        print("Email FAILED: database not initialized. Run `app.cli init` first.")
        return 1

    engine = create_sqlite_engine(settings.db_path)
    factory = create_session_factory(engine)
    try:
        if cmd == "list":
            drafts = list_email_drafts(factory)
            for d in drafts:
                print(
                    f"id={d['id']} status={d['status']} to={d['recipient_email']} "
                    f"gmail_id={d['gmail_draft_id'] or '-'} subj={d['subject']!r}"
                )
            return 0

        from app.dashboard_service import empty_profile_stub, resolve_active_profile

        with factory() as session:
            profile = resolve_active_profile(session, settings)
        if profile is None:
            profile = merge_identity_into_profile(empty_profile_stub(), settings)

        if cmd == "draft":
            jd_text = args.jd_text or ""
            if args.jd_file is not None:
                jd_text = args.jd_file.read_text(encoding="utf-8")
            prov = None
            if settings.enable_local_llm:
                try:
                    prov = build_llm_provider(settings, classification="PRIVATE")
                except ProviderUnavailableError:
                    prov = None
            res = generate_and_persist_draft(
                factory,
                settings,
                recipient_email=args.to,
                profile=profile,
                job_id=args.job_id,
                resume_id=args.resume_id,
                company=args.company or "",
                role_title=args.role or "",
                job_description=jd_text,
                tone=args.tone,
                provider=prov,
                save_to_gmail_now=bool(args.save_to_gmail),
            )
            print(
                f"Draft #{res['id']} [{res['status']}] ({res['generation_source']}): "
                f"to={res['recipient_email']} subj={res['subject']!r}"
            )
            if res["gmail_draft_id"]:
                print(f"Gmail Draft ID: {res['gmail_draft_id']}")
            return 0

        if cmd == "save-gmail":
            res = save_existing_draft_to_gmail(
                factory,
                settings,
                draft_id=args.draft_id,
                profile=profile,
            )
            print(
                f"Saved draft #{res['id']} to Gmail Drafts: gmail_draft_id={res['gmail_draft_id']}"
            )
            return 0
    except (GmailAuthError, LookupError, PolicyViolationError, ValueError, OSError) as exc:
        print(f"Email FAILED: {exc}")
        return 1
    finally:
        engine.dispose()
    return 1


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser."""
    parser = argparse.ArgumentParser(prog="app.cli", description="Local-First HITL Job Engine CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init", help="Initialize local directories and database migrations")
    subparsers.add_parser("health", help="Check local database, configs, and provider readiness")

    sources_parser = subparsers.add_parser("sources", help="Inspect configured discovery sources")
    sources_sub = sources_parser.add_subparsers(dest="sources_command", required=True)
    sources_list_parser = sources_sub.add_parser("list", help="List configured sources & limits")
    sources_list_parser.add_argument("--path", type=Path, default=None)

    profile_parser = subparsers.add_parser("profile", help="Manage and validate candidate profile")
    profile_sub = profile_parser.add_subparsers(dest="profile_command", required=True)
    validate_parser = profile_sub.add_parser("validate", help="Validate profile JSON and resumes")
    validate_parser.add_argument("--path", type=Path, default=None)

    p_import_parser = profile_sub.add_parser(
        "import", help="Import resume/transcript/portfolio/repo"
    )
    p_import_parser.add_argument(
        "--type",
        required=True,
        choices=["resume", "portfolio", "transcript", "github", "project", "coursework"],
    )
    p_import_parser.add_argument("--path", type=Path, default=None)
    p_import_parser.add_argument("--url", default=None)
    p_import_parser.add_argument("--label", default=None)

    p_review_parser = profile_sub.add_parser("review", help="List or review extracted evidence")
    p_review_parser.add_argument(
        "--status",
        choices=["proposed", "verified", "conflicting", "rejected", "stale"],
        default=None,
    )
    p_review_parser.add_argument("--approve", type=int, nargs="+", default=None)
    p_review_parser.add_argument("--reject", type=int, nargs="+", default=None)
    p_review_parser.add_argument("--resolve-conflict", type=int, default=None)

    profile_sub.add_parser("snapshot", help="Build immutable snapshot of verified evidence")
    p_del_parser = profile_sub.add_parser("delete", help="Delete source and invalidate scores")
    p_del_parser.add_argument("source_id", type=int)

    backup_parser = subparsers.add_parser(
        "backup", help="Create a verified local SQLite/config backup"
    )
    backup_parser.add_argument("--include-resumes", action="store_true")
    backup_parser.add_argument("--no-verify", action="store_true")

    restore_parser = subparsers.add_parser(
        "restore", help="Restore and verify a backup archive into a target directory"
    )
    restore_parser.add_argument("archive", type=Path)
    restore_parser.add_argument("--to", required=True, type=Path, dest="restore_dir")

    discover_parser = subparsers.add_parser(
        "discover", help="Run LLM browser discovery (--source / --all) or ATS board fetch"
    )
    discover_parser.add_argument("--all", action="store_true", help="Run M3 multi-source scheduler")
    discover_parser.add_argument("--source", default=None, help="Source ID from sources.yaml")
    discover_parser.add_argument("--sources", type=Path, default=None)
    discover_parser.add_argument("--headed", action="store_true", help="Show browser window")
    discover_parser.add_argument("--targets", type=Path, default=None)
    discover_parser.add_argument("--dry-run", action="store_true")
    discover_parser.add_argument("--refresh-plan", action="store_true")
    discover_parser.add_argument("--preview-plan", action="store_true")
    discover_parser.add_argument("--refine", action="store_true")

    import_parser = subparsers.add_parser("import-job", help="Import a job by HTTPS URL or JD text")
    import_parser.add_argument("--company", required=True)
    import_parser.add_argument("--title", default=None)
    import_parser.add_argument("--url", default=None)
    import_parser.add_argument("--jd-text", default=None)
    import_parser.add_argument("--jd-file", type=Path, default=None)
    import_parser.add_argument("--location", default=None)

    intake_parser = subparsers.add_parser(
        "intake", help="Import bulk URLs, hiring posts, or pasted job descriptions"
    )
    intake_sub = intake_parser.add_subparsers(dest="intake_command", required=True)
    intake_urls_p = intake_sub.add_parser("urls", help="Import one or many job/source URLs")
    intake_urls_p.add_argument("--url", action="append", default=[])
    intake_urls_p.add_argument("--urls-file", type=Path, default=None)

    intake_post_p = intake_sub.add_parser(
        "post", help="Import copied hiring post (supports missing-link queue)"
    )
    intake_post_p.add_argument("--text", default=None)
    intake_post_p.add_argument("--file", type=Path, default=None)
    intake_post_p.add_argument("--post-url", default=None)
    intake_post_p.add_argument("--company", default=None)
    intake_post_p.add_argument("--title", default=None)
    intake_post_p.add_argument("--location", default=None)

    intake_paste_p = intake_sub.add_parser("paste", help="Import pasted JD text")
    intake_paste_p.add_argument("--company", required=True)
    intake_paste_p.add_argument("--title", required=True)
    intake_paste_p.add_argument("--jd-text", default=None)
    intake_paste_p.add_argument("--jd-file", type=Path, default=None)
    intake_paste_p.add_argument("--url", default=None)
    intake_paste_p.add_argument("--location", default=None)

    rank_parser = subparsers.add_parser("rank", help="Deterministically rank active jobs")
    rank_parser.add_argument("--profile", type=Path, default=None)
    rank_parser.add_argument("--scoring", type=Path, default=None)
    rank_parser.add_argument("--no-cache", action="store_true")
    rank_parser.add_argument("--use-llm", action="store_true")
    rank_parser.add_argument(
        "--eligibility",
        choices=["eligible", "needs_review", "ineligible"],
        default=None,
    )
    rank_parser.add_argument(
        "--queue",
        choices=sorted(VALID_QUEUE_STATES),
        default=None,
    )
    rank_parser.add_argument("--min-score", type=int, default=None)
    rank_parser.add_argument("--high-fit", action="store_true")
    rank_parser.add_argument("--explain", action="store_true")
    rank_parser.add_argument("--export", type=Path, default=None)

    jobs_parser = subparsers.add_parser("jobs", help="Inspect and triage discovered jobs")
    jobs_sub = jobs_parser.add_subparsers(dest="jobs_command", required=True)
    list_parser = jobs_sub.add_parser("list", help="List persisted jobs")
    list_parser.add_argument("--all", action="store_true", help="Include inactive jobs")
    list_parser.add_argument(
        "--status",
        choices=["NEW", "SHORTLISTED", "SKIPPED", "ARCHIVED"],
        default=None,
    )
    list_parser.add_argument(
        "--relevance",
        choices=["relevant", "uncertain", "unlikely", "not_screened"],
        default=None,
    )
    list_parser.add_argument("--limit", type=int, default=50)

    screen_parser = subparsers.add_parser(
        "screen", help="Run semantic relevance screening on active jobs"
    )
    screen_parser.add_argument("--profile", type=Path, default=None)
    screen_parser.add_argument("--budget", type=int, default=10)

    shortlist_parser = jobs_sub.add_parser("shortlist", help="Shortlist a job for preparation")
    shortlist_parser.add_argument("job_id", type=int)

    skip_parser = jobs_sub.add_parser("skip", help="Mark a job SKIPPED")
    skip_parser.add_argument("job_id", type=int)

    queue_parser = jobs_sub.add_parser("queue", help="List jobs in discovery queues")
    queue_parser.add_argument("--state", choices=sorted(VALID_QUEUE_STATES), default=None)
    queue_parser.add_argument("--limit", type=int, default=50)

    attach_parser = jobs_sub.add_parser(
        "attach-link", help="Attach validated HTTPS link to a needs_link/incomplete job"
    )
    attach_parser.add_argument("job_id", type=int)
    attach_parser.add_argument("--url", required=True)

    merge_parser = jobs_sub.add_parser("merge", help="Merge duplicate job into canonical job")
    merge_parser.add_argument("keep_id", type=int)
    merge_parser.add_argument("dup_id", type=int)

    split_parser = jobs_sub.add_parser(
        "split-duplicate", help="Clear possible_duplicate flag on separate requisition"
    )
    split_parser.add_argument("job_id", type=int)

    apps_parser = subparsers.add_parser("applications", help="Track confirmed applications")
    apps_sub = apps_parser.add_subparsers(dest="applications_command", required=True)
    record_parser = apps_sub.add_parser(
        "record", help="Record a human-confirmed submitted application"
    )
    record_parser.add_argument("job_id", type=int)
    record_parser.add_argument("--resume-id", type=int, default=None)
    record_parser.add_argument("--resume-label", default=None)
    record_parser.add_argument("--resume-version", default=None)
    record_parser.add_argument("--confirm", action="store_true")
    record_parser.add_argument("--confirm-reapply", action="store_true")
    record_parser.add_argument("--submitted-now", action="store_true")

    apply_parser = subparsers.add_parser(
        "apply", help="Prepare, run, approve, and confirm HITL job applications"
    )
    apply_sub = apply_parser.add_subparsers(dest="apply_command", required=True)

    ap_prep = apply_sub.add_parser("prepare", help="Hard Stop 1: approve job + resume")
    ap_prep.add_argument("job_id", type=int)
    ap_prep.add_argument("--resume-id", type=int, default=None)
    ap_prep.add_argument("--allow-host", action="append", default=[])

    apply_sub.add_parser("list", help="List application attempts")
    ap_show = apply_sub.add_parser("show", help="Show attempt detail JSON")
    ap_show.add_argument("attempt_id", type=int)

    ap_run = apply_sub.add_parser("run", help="Run headed/headless application form agent")
    ap_run.add_argument("attempt_id", type=int)
    ap_run.add_argument("--headless", action="store_true")

    ap_app = apply_sub.add_parser("approve", help="Approve/edit pending screening draft")
    ap_app.add_argument("attempt_id", type=int)
    ap_app.add_argument("--field-id", type=int, required=True)
    ap_app.add_argument("--decision", choices=["approve", "reject", "skip"], default="approve")
    ap_app.add_argument("--value", default=None)

    ap_conf = apply_sub.add_parser("confirm", help="Hard Stop 2: confirm manual submission")
    ap_conf.add_argument("attempt_id", type=int)
    ap_conf.add_argument("--confirm", action="store_true")
    ap_conf.add_argument("--submitted-now", action="store_true")

    ap_abort = apply_sub.add_parser("abort", help="Abort an application attempt")
    ap_abort.add_argument("attempt_id", type=int)

    qa_parser = subparsers.add_parser("qa", help="Manage approved local Q&A bank answers")
    qa_sub = qa_parser.add_subparsers(dest="qa_command", required=True)
    qa_sub.add_parser("list", help="List Q&A bank entries")
    qa_add = qa_sub.add_parser("add", help="Add or update an approved Q&A answer")
    qa_add.add_argument("--question", required=True)
    qa_add.add_argument("--answer", required=True)
    qa_add.add_argument("--canonical-key", default=None)
    qa_del = qa_sub.add_parser("delete", help="Delete a Q&A entry")
    qa_del.add_argument("entry_id", type=int)

    email_parser = subparsers.add_parser(
        "email", help="Draft custom application emails and save them to Gmail Drafts"
    )
    email_sub = email_parser.add_subparsers(dest="email_command", required=True)
    email_sub.add_parser("list", help="List custom email drafts")

    em_draft = email_sub.add_parser("draft", help="Generate a custom application email draft")
    em_draft.add_argument("--to", required=True, help="Recipient email address")
    em_draft.add_argument("--company", default=None)
    em_draft.add_argument("--role", default=None)
    em_draft.add_argument("--jd-text", default=None)
    em_draft.add_argument("--jd-file", type=Path, default=None)
    em_draft.add_argument("--job-id", type=int, default=None)
    em_draft.add_argument("--resume-id", type=int, default=None)
    em_draft.add_argument(
        "--tone", choices=["concise", "enthusiastic", "referral"], default="concise"
    )
    em_draft.add_argument("--save-to-gmail", action="store_true")

    em_save = email_sub.add_parser("save-gmail", help="Push an existing draft to Gmail Drafts")
    em_save.add_argument("draft_id", type=int)

    em_setup = email_sub.add_parser("gmail-setup", help="Save Gmail Desktop App OAuth credentials")
    em_setup.add_argument("--client-id", required=True)
    em_setup.add_argument("--client-secret", default="")

    email_sub.add_parser("gmail-connect", help="Authorize Gmail compose-only Drafts access")

    return parser


def main(
    argv: Sequence[str] | None = None,
    settings: AppSettings | None = None,
    prompt_fn: Callable[[str], str] = input,
) -> int:
    """CLI entrypoint returning process exit status."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    active_settings = settings or load_settings()

    if args.command == "init":
        return _handle_init(active_settings)
    if args.command == "health":
        return _handle_health(active_settings)
    if args.command == "sources" and args.sources_command == "list":
        return _handle_sources_list(active_settings, args.path)
    if args.command == "profile":
        if args.profile_command == "validate":
            return _handle_profile_validate(active_settings, args.path)
        if args.profile_command == "import":
            return _handle_profile_import(active_settings, args)
        if args.profile_command == "review":
            return _handle_profile_review(active_settings, args)
        if args.profile_command == "snapshot":
            return _handle_profile_snapshot(active_settings)
        if args.profile_command == "delete":
            return _handle_profile_delete(active_settings, args.source_id)
    if args.command == "backup":
        return _handle_backup(
            active_settings,
            include_resumes=bool(args.include_resumes),
            verify_restore=not bool(args.no_verify),
        )
    if args.command == "restore":
        return _handle_restore(args.archive, args.restore_dir)
    if args.command == "discover":
        return _handle_discover(
            active_settings,
            args.targets,
            dry_run=bool(args.dry_run),
            refresh_plan=bool(args.refresh_plan),
            preview_plan=bool(args.preview_plan),
            refine=bool(args.refine),
            source_id=args.source,
            sources_path=args.sources,
            headless=not bool(args.headed),
            run_all_sources=bool(args.all),
        )
    if args.command == "intake":
        return _handle_intake(active_settings, args)
    if args.command == "import-job":
        return _handle_import_job(active_settings, args)
    if args.command == "rank":
        return _handle_rank(active_settings, args)
    if args.command == "screen":
        return _handle_screen(active_settings, args)
    if args.command == "jobs":
        if args.jobs_command == "list":
            return _handle_jobs_list(active_settings, args)
        if args.jobs_command == "shortlist":
            return _handle_jobs_triage(active_settings, args.job_id, "SHORTLISTED")
        if args.jobs_command == "skip":
            return _handle_jobs_triage(active_settings, args.job_id, "SKIPPED")
        if args.jobs_command == "queue":
            return _handle_jobs_queue(active_settings, args)
        if args.jobs_command == "attach-link":
            return _handle_jobs_attach_link(active_settings, args.job_id, args.url)
        if args.jobs_command == "merge":
            return _handle_jobs_merge(active_settings, args.keep_id, args.dup_id)
        if args.jobs_command == "split-duplicate":
            return _handle_jobs_split(active_settings, args.job_id)
    if args.command == "applications" and args.applications_command == "record":
        return _handle_applications_record(active_settings, args, prompt_fn=prompt_fn)
    if args.command == "apply":
        return _handle_apply(active_settings, args)
    if args.command == "qa":
        return _handle_qa(active_settings, args)
    if args.command == "email":
        return _handle_email(active_settings, args)

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
