"""Unit tests for M0 CLI init, health, and sources.example.yaml validation."""

from __future__ import annotations

from pathlib import Path

import yaml

from app.cli import main
from app.schemas import SourcesFileConfig
from app.settings import AppSettings

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_sources_example_yaml_validates_with_safe_defaults() -> None:
    """Verify config/sources.example.yaml validates and disables unapproved browser sources."""
    raw = yaml.safe_load(
        (REPO_ROOT / "config" / "sources.example.yaml").read_text(encoding="utf-8")
    )
    cfg = SourcesFileConfig.model_validate(raw)

    assert len(cfg.sources) == 3
    assert cfg.limits.total_llm_calls == 60
    for src in cfg.sources:
        if src.access_mode == "browser":
            assert src.enabled is False
            assert src.access_status == "pending_review"


def test_cli_init_and_health_lifecycle(tmp_path: Path, capsys: object) -> None:
    """Verify health fails before init and passes cleanly after init runs migrations."""
    settings = AppSettings(base_dir=tmp_path)

    assert main(["health"], settings=settings) == 1
    out_before = capsys.readouterr().out  # type: ignore[attr-defined]
    assert "Health FAIL" in out_before

    assert main(["init"], settings=settings) == 0
    assert settings.db_path is not None and settings.db_path.is_file()

    assert main(["health"], settings=settings) == 0
    out_after = capsys.readouterr().out  # type: ignore[attr-defined]
    assert "db_exists=True" in out_after


def test_cli_sources_list_with_example_file(tmp_path: Path, capsys: object) -> None:
    """Verify sources list CLI parses and displays sources.example.yaml."""
    settings = AppSettings(base_dir=tmp_path)
    code = main(
        ["sources", "list", "--path", str(REPO_ROOT / "config" / "sources.example.yaml")],
        settings=settings,
    )
    out = capsys.readouterr().out  # type: ignore[attr-defined]
    assert code == 0
    assert "aggregator_1" in out
    assert "total_llm_calls=60" in out
