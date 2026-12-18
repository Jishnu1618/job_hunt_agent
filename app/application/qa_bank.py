"""Owner-approved Q&A bank CRUD and deterministic question matching (A3)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.models import QaBankEntry, utc_now

_TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass(slots=True)
class QaBankItem:
    """Typed local DTO for an approved reusable screening answer."""

    id: int
    question_pattern: str
    canonical_key: str | None
    answer_text: str
    scope: str
    evidence_ids: list[str]
    approved: bool


def _to_item(row: QaBankEntry) -> QaBankItem:
    try:
        ev = json.loads(row.evidence_ids_json)
        evidence_ids = [str(x) for x in ev] if isinstance(ev, list) else []
    except ValueError:
        evidence_ids = []
    return QaBankItem(
        id=row.id,
        question_pattern=row.question_pattern,
        canonical_key=row.canonical_key,
        answer_text=row.answer_text,
        scope=row.scope,
        evidence_ids=evidence_ids,
        approved=bool(row.approved),
    )


def upsert_qa_entry(
    session_factory: sessionmaker[Session],
    *,
    question_pattern: str,
    answer_text: str,
    canonical_key: str | None = None,
    scope: str = "global",
    evidence_ids: list[str] | None = None,
    approved: bool = True,
) -> QaBankItem:
    """Insert or update a local Q&A bank entry by normalized question_pattern."""
    cleaned_q = question_pattern.strip()
    cleaned_a = answer_text.strip()
    if not cleaned_q:
        raise ValueError("question_pattern must not be empty")
    if not cleaned_a:
        raise ValueError("answer_text must not be empty")

    now = utc_now()
    with session_factory.begin() as session:
        existing = session.scalar(
            select(QaBankEntry).where(QaBankEntry.question_pattern == cleaned_q)
        )
        ev_json = json.dumps(list(evidence_ids or []))
        if existing is not None:
            existing.answer_text = cleaned_a
            existing.canonical_key = canonical_key.strip() if canonical_key else None
            existing.scope = scope.strip() or "global"
            existing.evidence_ids_json = ev_json
            existing.approved = bool(approved)
            existing.updated_at = now
            session.flush()
            return _to_item(existing)

        row = QaBankEntry(
            question_pattern=cleaned_q,
            canonical_key=canonical_key.strip() if canonical_key else None,
            answer_text=cleaned_a,
            scope=scope.strip() or "global",
            evidence_ids_json=ev_json,
            approved=bool(approved),
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        session.flush()
        return _to_item(row)


def list_qa_entries(
    session_factory: sessionmaker[Session],
    *,
    approved_only: bool = False,
) -> list[QaBankItem]:
    """Return all local Q&A bank entries ordered cleanly by id."""
    with session_factory() as session:
        stmt = select(QaBankEntry).order_by(QaBankEntry.id.asc())
        if approved_only:
            stmt = stmt.where(QaBankEntry.approved.is_(True))
        return [_to_item(row) for row in session.scalars(stmt).all()]


def delete_qa_entry(session_factory: sessionmaker[Session], entry_id: int) -> None:
    """Remove a local Q&A entry by ID."""
    with session_factory.begin() as session:
        row = session.get(QaBankEntry, entry_id)
        if row is None:
            raise LookupError(f"Q&A entry #{entry_id} not found")
        session.delete(row)


def match_approved_qa_entry(
    entries: list[QaBankItem],
    label: str,
) -> QaBankItem | None:
    """Match an approved Q&A entry cleanly via normalized exact or strong token overlap."""
    cleaned = label.strip().lower()
    if not cleaned:
        return None
    label_tokens = set(_TOKEN_RE.findall(cleaned))
    for entry in entries:
        if not entry.approved:
            continue
        pat = entry.question_pattern.strip().lower()
        if not pat:
            continue
        if pat == cleaned or pat in cleaned or (len(cleaned) >= 12 and cleaned in pat):
            return entry
        pat_tokens = set(_TOKEN_RE.findall(pat))
        if len(pat_tokens) >= 2 and pat_tokens.issubset(label_tokens):
            return entry
    return None
