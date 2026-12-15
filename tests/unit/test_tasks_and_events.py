"""Unit tests for application events, tasks, deadline sorting, and follow-up flags."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config

from app.db import create_session_factory, create_sqlite_engine, sqlite_url_for_path
from app.discovery.service import import_manual_job
from app.settings import AppSettings
from app.tracking import (
    add_application_event,
    compute_application_flags,
    create_task,
    list_tasks_sorted,
    record_manual_application,
    update_task_status,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _setup_factory(tmp_path: Path):
    settings = AppSettings(base_dir=tmp_path)
    settings.ensure_runtime_directories()
    assert settings.db_path is not None
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url_for_path(settings.db_path))
    command.upgrade(cfg, "head")
    engine = create_sqlite_engine(settings.db_path)
    return engine, create_session_factory(engine)


def test_events_status_transitions_and_inactivity_flags(tmp_path: Path) -> None:
    """Verify transactional status updates, event idempotency, and computed inactivity flags."""
    engine, factory = _setup_factory(tmp_path)
    try:
        job = import_manual_job(
            factory,
            company="Acme Labs",
            title="Backend Intern",
            jd_text="Python and SQL.",
        )
        rec = record_manual_application(factory, job_id=job.id, confirmed=True)

        app_after, ev1, created1 = add_application_event(
            factory,
            application_id=rec.application_id,
            event_type="INTERVIEW_INVITE",
            new_status="INTERVIEW",
            summary="Technical interview scheduled",
            event_key="manual:app1:interview:1",
        )
        assert created1 is True
        assert app_after.recruitment_status == "INTERVIEW"

        _, ev_dup, created2 = add_application_event(
            factory,
            application_id=rec.application_id,
            event_type="INTERVIEW_INVITE",
            new_status="OA",
            summary="Duplicate key should not overwrite",
            event_key="manual:app1:interview:1",
        )
        assert created2 is False
        assert ev_dup.id == ev1.id

        future = datetime.now(UTC) + timedelta(days=15)
        flags_active = compute_application_flags(app_after, now=future, inactivity_days=14)
        assert flags_active.follow_up_due is True
        assert flags_active.likely_inactive is True
        assert flags_active.days_since_activity >= 14

        app_terminal, _, _ = add_application_event(
            factory,
            application_id=rec.application_id,
            event_type="REJECTED",
            new_status="REJECTED",
            summary="Role filled",
            event_key="manual:app1:rejected",
        )
        flags_terminal = compute_application_flags(app_terminal, now=future, inactivity_days=14)
        assert flags_terminal.follow_up_due is False
        assert flags_terminal.likely_inactive is False
    finally:
        engine.dispose()


def test_multiple_tasks_coexist_and_sort_by_deadline(tmp_path: Path) -> None:
    """Verify multiple deadlines coexist, sort earliest-first with None last, and dedup."""
    engine, factory = _setup_factory(tmp_path)
    try:
        job = import_manual_job(factory, company="Acme Labs", title="AI Intern", jd_text="Python.")
        rec = record_manual_application(factory, job_id=job.id, confirmed=True)

        t_later = datetime(2026, 12, 22, 18, 0, tzinfo=UTC)
        t_soon = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)

        _, c1 = create_task(
            factory,
            application_id=rec.application_id,
            task_type="deadline",
            title="Submit take-home",
            due_at=t_later,
            timezone="UTC",
            dedup_key="task:takehome",
        )
        _, c_dup = create_task(
            factory,
            application_id=rec.application_id,
            task_type="deadline",
            title="Submit take-home",
            due_at=t_later,
            timezone="UTC",
            dedup_key="task:takehome",
        )
        t_undated, c2 = create_task(
            factory,
            application_id=rec.application_id,
            task_type="follow_up",
            title="Follow up with recruiter",
            due_at=None,
            dedup_key="task:followup",
        )
        t_first, c3 = create_task(
            factory,
            application_id=rec.application_id,
            task_type="deadline",
            title="Complete OA",
            due_at=t_soon,
            timezone="Asia/Kolkata",
            dedup_key="task:oa",
        )
        assert c1 is True
        assert c_dup is False
        assert c2 is True
        assert c3 is True

        ordered = list_tasks_sorted(factory, open_only=True)
        assert [t.title for t in ordered] == [
            "Complete OA",
            "Submit take-home",
            "Follow up with recruiter",
        ]
        assert ordered[0].timezone == "Asia/Kolkata"
        assert t_undated.due_at is None

        update_task_status(factory, t_first.id, "DONE")
        remaining = list_tasks_sorted(factory, open_only=True)
        assert [t.title for t in remaining] == [
            "Submit take-home",
            "Follow up with recruiter",
        ]
    finally:
        engine.dispose()
