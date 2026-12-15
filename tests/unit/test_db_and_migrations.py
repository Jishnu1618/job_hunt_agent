"""Unit tests for SQLite engine PRAGMAs, Alembic migrations, and transactions."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.db import (
    create_session_factory,
    create_sqlite_engine,
    session_scope,
    sqlite_url_for_path,
)
from app.models import Resume

REPO_ROOT = Path(__file__).resolve().parents[2]


def _alembic_config_for(db_path: Path) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url_for_path(db_path))
    return cfg


def test_alembic_upgrade_and_downgrade_on_empty_tmp_db(tmp_path: Path) -> None:
    """Verify migrations cleanly create and revert tables on a fresh temporary DB."""
    db_path = tmp_path / "jobs.db"
    cfg = _alembic_config_for(db_path)

    command.upgrade(cfg, "head")
    engine = create_sqlite_engine(db_path)
    try:
        inspector = inspect(engine)
        assert "resumes" in inspector.get_table_names()

        with engine.connect() as conn:
            assert conn.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
            assert conn.execute(text("PRAGMA journal_mode")).scalar_one().lower() == "wal"
            assert conn.execute(text("PRAGMA busy_timeout")).scalar_one() == 5000
    finally:
        engine.dispose()

    command.downgrade(cfg, "base")
    engine = create_sqlite_engine(db_path)
    try:
        assert "resumes" not in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_session_scope_commits_and_rolls_back_on_unique_violation(tmp_path: Path) -> None:
    """Verify transactional commit and rollback behavior on duplicate resume versions."""
    db_path = tmp_path / "jobs.db"
    command.upgrade(_alembic_config_for(db_path), "head")

    engine = create_sqlite_engine(db_path)
    session_factory = create_session_factory(engine)
    try:
        with session_scope(session_factory) as session:
            session.add(
                Resume(
                    label="backend",
                    version="v1",
                    sha256="0" * 64,
                    local_path="resumes/backend_v1.pdf",
                    skill_tags_json='["Python", "SQL"]',
                    active=True,
                )
            )

        with pytest.raises(IntegrityError):
            with session_scope(session_factory) as session:
                session.add(
                    Resume(
                        label="backend",
                        version="v2",
                        sha256="1" * 64,
                        local_path="resumes/backend_v2.pdf",
                        skill_tags_json='["Python"]',
                        active=True,
                    )
                )
                session.add(
                    Resume(
                        label="backend",
                        version="v1",
                        sha256="2" * 64,
                        local_path="resumes/backend_v1_dup.pdf",
                        skill_tags_json='["Python"]',
                        active=True,
                    )
                )

        with session_scope(session_factory) as session:
            versions = session.scalars(select(Resume.version)).all()
            assert versions == ["v1"]
    finally:
        engine.dispose()
