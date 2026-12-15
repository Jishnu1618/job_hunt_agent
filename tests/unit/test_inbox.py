"""Unit tests for mocked Gmail sync, MIME decoding, matching, and review queue."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.message import EmailMessage as StdEmailMessage
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select

from app.db import create_session_factory, create_sqlite_engine, sqlite_url_for_path
from app.discovery.service import import_manual_job
from app.inbox import (
    RawGmailMessage,
    decode_mime_payload,
    list_inbox_review_items,
    resolve_inbox_item,
    sync_inbox_messages,
)
from app.models import Application, ApplicationEvent, Task
from app.settings import AppSettings
from app.tracking import add_application_event, record_manual_application

REPO_ROOT = Path(__file__).resolve().parents[2]


class _MockGmailProvider:
    def __init__(self, messages: list[RawGmailMessage]) -> None:
        self._messages = messages

    def fetch_messages(self, *, since_days: int = 30) -> list[RawGmailMessage]:
        _ = since_days
        return list(self._messages)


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


def test_decode_mime_payload_prefers_text_and_strips_html_scripts() -> None:
    """Verify MIME decoder ignores attachments/scripts and extracts clean text."""
    msg = StdEmailMessage()
    msg["Subject"] = "Online Assessment Invite"
    msg.set_content(
        "<html><body><p>Complete OA by 2026-12-20 18:00 IST</p><script>x()</script></body></html>",
        subtype="html",
    )
    decoded = decode_mime_payload(msg.as_bytes())
    assert "Complete OA by 2026-12-20 18:00 IST" in decoded
    assert "x()" not in decoded


def test_sync_is_idempotent_and_queues_without_auto_updating_status(tmp_path: Path) -> None:
    """Verify repeat sync creates no duplicates and never auto-mutates Application status."""
    engine, factory = _setup_factory(tmp_path)
    try:
        job = import_manual_job(
            factory, company="Acme Labs", title="Backend Intern", jd_text="Python."
        )
        rec = record_manual_application(factory, job_id=job.id, confirmed=True)

        oa_msg = RawGmailMessage(
            gmail_message_id="msg-oa-1",
            thread_id="thr-1",
            received_at=datetime.now(UTC) + timedelta(minutes=5),
            sender="recruiting@acme.example",
            subject="Online Assessment Invitation - Backend Intern at Acme Labs",
            body_text="Please complete your coding assessment by 2026-12-20 18:00.",
        )
        provider = _MockGmailProvider([oa_msg])

        first_sync = sync_inbox_messages(factory, provider)
        assert first_sync.inserted == 1
        assert first_sync.skipped_duplicate == 0

        second_sync = sync_inbox_messages(factory, provider)
        assert second_sync.inserted == 0
        assert second_sync.skipped_duplicate == 1

        # Status must stay APPLIED until human reviews!
        with factory() as session:
            app = session.get(Application, rec.application_id)
            assert app is not None
            assert app.recruitment_status == "APPLIED"

        pending = list_inbox_review_items(factory, review_state="PENDING")
        assert len(pending) == 1
        assert pending[0].proposal.classification == "oa"
        assert pending[0].proposal.deadline_uncertain is True

        res = resolve_inbox_item(factory, pending[0].id, action="accept")
        assert res.review_state == "ACCEPTED"
        assert res.application_id == rec.application_id

        with factory() as session:
            app = session.get(Application, rec.application_id)
            assert app is not None
            assert app.recruitment_status == "OA"
            tasks = session.scalars(select(Task)).all()
            assert len(tasks) == 1
            assert tasks[0].title.startswith("[Verify deadline]")
    finally:
        engine.dispose()


def test_ambiguous_company_match_and_stale_email_protection(tmp_path: Path) -> None:
    """Verify multi-app ambiguity requires review and stale mail won't regress status."""
    engine, factory = _setup_factory(tmp_path)
    try:
        j1 = import_manual_job(
            factory, company="Acme Labs", title="Backend Intern", jd_text="Python."
        )
        j2 = import_manual_job(factory, company="Acme Labs", title="Data Intern", jd_text="SQL.")
        a1 = record_manual_application(factory, job_id=j1.id, confirmed=True)
        a2 = record_manual_application(factory, job_id=j2.id, confirmed=True)
        add_application_event(
            factory,
            application_id=a1.application_id,
            event_type="INTERVIEW_SCHEDULED",
            new_status="INTERVIEW",
            summary="Interview scheduled",
            event_key="manual:a1:interview",
        )

        ambiguous_msg = RawGmailMessage(
            gmail_message_id="msg-amb-1",
            thread_id="thr-amb",
            received_at=datetime.now(UTC) + timedelta(minutes=1),
            sender="hr@acme.example",
            subject="Next steps with Acme Labs",
            body_text="Schedule an interview for your recent application.",
        )
        stale_msg = RawGmailMessage(
            gmail_message_id="msg-stale-1",
            thread_id="thr-stale",
            received_at=datetime.now(UTC) - timedelta(days=5),
            sender="hr@acme.example",
            subject="Thank you for applying to Backend Intern at Acme Labs",
            body_text="We received your application.",
        )
        sync_inbox_messages(factory, _MockGmailProvider([ambiguous_msg, stale_msg]))

        items = list_inbox_review_items(factory, review_state="PENDING")
        by_id = {item.gmail_message_id: item for item in items}

        amb = by_id["msg-amb-1"]
        assert amb.matched_application_id is None
        assert amb.proposal.match_ambiguous is True
        assert set(amb.proposal.candidate_application_ids) == {
            a1.application_id,
            a2.application_id,
        }
        with pytest.raises(ValueError, match="target_application_id"):
            resolve_inbox_item(factory, amb.id, action="accept")

        stale = by_id["msg-stale-1"]
        assert stale.matched_application_id == a1.application_id
        assert stale.proposal.stale_message is True
        res_stale = resolve_inbox_item(factory, stale.id, action="accept")
        assert res_stale.warnings

        # Confirmed INTERVIEW status must not regress to APPLIED from stale confirmation mail.
        with factory() as session:
            app1 = session.get(Application, a1.application_id)
            assert app1 is not None
            assert app1.recruitment_status == "INTERVIEW"
            events = session.scalars(
                select(ApplicationEvent).where(ApplicationEvent.application_id == a1.application_id)
            ).all()
            assert len(events) == 3
    finally:
        engine.dispose()
