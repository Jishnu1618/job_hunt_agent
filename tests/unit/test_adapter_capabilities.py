"""Unit tests for v3.1 source adapter capability declarations and board-only coverage."""

from __future__ import annotations

from pathlib import Path

import httpx
from alembic import command
from alembic.config import Config

from app.cli import main
from app.db import create_session_factory, create_sqlite_engine, sqlite_url_for_path
from app.discovery.ashby import ASHBY_CAPABILITIES, fetch_ashby_jobs
from app.discovery.greenhouse import GREENHOUSE_CAPABILITIES, fetch_greenhouse_jobs
from app.discovery.lever import LEVER_CAPABILITIES, fetch_lever_jobs
from app.discovery.manual import MANUAL_CAPABILITIES
from app.discovery.service import get_adapter_capabilities, run_discovery
from app.schemas import TargetConfig
from app.settings import AppSettings

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"


def test_declared_adapter_capabilities() -> None:
    """Verify each provider declares explicit board/query/description capabilities."""
    assert get_adapter_capabilities("greenhouse") == GREENHOUSE_CAPABILITIES
    assert get_adapter_capabilities("lever") == LEVER_CAPABILITIES
    assert get_adapter_capabilities("ashby") == ASHBY_CAPABILITIES
    assert get_adapter_capabilities("manual") == MANUAL_CAPABILITIES

    for provider in ("greenhouse", "lever", "ashby"):
        caps = get_adapter_capabilities(provider)
        assert caps.list_board is True
        assert caps.search_query is False
        assert caps.get_description is True

    assert MANUAL_CAPABILITIES.list_board is False
    assert MANUAL_CAPABILITIES.search_query is False
    assert MANUAL_CAPABILITIES.get_description is True


def test_adapters_attach_capabilities_without_title_filtering() -> None:
    """Verify board adapters return all postings regardless of title and tag capabilities."""
    gh_bytes = (FIXTURES_DIR / "greenhouse_jobs.json").read_bytes()
    lever_bytes = (FIXTURES_DIR / "lever_jobs.json").read_bytes()
    ashby_bytes = (FIXTURES_DIR / "ashby_jobs.json").read_bytes()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "greenhouse.io" in url:
            return httpx.Response(200, content=gh_bytes)
        if "lever.co" in url:
            return httpx.Response(200, content=lever_bytes)
        if "ashbyhq.com" in url:
            return httpx.Response(200, content=ashby_bytes)
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        gh_res = fetch_greenhouse_jobs(
            TargetConfig(provider="greenhouse", board="ex", company="Ex", enabled=True),
            client=client,
            sleep_fn=lambda _s: None,
        )
        lv_res = fetch_lever_jobs(
            TargetConfig(provider="lever", board="ex", company="Ex", enabled=True),
            client=client,
            sleep_fn=lambda _s: None,
        )
        ab_res = fetch_ashby_jobs(
            TargetConfig(provider="ashby", board="ex", company="Ex", enabled=True),
            client=client,
            sleep_fn=lambda _s: None,
        )
    finally:
        client.close()

    assert gh_res.capabilities == GREENHOUSE_CAPABILITIES and len(gh_res.jobs) == 2
    assert lv_res.capabilities == LEVER_CAPABILITIES and len(lv_res.jobs) == 1
    assert ab_res.capabilities == ASHBY_CAPABILITIES and len(ab_res.jobs) == 1


def test_discovery_reports_board_only_coverage_honestly(tmp_path: Path, capsys: object) -> None:
    """Verify discovery reports board-only coverage and manual import guidance."""
    settings = AppSettings(base_dir=tmp_path)
    settings.ensure_runtime_directories()
    assert settings.db_path is not None

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url_for_path(settings.db_path))
    command.upgrade(cfg, "head")

    engine = create_sqlite_engine(settings.db_path)
    factory = create_session_factory(engine)
    try:
        report = run_discovery(
            settings,
            factory,
            targets_path=REPO_ROOT / "config" / "targets.example.yaml",
            dry_run=True,
        )
        assert report.board_only_coverage is True
    finally:
        engine.dispose()

    code = main(
        ["discover", "--targets", str(REPO_ROOT / "config" / "targets.example.yaml")],
        settings=settings,
    )
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert code == 0
    assert "coverage=board_only" in captured.out
    assert "import-job" in captured.out
