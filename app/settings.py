"""Validated application settings with safe local-only defaults."""

from __future__ import annotations

import ipaddress
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _is_loopback_host(host: str) -> bool:
    """Return True only when host is localhost or a loopback IP address."""
    normalized = host.strip().lower().strip("[]")
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _resolve_safe_path(raw: Path, base_dir: Path, field_name: str) -> Path:
    """Resolve a path against base_dir after rejecting explicit traversal segments."""
    if not raw.is_absolute() and ".." in raw.parts:
        raise ValueError(f"{field_name} must not contain '..' path traversal segments")
    candidate = raw if raw.is_absolute() else base_dir / raw
    return candidate.resolve()


def _assert_within_directory(path: Path, parent: Path, field_name: str, parent_name: str) -> None:
    """Ensure a configured file or subdirectory stays inside its owning directory."""
    if path == parent or not path.is_relative_to(parent):
        raise ValueError(f"{field_name} ({path}) must stay inside {parent_name} ({parent})")


class AppSettings(BaseSettings):
    """Typed local-first configuration with safe defaults and path boundaries."""

    model_config = SettingsConfigDict(
        env_prefix="JOB_ENGINE_",
        env_file=None,
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    base_dir: Path = Field(default_factory=Path.cwd)
    data_dir: Path = Path("data")
    resumes_dir: Path = Path("resumes")
    config_dir: Path = Path("config")

    db_path: Path | None = None
    backups_dir: Path | None = None
    logs_dir: Path | None = None

    profile_path: Path | None = None
    targets_path: Path | None = None
    sources_path: Path | None = None
    qa_bank_path: Path | None = None
    kill_switch_path: Path | None = None

    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1024, le=65535)

    enable_public_llm: bool = False
    public_llm_provider: Literal["none", "groq", "openrouter", "gemini"] = "none"
    bulk_public_llm_provider: Literal["none", "groq", "openrouter", "gemini"] = "none"
    enable_sanitized_cloud_planning: bool = False
    enable_local_llm: bool = False
    ollama_base_url: str = "http://127.0.0.1:11434"
    daily_cloud_request_budget: int = Field(default=50, ge=1, le=500)

    enable_gmail_sync: bool = False
    enable_form_assistant: bool = False
    enable_screenshots: bool = False
    retain_raw_email_bodies: bool = False

    log_retention_days: int = Field(default=30, ge=1, le=3650)
    screenshot_retention_days: int = Field(default=14, ge=1, le=365)
    backup_keep_count: int = Field(default=3, ge=1, le=100)

    @field_validator("api_host")
    @classmethod
    def _validate_api_host(cls, value: str) -> str:
        if not _is_loopback_host(value):
            raise ValueError("api_host must be a loopback address (e.g., 127.0.0.1 or localhost)")
        return value.strip()

    @field_validator("ollama_base_url")
    @classmethod
    def _validate_ollama_url(cls, value: str) -> str:
        parsed = urlparse(value.strip())
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("ollama_base_url must use http or https")
        if parsed.username or parsed.password:
            raise ValueError("ollama_base_url must not include credentials")
        if not parsed.hostname or not _is_loopback_host(parsed.hostname):
            raise ValueError("ollama_base_url must point to a loopback host")
        return value.strip().rstrip("/")

    @model_validator(mode="after")
    def _normalize_and_validate(self) -> AppSettings:
        resolved_base = self.base_dir.resolve()
        resolved_data = _resolve_safe_path(self.data_dir, resolved_base, "data_dir")
        resolved_resumes = _resolve_safe_path(self.resumes_dir, resolved_base, "resumes_dir")
        resolved_config = _resolve_safe_path(self.config_dir, resolved_base, "config_dir")

        if resolved_resumes.is_relative_to(resolved_config) or resolved_config.is_relative_to(
            resolved_resumes
        ):
            raise ValueError("resumes_dir and config_dir must not overlap")

        resolved_db = (
            resolved_data / "jobs.db"
            if self.db_path is None
            else _resolve_safe_path(self.db_path, resolved_base, "db_path")
        )
        resolved_backups = (
            resolved_data / "backups"
            if self.backups_dir is None
            else _resolve_safe_path(self.backups_dir, resolved_base, "backups_dir")
        )
        resolved_logs = (
            resolved_data / "logs"
            if self.logs_dir is None
            else _resolve_safe_path(self.logs_dir, resolved_base, "logs_dir")
        )

        _assert_within_directory(resolved_db, resolved_data, "db_path", "data_dir")
        _assert_within_directory(resolved_backups, resolved_data, "backups_dir", "data_dir")
        _assert_within_directory(resolved_logs, resolved_data, "logs_dir", "data_dir")

        resolved_profile = (
            resolved_config / "profile.json"
            if self.profile_path is None
            else _resolve_safe_path(self.profile_path, resolved_base, "profile_path")
        )
        resolved_targets = (
            resolved_config / "targets.yaml"
            if self.targets_path is None
            else _resolve_safe_path(self.targets_path, resolved_base, "targets_path")
        )
        resolved_sources = (
            resolved_config / "sources.yaml"
            if self.sources_path is None
            else _resolve_safe_path(self.sources_path, resolved_base, "sources_path")
        )
        resolved_qa_bank = (
            resolved_config / "qa_bank.json"
            if self.qa_bank_path is None
            else _resolve_safe_path(self.qa_bank_path, resolved_base, "qa_bank_path")
        )
        resolved_kill_switch = (
            resolved_config / "kill_switch.flag"
            if self.kill_switch_path is None
            else _resolve_safe_path(self.kill_switch_path, resolved_base, "kill_switch_path")
        )

        _assert_within_directory(resolved_profile, resolved_config, "profile_path", "config_dir")
        _assert_within_directory(resolved_targets, resolved_config, "targets_path", "config_dir")
        _assert_within_directory(resolved_sources, resolved_config, "sources_path", "config_dir")
        _assert_within_directory(resolved_qa_bank, resolved_config, "qa_bank_path", "config_dir")
        _assert_within_directory(
            resolved_kill_switch, resolved_config, "kill_switch_path", "config_dir"
        )

        if not self.enable_public_llm and self.public_llm_provider != "none":
            raise ValueError("public_llm_provider must be 'none' when enable_public_llm is false")
        if not self.enable_public_llm and self.bulk_public_llm_provider != "none":
            raise ValueError(
                "bulk_public_llm_provider must be 'none' when enable_public_llm is false"
            )
        if self.enable_public_llm and self.public_llm_provider == "none":
            raise ValueError("public_llm_provider must be selected when enable_public_llm is true")

        object.__setattr__(self, "base_dir", resolved_base)
        object.__setattr__(self, "data_dir", resolved_data)
        object.__setattr__(self, "resumes_dir", resolved_resumes)
        object.__setattr__(self, "config_dir", resolved_config)
        object.__setattr__(self, "db_path", resolved_db)
        object.__setattr__(self, "backups_dir", resolved_backups)
        object.__setattr__(self, "logs_dir", resolved_logs)
        object.__setattr__(self, "profile_path", resolved_profile)
        object.__setattr__(self, "targets_path", resolved_targets)
        object.__setattr__(self, "sources_path", resolved_sources)
        object.__setattr__(self, "qa_bank_path", resolved_qa_bank)
        object.__setattr__(self, "kill_switch_path", resolved_kill_switch)
        return self

    def ensure_runtime_directories(self) -> None:
        """Create owned local runtime directories explicitly on demand."""
        for directory in (
            self.data_dir,
            self.backups_dir,
            self.logs_dir,
            self.resumes_dir,
            self.config_dir,
        ):
            if directory is not None:
                directory.mkdir(parents=True, exist_ok=True)

    def safe_summary(self) -> dict[str, str | int | bool]:
        """Return non-secret configuration diagnostics safe for CLI/API status output."""
        return {
            "api_host": self.api_host,
            "api_port": self.api_port,
            "enable_public_llm": self.enable_public_llm,
            "public_llm_provider": self.public_llm_provider,
            "bulk_public_llm_provider": self.bulk_public_llm_provider,
            "enable_sanitized_cloud_planning": self.enable_sanitized_cloud_planning,
            "enable_local_llm": self.enable_local_llm,
            "daily_cloud_request_budget": self.daily_cloud_request_budget,
            "enable_gmail_sync": self.enable_gmail_sync,
            "enable_form_assistant": self.enable_form_assistant,
            "enable_screenshots": self.enable_screenshots,
            "retain_raw_email_bodies": self.retain_raw_email_bodies,
            "log_retention_days": self.log_retention_days,
            "screenshot_retention_days": self.screenshot_retention_days,
            "backup_keep_count": self.backup_keep_count,
        }


def load_settings(env_file: Path | None = None) -> AppSettings:
    """Load validated settings from environment variables and an optional .env file."""
    resolved_env_file = env_file
    if resolved_env_file is None:
        default_env = Path.cwd() / ".env"
        if default_env.is_file():
            resolved_env_file = default_env
    return AppSettings(_env_file=resolved_env_file)
