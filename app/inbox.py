"""Read-only Gmail message decoding, rule classification, matching, and review queue."""

from __future__ import annotations

import email
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import Message
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.discovery.base import clean_html_to_text
from app.models import Application, ApplicationEvent, EmailMessage, Task, utc_now

EmailClassification = Literal[
    "confirmation",
    "oa",
    "interview",
    "offer",
    "rejection",
    "follow_up",
    "unrelated",
]

_CLASSIFICATION_TO_STATUS: dict[EmailClassification, str | None] = {
    "confirmation": "APPLIED",
    "oa": "OA",
    "interview": "INTERVIEW",
    "offer": "OFFER",
    "rejection": "REJECTED",
    "follow_up": None,
    "unrelated": None,
}

_ISO_DEADLINE_RE = re.compile(
    r"\b(20\d{2}-\d{2}-\d{2})(?:[ T](\d{1,2}:\d{2}))?\s*(UTC|IST|PST|EST|GMT|[+-]\d{2}:?\d{2})?\b",
    re.I,
)
_AMBIGUOUS_DEADLINE_RE = re.compile(
    r"\b(?:by|before|deadline|complete within|due)\b[^.\n]{1,60}", re.I
)


@dataclass(slots=True)
class RawGmailMessage:
    """In-memory message DTO yielded by a Gmail read-only provider."""

    gmail_message_id: str
    thread_id: str
    received_at: datetime
    sender: str
    subject: str
    raw_mime_bytes: bytes | None = None
    body_text: str | None = None


class GmailMessageProvider(Protocol):
    """Minimal read-only message provider interface (mocked or OAuth gmail.readonly)."""

    def fetch_messages(self, *, since_days: int = 30) -> list[RawGmailMessage]:
        """Return recent recruitment candidate messages without mutating mailbox state."""
        ...


class ProposedInboxEvent(BaseModel):
    """Structured proposal stored in email_messages.proposed_events_json without raw body."""

    model_config = ConfigDict(extra="forbid")

    classification: EmailClassification
    proposed_status: str | None = None
    company_hint: str | None = None
    role_hint: str | None = None
    deadline_at: datetime | None = None
    timezone: str | None = None
    deadline_uncertain: bool = False
    stale_message: bool = False
    match_ambiguous: bool = False
    candidate_application_ids: list[int] = Field(default_factory=list)
    excerpt: str = ""


@dataclass(slots=True)
class InboxSyncReport:
    """Summary counts from one idempotent inbox sync pass."""

    fetched: int = 0
    inserted: int = 0
    skipped_duplicate: int = 0
    ignored_unrelated: int = 0


def decode_mime_payload(raw_mime_bytes: bytes) -> str:
    """Safely extract plain text from MIME bytes without loading pixels or executing HTML."""
    msg: Message = email.message_from_bytes(raw_mime_bytes)
    plain_parts: list[str] = []
    html_parts: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            disposition = str(part.get_content_disposition() or "").lower()
            if disposition == "attachment":
                continue
            ctype = part.get_content_type().lower()
            payload = part.get_payload(decode=True)
            if not isinstance(payload, bytes):
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if ctype == "text/plain":
                plain_parts.append(decoded)
            elif ctype == "text/html":
                html_parts.append(decoded)
    else:
        payload = msg.get_payload(decode=True)
        if isinstance(payload, bytes):
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if msg.get_content_type().lower() == "text/html":
                html_parts.append(decoded)
            else:
                plain_parts.append(decoded)

    if plain_parts:
        return "\n".join(p.strip() for p in plain_parts if p.strip())
    if html_parts:
        return clean_html_to_text("\n".join(html_parts))
    return ""


