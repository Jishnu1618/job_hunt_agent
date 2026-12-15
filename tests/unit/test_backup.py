"""Unit tests for SQLite online backup, restore verification, and retention."""

from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path

from alembic import command
from alembic.config import Config

from app.backup import create_backup, restore_backup_to_dir
from app.cli import main
from app.db import (
    create_session_factory,
    create_sqlite_engine,
    session_scope,
    sqlite_url_for_path,
)
from app.models import Resume
from app.settings import AppSettings

REPO_ROOT = Path(__file__).resolve().parents[2]


def _setup_test_workspace(tmp_path: Path) -> AppSettings:
    settings = AppSettings(base_dir=tmp_path, backup_keep_count=2)
    settings.ensure_runtime_directories()
    assert settings.db_path is not None

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url_for_path(settings.db_path))
    command.upgrade(cfg, "head")

    engine = create_sqlite_engine(settings.db_path)
    try:
        with session_scope(create_session_factory(engine)) as session:
            session.add(
                Resume(
                    label="backend",
                    version="v1",
                    sha256="a" * 64,
                    local_path="backend_v1.pdf",
                    skill_tags_json='["Python"]',
                    active=True,
                )
            )
    finally:
        engine.dispose()

    (settings.config_dir / "profile.json").write_text(
        json.dumps({"schema_version": 1}), encoding="utf-8"
    )
    (settings.config_dir / "token.json").write_text('{"token": "secret"}', encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=123", encoding="utf-8")
    (settings.resumes_dir / "backend_v1.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    assert settings.logs_dir is not None
    (settings.logs_dir / "engine.log").write_text("log line", encoding="utf-8")
    return settings


def test_backup_excludes_secrets_and_restores_cleanly(tmp_path: Path) -> None:
    """Verify backup excludes tokens/logs/resumes by default and restores to temp dir."""
    settings = _setup_test_workspace(tmp_path)
    result = create_backup(settings, include_resumes=False, verify_restore=True)

    assert result.archive_path.is_file()
    assert result.verified_restore is True
    assert result.integrity_ok is True
    assert "jobs.db" in result.included_files
    assert "config/profile.json" in result.included_files
    assert "resumes/backend_v1.pdf" not in result.included_files

    with zipfile.ZipFile(result.archive_path, "r") as zf:
        names = set(zf.namelist())
        assert "config/token.json" not in names
        assert ".env" not in names
        assert "engine.log" not in names

    restore_dir = tmp_path / "restore_target"
    restored = restore_backup_to_dir(result.archive_path, restore_dir)
    assert restored.integrity_ok is True

    conn = sqlite3.connect(str(restored.db_path))
    try:
        rows = conn.execute("SELECT label, version FROM resumes").fetchall()
        assert rows == [("backend", "v1")]
    finally:
        conn.close()


def test_backup_opt_in_resumes_and_retention_pruning(tmp_path: Path) -> None:
    """Verify opt-in resumes and retention pruning keep newest backups without touching extras."""
    settings = _setup_test_workspace(tmp_path)
    assert settings.backups_dir is not None
    unrelated = settings.backups_dir / "notes.txt"
    unrelated.write_text("keep me", encoding="utf-8")

    r1 = create_backup(settings, include_resumes=True, verify_restore=True)
    assert "resumes/backend_v1.pdf" in r1.included_files

    create_backup(settings, include_resumes=False, verify_restore=False)
    r3 = create_backup(settings, include_resumes=False, verify_restore=False)

    assert r3.pruned_count == 1
    archives = sorted(settings.backups_dir.glob("backup-*.zip"))
    assert len(archives) == 2
    assert unrelated.is_file()


def test_cli_backup_command_handles_success_and_missing_db(tmp_path: Path) -> None:
    """Verify CLI backup returns 0 on valid DB and 1 when DB is missing."""
    missing_settings = AppSettings(base_dir=tmp_path / "empty")
    assert main(["backup"], settings=missing_settings) == 1

    valid_settings = _setup_test_workspace(tmp_path / "valid")
    assert main(["backup", "--include-resumes"], settings=valid_settings) == 0
