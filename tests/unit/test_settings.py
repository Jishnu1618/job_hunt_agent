"""Unit tests for validated settings and synthetic sample configurations."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from app.settings import AppSettings, load_settings

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_default_settings_are_local_only_and_safe(tmp_path: Path) -> None:
    """Verify defaults disable AI/email/automation and bind only to loopback."""
    settings = AppSettings(base_dir=tmp_path)

    assert settings.api_host == "127.0.0.1"
    assert settings.api_port == 8000
    assert settings.ollama_base_url == "http://127.0.0.1:11434"
    assert settings.enable_public_llm is False
    assert settings.public_llm_provider == "none"
    assert settings.enable_local_llm is False
    assert settings.enable_gmail_sync is False
    assert settings.enable_form_assistant is False
    assert settings.enable_screenshots is False
    assert settings.retain_raw_email_bodies is False

    assert settings.data_dir == (tmp_path / "data").resolve()
    assert settings.db_path == (tmp_path / "data" / "jobs.db").resolve()
    assert settings.backups_dir == (tmp_path / "data" / "backups").resolve()
    assert settings.logs_dir == (tmp_path / "data" / "logs").resolve()
    assert settings.profile_path == (tmp_path / "config" / "profile.json").resolve()
    assert settings.targets_path == (tmp_path / "config" / "targets.yaml").resolve()


def test_ensure_runtime_directories_creates_owned_dirs_on_demand(tmp_path: Path) -> None:
    """Verify runtime directories are only created when explicitly requested."""
    settings = AppSettings(base_dir=tmp_path)
    assert not settings.data_dir.exists()
    assert not settings.resumes_dir.exists()

    settings.ensure_runtime_directories()

    assert settings.data_dir.is_dir()
    assert settings.backups_dir is not None and settings.backups_dir.is_dir()
    assert settings.logs_dir is not None and settings.logs_dir.is_dir()
    assert settings.resumes_dir.is_dir()
    assert settings.config_dir.is_dir()


@pytest.mark.parametrize(
    "bad_host",
    ["0.0.0.0", "192.168.1.25", "example.com"],  # noqa: S104
)
def test_rejects_non_loopback_api_host(tmp_path: Path, bad_host: str) -> None:
    """Verify API binding refuses non-loopback addresses."""
    with pytest.raises(ValidationError, match="api_host"):
        AppSettings(base_dir=tmp_path, api_host=bad_host)


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://api.groq.com/openai/v1",
        "http://user:pass@127.0.0.1:11434",
        "ftp://127.0.0.1:11434",
    ],
)
def test_rejects_unsafe_ollama_url(tmp_path: Path, bad_url: str) -> None:
    """Verify local Ollama endpoint rejects remote hosts, credentials, and bad schemes."""
    with pytest.raises(ValidationError, match="ollama_base_url"):
        AppSettings(base_dir=tmp_path, ollama_base_url=bad_url)


def test_rejects_path_traversal_and_directory_escape(tmp_path: Path) -> None:
    """Verify path traversal and out-of-bounds subpaths are rejected."""
    with pytest.raises(ValidationError, match="traversal"):
        AppSettings(base_dir=tmp_path, data_dir=Path("../outside"))

    with pytest.raises(ValidationError, match="db_path"):
        AppSettings(base_dir=tmp_path, db_path=tmp_path / "outside.db")

    with pytest.raises(ValidationError, match="profile_path"):
        AppSettings(base_dir=tmp_path, profile_path=tmp_path / "data" / "profile.json")

    with pytest.raises(ValidationError, match="resumes_dir"):
        AppSettings(
            base_dir=tmp_path,
            resumes_dir=tmp_path / "config" / "resumes",
            config_dir=tmp_path / "config",
        )


def test_rejects_inconsistent_public_llm_settings(tmp_path: Path) -> None:
    """Verify public LLM provider and enable flag cannot contradict each other."""
    with pytest.raises(ValidationError, match="public_llm_provider"):
        AppSettings(base_dir=tmp_path, enable_public_llm=False, public_llm_provider="groq")

    with pytest.raises(ValidationError, match="public_llm_provider"):
        AppSettings(base_dir=tmp_path, enable_public_llm=True, public_llm_provider="none")


def test_env_example_loads_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify .env.example parses cleanly into safe AppSettings."""
    monkeypatch.chdir(REPO_ROOT)
    settings = load_settings(env_file=REPO_ROOT / ".env.example")
    summary = settings.safe_summary()

    assert summary["api_host"] == "127.0.0.1"
    assert summary["enable_public_llm"] is False
    assert summary["enable_gmail_sync"] is False
    assert summary["enable_form_assistant"] is False


def test_example_profile_and_targets_are_synthetic_and_valid() -> None:
    """Verify sample profile JSON and targets YAML contain only synthetic placeholders."""
    profile_data = json.loads(
        (REPO_ROOT / "config" / "profile.example.json").read_text(encoding="utf-8")
    )
    assert profile_data["schema_version"] == 1
    assert profile_data["identity"]["email"].endswith(".invalid")
    assert profile_data["skills"]

    targets_data = yaml.safe_load(
        (REPO_ROOT / "config" / "targets.example.yaml").read_text(encoding="utf-8")
    )
    assert isinstance(targets_data, dict)
    assert len(targets_data["targets"]) == 1
    first_target = targets_data["targets"][0]
    assert first_target["provider"] == "greenhouse"
    assert first_target["board"] == "replace_with_verified_board_slug"
    assert first_target["enabled"] is False