def _extract_deadline(text: str) -> tuple[datetime | None, str | None, bool]:
    match = _ISO_DEADLINE_RE.search(text)
    if match:
        date_str, time_str, tz_str = match.group(1), match.group(2), match.group(3)
        tz_norm = tz_str.upper() if tz_str else None
        if time_str:
            hour_s, min_s = time_str.split(":", 1)
            dt = datetime.fromisoformat(f"{date_str}T{int(hour_s):02d}:{int(min_s):02d}:00+00:00")
            # Preserve uncertainty if timezone was not explicitly stated.
            return dt, tz_norm, tz_norm is None
        dt = datetime.fromisoformat(f"{date_str}T00:00:00+00:00")
        return dt, tz_norm, True

    if _AMBIGUOUS_DEADLINE_RE.search(text):
        return None, None, True
    return None, None, False


def _extract_company_hint(sender: str, subject: str) -> str | None:
    at_match = re.search(r"(?:at|from|with)\s+([A-Z][A-Za-z0-9 &.-]{1,40})", subject)
    if at_match:
        return at_match.group(1).strip(" .,-:")
    domain_match = re.search(r"@([A-Za-z0-9-]+)\.", sender)
    if domain_match:
        domain = domain_match.group(1).lower()
        if domain not in {"gmail", "outlook", "yahoo", "greenhouse", "lever", "ashbyhq"}:
            return domain.capitalize()
    return None


def classify_recruitment_email(*, sender: str, subject: str, body_text: str) -> ProposedInboxEvent:
    """Classify a decoded recruitment message deterministically without inventing fields."""
    combined = f"{subject}\n{body_text}".lower()

    if any(
        kw in combined
        for kw in ("unfortunately", "not moving forward", "other candidates", "regret to inform")
    ):
        classification: EmailClassification = "rejection"
    elif any(kw in combined for kw in ("offer letter", "pleased to offer", "job offer")):
        classification = "offer"
    elif any(
        kw in combined
        for kw in ("interview invitation", "schedule an interview", "technical interview")
    ):
        classification = "interview"
    elif any(
        kw in combined
        for kw in ("online assessment", "coding assessment", "hackerrank", "codility", "oa invite")
    ):
        classification = "oa"
    elif any(
        kw in combined
        for kw in ("thank you for applying", "application received", "we received your application")
    ):
        classification = "confirmation"
    elif any(kw in combined for kw in ("following up", "status update", "next steps")):
        classification = "follow_up"
    else:
        classification = "unrelated"

    deadline_at, tz_name, deadline_uncertain = _extract_deadline(f"{subject}\n{body_text}")
    excerpt = re.sub(r"\s+", " ", body_text.strip())[:180]
    return ProposedInboxEvent(
        classification=classification,
        proposed_status=_CLASSIFICATION_TO_STATUS[classification],
        company_hint=_extract_company_hint(sender, subject),
        deadline_at=deadline_at,
        timezone=tz_name,
        deadline_uncertain=deadline_uncertain,
        excerpt=excerpt,
    )


def _match_application(
    session: Session,
    *,
    thread_id: str,
    sender: str,
    subject: str,
    body_text: str,
    company_hint: str | None,
) -> tuple[int | None, bool, list[int]]:
    # 1. Supporting thread association from prior accepted/matched inbox items.
    prior_thread_app = session.scalar(
        select(EmailMessage.matched_application_id).where(
            EmailMessage.thread_id == thread_id,
            EmailMessage.matched_application_id.is_not(None),
        )
    )
    if prior_thread_app is not None:
        return prior_thread_app, False, [prior_thread_app]

    # 2. Match against existing applications by company + title overlap.
    apps = session.scalars(select(Application).order_by(Application.id)).all()
    combined = f"{sender} {subject} {body_text}".lower()
    company_matches: list[Application] = []
    for app in apps:
        comp_low = app.company_snapshot.strip().lower()
        if comp_low and (
            comp_low in combined or (company_hint and company_hint.lower() == comp_low)
        ):
            company_matches.append(app)

    if not company_matches:
        return None, False, []
    if len(company_matches) == 1:
        return company_matches[0].id, False, [company_matches[0].id]

    # Multiple applications at same company: disambiguate by full title match.
    title_matches = [
        app for app in company_matches if app.title_snapshot.strip().lower() in combined
    ]
    if len(title_matches) == 1:
        return title_matches[0].id, False, [title_matches[0].id]

    return None, True, [app.id for app in company_matches]


