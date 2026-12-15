"""Integration tests for discovery orchestration, manual import, and CLI."""

from __future__ import annotations

from pathlib import Path

import httpx
import yaml
from alembic import command
from alembic.config import Config

from app.cli import main
from app.db import create_session_factory, create_sqlite_engine, sqlite_url_for_path
from app.discovery.service import list_jobs, run_discovery
from app.settings import AppSettings

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"


def _init_db(tmp_path: Path) -> AppSettings:
    settings = AppSettings(base_dir=tmp_path)
    settings.ensure_runtime_directories()
    assert settings.db_path is not None
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url_for_path(settings.db_path))
    command.upgrade(cfg, "head")
    return settings


def test_run_discovery_multi_provider_idempotent_and_partial_failure_safe(
    tmp_path: Path,
) -> None:
    """Verify multi-source discovery persists healthy boards and survives one 503 failure."""
    settings = _init_db(tmp_path)
    assert settings.targets_path is not None
    assert settings.db_path is not None

    targets_payload = {
        "targets": [
            {"provider": "greenhouse", "board": "ghco", "company": "GH Co", "enabled": True},
            {"provider": "lever", "board": "leverco", "company": "Lever Co", "enabled": True},
            {"provider": "ashby", "board": "ashbyco", "company": "Ashby Co", "enabled": True},
            {"provider": "greenhouse", "board": "broken", "company": "Broken Co", "enabled": True},
            {
                "provider": "greenhouse",
                "board": "disabled",
                "company": "Disabled Co",
                "enabled": False,
            },
        ]
    }
    settings.targets_path.write_text(yaml.safe_dump(targets_payload), encoding="utf-8")

    gh_bytes = (FIXTURES_DIR / "greenhouse_jobs.json").read_bytes()
    lever_bytes = (FIXTURES_DIR / "lever_jobs.json").read_bytes()
    ashby_bytes = (FIXTURES_DIR / "ashby_jobs.json").read_bytes()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/ghco/" in url:
            return httpx.Response(200, content=gh_bytes)
        if "/leverco?" in url:
            return httpx.Response(200, content=lever_bytes)
        if "/ashbyco" in url:
            return httpx.Response(200, content=ashby_bytes)
        if "/broken/" in url:
            return httpx.Response(503, text="Service Unavailable")
        raise AssertionError(f"Unexpected URL fetched: {url}")

    engine = create_sqlite_engine(settings.db_path)
    factory = create_session_factory(engine)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        dry_report = run_discovery(
            settings, factory, client=client, dry_run=True, sleep_fn=lambda _s: None
        )
        assert dry_report.targets_processed == 4
        assert len(dry_report.errors) == 1
        assert list_jobs(factory) == []

        first = run_discovery(settings, factory, client=client, sleep_fn=lambda _s: None)
        assert len(first.errors) == 1
        jobs_after_first = list_jobs(factory)
        assert len(jobs_after_first) == 4

        second = run_discovery(settings, factory, client=client, sleep_fn=lambda _s: None)
        assert len(second.errors) == 1
        jobs_after_second = list_jobs(factory)
        assert len(jobs_after_second) == 4
        assert sum(o.updated_jobs for o in second.outcomes if o.complete) == 4
    finally:
        client.close()
        engine.dispose()


def test_cli_discover_import_and_list_workflow(tmp_path: Path, capsys: object) -> None:
    """Verify CLI discover, import-job (pasted JD + unsafe URL rejection), and jobs list."""
    settings = _init_db(tmp_path)

    # Disabled example targets file runs with 0 errors.
    code_discover = main(
        ["discover", "--targets", str(REPO_ROOT / "config" / "targets.example.yaml")],
        settings=settings,
    )
    assert code_discover == 0

    # Unsafe URL rejected cleanly with nonzero exit code.
    code_bad_import = main(
        [
            "import-job",
            "--company",
            "Unsafe Co",
            "--url",
            "http://127.0.0.1/job/1",
        ],
        settings=settings,
    )
    assert code_bad_import == 1

    # Pasted JD import succeeds and appears in jobs list.
    code_good_import = main(
        [
            "import-job",
            "--company",
            "Manual Co",
            "--title",
            "Backend Intern",
            "--location",
            "Remote",
            "--jd-text",
            "Build Python APIs and PostgreSQL schemas.",
        ],
        settings=settings,
    )
    assert code_good_import == 0

    code_list = main(["jobs", "list"], settings=settings)
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert code_list == 0
    assert "Backend Intern @ Manual Co" in captured.out
