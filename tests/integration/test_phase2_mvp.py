"""Integration tests for Phase 2 score caching, triage, and manual application tracking."""

from __future__ import annotations

import json
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import select

from app.cli import main
from app.db import create_session_factory, create_sqlite_engine, sqlite_url_for_path
from app.models import Application, ApplicationEvent
from app.profile import CandidateProfile, compute_file_sha256
from app.ranking import load_scoring_config
from app.settings import AppSettings
from app.tracking import get_latest_cached_score, rank_active_jobs

REPO_ROOT = Path(__file__).resolve().parents[2]


def _setup_mvp_env(tmp_path: Path) -> AppSettings:
    settings = AppSettings(base_dir=tmp_path)
    settings.ensure_runtime_directories()
    assert settings.db_path is not None
    assert settings.profile_path is not None

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url_for_path(settings.db_path))
    command.upgrade(cfg, "head")

    pdf_path = settings.resumes_dir / "backend_v1.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n%%EOF\n")

    profile = {
        "schema_version": 1,
        "profile_version": 1,
        "identity": {"name": "Example Candidate", "email": "candidate@example.invalid"},
        "education": {"degree": "B.Tech", "graduation_year": 2027},
        "preferences": {
            "role_families": ["backend", "software"],
            "locations": ["Bengaluru", "Remote"],
            "employment_types": ["internship"],
            "max_required_experience_years": 2,
            "avoid_roles": ["manual_qa"],
        },
        "skills": [
            {"name": "Python", "level": "ready", "evidence": ["project_demo"]},
            {"name": "PostgreSQL", "level": "ready", "evidence": ["project_demo"]},
        ],
        "projects": [
            {"id": "project_demo", "title": "Demo API", "skills": ["Python", "PostgreSQL"]}
        ],
        "resumes": [
            {
                "id": "backend_v1",
                "label": "backend",
                "version": "v1",
                "local_path": "backend_v1.pdf",
                "sha256": compute_file_sha256(pdf_path),
                "skill_tags": ["Python", "PostgreSQL"],
                "active": True,
            }
        ],
    }
    settings.profile_path.write_text(json.dumps(profile), encoding="utf-8")
    (settings.config_dir / "scoring.yaml").write_text(
        (REPO_ROOT / "config" / "scoring.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return settings


def test_score_cache_invalidation_and_staleness_check(tmp_path: Path) -> None:
    """Verify ranking caches hits and marks prior scores stale on profile_version bump."""
    settings = _setup_mvp_env(tmp_path)
    assert settings.db_path is not None
    assert settings.profile_path is not None

    assert (
        main(
            [
                "import-job",
                "--company",
                "Example Co",
                "--title",
                "Backend Engineering Intern",
                "--location",
                "Remote",
                "--jd-text",
                "Required: Python, PostgreSQL. 0-1 years experience.",
            ],
            settings=settings,
        )
        == 0
    )

    profile_data = json.loads(settings.profile_path.read_text(encoding="utf-8"))
    profile_v1 = CandidateProfile.model_validate(profile_data)
    scoring_cfg = load_scoring_config(settings.config_dir / "scoring.yaml")

    engine = create_sqlite_engine(settings.db_path)
    factory = create_session_factory(engine)
    try:
        first_run = rank_active_jobs(factory, profile_v1, scoring_cfg)
        assert len(first_run) == 1
        assert first_run[0].cache_hit is False

        second_run = rank_active_jobs(factory, profile_v1, scoring_cfg)
        assert second_run[0].cache_hit is True

        with factory() as session:
            latest = get_latest_cached_score(
                session, first_run[0].job_id, current_profile_version=2
            )
            assert latest is not None
            assert latest[1] is True

        profile_data["profile_version"] = 2
        profile_v2 = CandidateProfile.model_validate(profile_data)
        third_run = rank_active_jobs(factory, profile_v2, scoring_cfg)
        assert third_run[0].cache_hit is False
    finally:
        engine.dispose()


def test_end_to_end_cli_rank_shortlist_and_confirmed_application(
    tmp_path: Path, capsys: object
) -> None:
    """Verify shortlist does not apply, unconfirmed record aborts, and confirmed record saves."""
    settings = _setup_mvp_env(tmp_path)
    assert settings.db_path is not None

    assert (
        main(
            [
                "import-job",
                "--company",
                "Acme Labs",
                "--title",
                "Backend Intern",
                "--location",
                "Remote",
                "--jd-text",
                "Required: Python, PostgreSQL. 0-1 years.",
            ],
            settings=settings,
        )
        == 0
    )
    assert (
        main(
            [
                "import-job",
                "--company",
                "Acme Labs",
                "--title",
                "Software Engineer Intern",
                "--location",
                "Bengaluru",
                "--jd-text",
                "Required: Python. 0-1 years.",
            ],
            settings=settings,
        )
        == 0
    )

    assert main(["rank"], settings=settings) == 0
    assert main(["jobs", "shortlist", "1"], settings=settings) == 0

    engine = create_sqlite_engine(settings.db_path)
    factory = create_session_factory(engine)
    try:
        with factory() as session:
            assert session.scalars(select(Application)).all() == []
    finally:
        engine.dispose()

    # Declined confirmation must NOT record an application.
    assert (
        main(
            ["applications", "record", "1"],
            settings=settings,
            prompt_fn=lambda _prompt: "no",
        )
        == 1
    )

    # Confirmed application saves Application + Event and links submitted resume.
    assert (
        main(
            [
                "applications",
                "record",
                "1",
                "--resume-label",
                "backend",
                "--resume-version",
                "v1",
            ],
            settings=settings,
            prompt_fn=lambda _prompt: "yes",
        )
        == 0
    )

    # Duplicate application for same job requires explicit --confirm-reapply.
    assert (
        main(
            ["applications", "record", "1", "--confirm"],
            settings=settings,
        )
        == 1
    )

    # Second role at same company warns about recent application but succeeds when confirmed.
    assert (
        main(
            ["applications", "record", "2", "--confirm", "--submitted-now"],
            settings=settings,
        )
        == 0
    )
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert "Recent application" in captured.out

    engine = create_sqlite_engine(settings.db_path)
    factory = create_session_factory(engine)
    try:
        with factory() as session:
            apps = session.scalars(select(Application).order_by(Application.id)).all()
            events = session.scalars(select(ApplicationEvent).order_by(ApplicationEvent.id)).all()
            assert len(apps) == 2
            assert apps[0].submitted_resume_id is not None
            assert apps[0].submitted_at is None
            assert apps[1].submitted_at is not None
            assert len(events) == 2
            assert events[0].event_type == "APPLIED_CONFIRMED"
    finally:
        engine.dispose()