def sync_inbox_messages(
    session_factory: sessionmaker[Session],
    provider: GmailMessageProvider,
    *,
    since_days: int = 30,
) -> InboxSyncReport:
    """Fetch messages read-only, classify safely, and queue proposals without auto-applying."""
    raw_messages = provider.fetch_messages(since_days=since_days)
    report = InboxSyncReport(fetched=len(raw_messages))

    with session_factory.begin() as session:
        for msg in raw_messages:
            existing = session.scalar(
                select(EmailMessage.id).where(EmailMessage.gmail_message_id == msg.gmail_message_id)
            )
            if existing is not None:
                report.skipped_duplicate += 1
                continue

            body_text = (
                decode_mime_payload(msg.raw_mime_bytes)
                if msg.raw_mime_bytes is not None
                else (msg.body_text or "")
            )
            proposal = classify_recruitment_email(
                sender=msg.sender, subject=msg.subject, body_text=body_text
            )
            matched_app_id, match_ambiguous, candidate_ids = _match_application(
                session,
                thread_id=msg.thread_id,
                sender=msg.sender,
                subject=msg.subject,
                body_text=body_text,
                company_hint=proposal.company_hint,
            )
            proposal.match_ambiguous = match_ambiguous
            proposal.candidate_application_ids = candidate_ids

            if matched_app_id is not None:
                matched_app = session.get(Application, matched_app_id)
                if matched_app is not None:
                    app_updated = (
                        matched_app.updated_at
                        if matched_app.updated_at.tzinfo is not None
                        else matched_app.updated_at.replace(tzinfo=UTC)
                    )
                    msg_received = (
                        msg.received_at
                        if msg.received_at.tzinfo is not None
                        else msg.received_at.replace(tzinfo=UTC)
                    )
                    if msg_received < app_updated:
                        proposal.stale_message = True

            review_state = "IGNORED" if proposal.classification == "unrelated" else "PENDING"
            if review_state == "IGNORED":
                report.ignored_unrelated += 1

            session.add(
                EmailMessage(
                    gmail_message_id=msg.gmail_message_id,
                    thread_id=msg.thread_id,
                    received_at=msg.received_at,
                    sender=msg.sender[:300],
                    subject=msg.subject[:500],
                    classification=proposal.classification,
                    review_state=review_state,
                    proposed_events_json=proposal.model_dump_json(),
                    matched_application_id=matched_app_id,
                    created_at=utc_now(),
                )
            )
            report.inserted += 1

    return report


@dataclass(slots=True)
class InboxReviewItem:
    """View of one email message awaiting or resolved in the inbox review queue."""

    id: int
    gmail_message_id: str
    thread_id: str
    received_at: datetime
    sender: str
    subject: str
    classification: str
    review_state: str
    matched_application_id: int | None
    proposal: ProposedInboxEvent


def list_inbox_review_items(
    session_factory: sessionmaker[Session],
    *,
    review_state: str | None = "PENDING",
) -> list[InboxReviewItem]:
    """List inbox items filtered by review_state (ordered newest first)."""
    with session_factory() as session:
        stmt = select(EmailMessage)
        if review_state is not None:
            stmt = stmt.where(EmailMessage.review_state == review_state)
        stmt = stmt.order_by(EmailMessage.received_at.desc(), EmailMessage.id.desc())
        rows = session.scalars(stmt).all()
        return [
            InboxReviewItem(
                id=row.id,
                gmail_message_id=row.gmail_message_id,
                thread_id=row.thread_id,
                received_at=row.received_at,
                sender=row.sender,
                subject=row.subject,
                classification=row.classification,
                review_state=row.review_state,
                matched_application_id=row.matched_application_id,
                proposal=ProposedInboxEvent.model_validate_json(row.proposed_events_json),
            )
            for row in rows
        ]


