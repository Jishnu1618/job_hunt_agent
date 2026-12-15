"""Unit tests for job deduplication, requisition isolation, and safe source closure."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import select

from app.db import (
    create_session_factory,
    create_sqlite_engine,
    session_scope,
    sqlite_url_for_path,
)
from app.discovery.base import compute_jd_hash
from app.discovery.dedup import apply_fetch_result
from app.models import Job, JobSource
from app.schemas import FetchResult, NormalizedJob

REPO_ROOT = Path(__file__).resolve().parents[2]


def _setup_session_factory(tmp_path: Path):
    db_path = tmp_path / "jobs.db"
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url_for_path(db_path))
    command.upgrade(cfg, "head")
    engine = create_sqlite_engine(db_path)
    return engine, create_session_factory(engine)


def _make_job(
    *,
    provider: str = "greenhouse",
    board_id: str = "exampleco",
    external_id: str | None = "101",
    company: str = "Example Co",
    title: str = "Backend Engineer",
    location: str | None = "Bengaluru",
    requisition_id: str | None = None,
    canonical_url: str | None = None,
    observed_at: datetime | None = None,
) -> NormalizedJob:
    url = canonical_url or f"https://boards.greenhouse.io/{board_id}/jobs/{external_id}"
    jd_text = f"{title} at {company}"
    return NormalizedJob(
        provider=provider,  # type: ignore[arg-type]
        board_id=board_id,
        external_id=external_id,
        source_url=url,
        canonical_url=canonical_url,
        requisition_id=requisition_id,
        company=company,
        title=title,
        location=location,
        jd_text=jd_text,
        jd_hash=compute_jd_hash(jd_text),
        observed_at=observed_at or datetime(2026, 12, 16, 1, 0, tzinfo=UTC),
    )


def test_repeat_sync_is_idempotent_and_preserves_distinct_ids(tmp_path: Path) -> None:
    """Verify repeat fetch updates in place while distinct IDs with same title survive."""
    engine, factory = _setup_session_factory(tmp_path)
    try:
        t1 = datetime(2026, 12, 16, 1, 0, tzinfo=UTC)
        t2 = t1 + timedelta(hours=2)

        job_a = _make_job(external_id="101", observed_at=t1)
        job_b = _make_job(external_id="102", observed_at=t1)

        with session_scope(factory) as session:
            s1 = apply_fetch_result(
                session,
                FetchResult(
                    provider="greenhouse", board_id="exampleco", jobs=[job_a], complete=True
                ),
            )
            assert s1.inserted_jobs == 1

        with session_scope(factory) as session:
            job_a_later = _make_job(external_id="101", observed_at=t2)
            s2 = apply_fetch_result(
                session,
                FetchResult(
                    provider="greenhouse",
                    board_id="exampleco",
                    jobs=[job_a_later, job_b],
                    complete=True,
                ),
            )
            assert s2.updated_jobs == 1
            assert s2.inserted_jobs == 1
            assert s2.flagged_possible_duplicates == 1

        with session_scope(factory) as session:
            jobs = session.scalars(select(Job).order_by(Job.id)).all()
            sources = session.scalars(select(JobSource)).all()
            assert len(jobs) == 2
            assert len(sources) == 2
            assert jobs[0].first_seen_at.replace(tzinfo=UTC) == t1
            assert jobs[0].last_seen_at.replace(tzinfo=UTC) == t2
            assert jobs[1].possible_duplicate_of_id == jobs[0].id
    finally:
        engine.dispose()


def test_requisition_id_is_company_scoped_and_cross_source_attaches(tmp_path: Path) -> None:
    """Verify REQ-1 does not collide across companies, while same-company req merges sources."""
    engine, factory = _setup_session_factory(tmp_path)
    try:
        alpha_gh = _make_job(
            provider="greenhouse",
            board_id="alpha",
            external_id="g-1",
            company="Alpha Corp",
            requisition_id="REQ-1",
        )
        beta_gh = _make_job(
            provider="greenhouse",
            board_id="beta",
            external_id="g-2",
            company="Beta Corp",
            requisition_id="REQ-1",
        )
        alpha_lever = _make_job(
            provider="lever",
            board_id="alpha",
            external_id="l-99",
            company="Alpha Corp",
            requisition_id="REQ-1",
        )

        with session_scope(factory) as session:
            apply_fetch_result(
                session,
                FetchResult(
                    provider="greenhouse", board_id="alpha", jobs=[alpha_gh], complete=True
                ),
            )
            apply_fetch_result(
                session,
                FetchResult(provider="greenhouse", board_id="beta", jobs=[beta_gh], complete=True),
            )
            s3 = apply_fetch_result(
                session,
                FetchResult(provider="lever", board_id="alpha", jobs=[alpha_lever], complete=True),
            )
            assert s3.attached_sources == 1

        with session_scope(factory) as session:
            jobs = session.scalars(select(Job).order_by(Job.id)).all()
            sources = session.scalars(select(JobSource)).all()
            assert len(jobs) == 2
            assert len(sources) == 3
            assert len(jobs[0].sources) == 2
            assert len(jobs[1].sources) == 1
    finally:
        engine.dispose()


def test_incomplete_fetch_does_not_close_jobs_and_multi_source_survives(tmp_path: Path) -> None:
    """Verify incomplete fetch keeps jobs active, and multi-source job stays open if one closes."""
    engine, factory = _setup_session_factory(tmp_path)
    try:
        shared_url = "https://jobs.example.com/roles/42"
        src1 = _make_job(
            provider="greenhouse",
            board_id="alpha",
            external_id="g-42",
            company="Alpha",
            canonical_url=shared_url,
        )
        src2 = _make_job(
            provider="lever",
            board_id="alpha",
            external_id="l-42",
            company="Alpha",
            canonical_url=shared_url,
        )

        with session_scope(factory) as session:
            apply_fetch_result(
                session,
                FetchResult(provider="greenhouse", board_id="alpha", jobs=[src1], complete=True),
            )
            apply_fetch_result(
                session,
                FetchResult(provider="lever", board_id="alpha", jobs=[src2], complete=True),
            )

        with session_scope(factory) as session:
            failed = apply_fetch_result(
                session,
                FetchResult(
                    provider="greenhouse",
                    board_id="alpha",
                    jobs=[],
                    complete=False,
                    error="HTTP 503",
                ),
            )
            assert failed.closed_sources == 0
            assert session.scalar(select(Job.active)) is True

        with session_scope(factory) as session:
            gh_closed = apply_fetch_result(
                session,
                FetchResult(provider="greenhouse", board_id="alpha", jobs=[], complete=True),
            )
            assert gh_closed.closed_sources == 1
            assert gh_closed.closed_jobs == 0
            assert session.scalar(select(Job.active)) is True

        with session_scope(factory) as session:
            lever_closed = apply_fetch_result(
                session,
                FetchResult(provider="lever", board_id="alpha", jobs=[], complete=True),
            )
            assert lever_closed.closed_sources == 1
            assert lever_closed.closed_jobs == 1
            assert session.scalar(select(Job.active)) is False
    finally:
        engine.dispose()