@dataclass(slots=True)
class ReviewResolutionResult:
    """Outcome of accepting or dismissing a proposed inbox item."""

    email_id: int
    review_state: str
    application_id: int | None = None
    created_off_system_application: bool = False
    warnings: list[str] = field(default_factory=list)


def resolve_inbox_item(
    session_factory: sessionmaker[Session],
    email_id: int,
    *,
    action: Literal["accept", "dismiss"],
    target_application_id: int | None = None,
    override_status: str | None = None,
    create_off_system: bool = False,
    off_system_company: str | None = None,
    off_system_title: str | None = None,
) -> ReviewResolutionResult:
    """Resolve one inbox proposal under explicit human review."""
    with session_factory.begin() as session:
        msg = session.get(EmailMessage, email_id)
        if msg is None:
            raise LookupError(f"Inbox item #{email_id} not found")

        if action == "dismiss":
            msg.review_state = "DISMISSED"
            return ReviewResolutionResult(email_id=msg.id, review_state="DISMISSED")

        proposal = ProposedInboxEvent.model_validate_json(msg.proposed_events_json)
        final_status = override_status or proposal.proposed_status or "APPLIED"
        now = utc_now()
        warnings: list[str] = []

        app_id = target_application_id or msg.matched_application_id
        created_off_system = False

        if app_id is None:
            if not create_off_system:
                raise ValueError(
                    "Ambiguous or unmatched inbox item requires target_application_id "
                    "or create_off_system=True."
                )
            company = (off_system_company or proposal.company_hint or "Unknown Company").strip()
            title = (off_system_title or proposal.role_hint or msg.subject[:120]).strip()
            app = Application(
                job_id=None,
                company_snapshot=company,
                title_snapshot=title,
                recruitment_status=final_status,
                submitted_at=msg.received_at if final_status == "APPLIED" else None,
                confirmation_type="verified_evidence",
                updated_at=now,
            )
            session.add(app)
            session.flush()
            app_id = app.id
            created_off_system = True
        else:
            app = session.get(Application, app_id)
            if app is None:
                raise LookupError(f"Application #{app_id} not found")
            if proposal.stale_message and override_status is None:
                warnings.append(
                    "Message predates latest confirmed application activity; status unchanged."
                )
            elif override_status is not None or proposal.proposed_status is not None:
                app.recruitment_status = final_status
                app.updated_at = now

        event_key = f"gmail:{msg.gmail_message_id}:reviewed"
        existing_ev = session.scalar(
            select(ApplicationEvent).where(ApplicationEvent.event_key == event_key)
        )
        if existing_ev is None:
            ev = ApplicationEvent(
                application_id=app_id,
                event_type=f"EMAIL_{proposal.classification.upper()}",
                occurred_at=msg.received_at,
                recorded_at=now,
                source="gmail_reviewed",
                source_message_id=msg.gmail_message_id,
                event_key=event_key,
                summary=f"{msg.subject[:200]}",
            )
            session.add(ev)
            session.flush()
            event_id = ev.id
        else:
            event_id = existing_ev.id

        if proposal.deadline_at is not None or proposal.deadline_uncertain:
            task_dedup = f"gmail_deadline:{msg.gmail_message_id}"
            if session.scalar(select(Task.id).where(Task.dedup_key == task_dedup)) is None:
                prefix = "[Verify deadline] " if proposal.deadline_uncertain else ""
                session.add(
                    Task(
                        application_id=app_id,
                        task_type="deadline",
                        title=f"{prefix}{msg.subject[:240]}",
                        due_at=proposal.deadline_at,
                        timezone=proposal.timezone,
                        status="OPEN",
                        event_id=event_id,
                        dedup_key=task_dedup,
                        created_at=now,
                    )
                )

        msg.matched_application_id = app_id
        msg.review_state = "ACCEPTED"
        return ReviewResolutionResult(
            email_id=msg.id,
            review_state="ACCEPTED",
            application_id=app_id,
            created_off_system_application=created_off_system,
            warnings=warnings,
        )
