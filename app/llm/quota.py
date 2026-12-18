"""Daily cloud request quota tracking and zero-paid-fallback enforcement (M6)."""

from __future__ import annotations

import json
import os
import threading
from datetime import UTC, datetime
from pathlib import Path

from app.llm.contracts import LLMProviderKind, ProviderUnavailableError
from app.settings import AppSettings

_CLOUD_PROVIDERS = frozenset({"groq", "openrouter", "gemini"})


class ProviderQuotaError(ProviderUnavailableError):
    """Raised when daily cloud quota is reached or a non-free model fallback is attempted."""


def _today_utc_str() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


class ProviderQuotaTracker:
    """Thread-safe local JSON counter enforcing daily_cloud_request_budget and free-only tiers."""

    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings
        self._lock = threading.Lock()
        self._path: Path = settings.data_dir / "provider_quota.json"

    def _read_state(self) -> dict[str, object]:
        today = _today_utc_str()
        if not self._path.is_file():
            return {
                "date": today,
                "cloud_requests_today": 0,
                "by_provider": {},
                "prompt_tokens": 0,
                "completion_tokens": 0,
            }
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        if not isinstance(raw, dict) or raw.get("date") != today:
            return {
                "date": today,
                "cloud_requests_today": 0,
                "by_provider": {},
                "prompt_tokens": 0,
                "completion_tokens": 0,
            }
        return raw

    def _write_state(self, state: dict[str, object]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self._path)

    def assert_can_call(self, provider_kind: LLMProviderKind, model: str) -> None:
        """Enforce zero paid fallback and daily_cloud_request_budget before remote inference."""
        if provider_kind == "openrouter" and ":free" not in model.lower():
            raise ProviderQuotaError(
                f"OpenRouter model '{model}' blocked: only ':free' models are permitted."
            )
        if provider_kind not in _CLOUD_PROVIDERS:
            return
        with self._lock:
            state = self._read_state()
            used = int(state.get("cloud_requests_today") or 0)  # type: ignore[arg-type]
            if used >= self.settings.daily_cloud_request_budget:
                raise ProviderQuotaError(
                    f"Daily cloud request budget exhausted ({used}/"
                    f"{self.settings.daily_cloud_request_budget}). Switch to local Ollama or wait."
                )

    def record_call(
        self,
        provider_kind: LLMProviderKind,
        *,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
    ) -> None:
        """Persist request and token counts cleanly without storing payloads."""
        with self._lock:
            state = self._read_state()
            by_prov = dict(state.get("by_provider") or {})  # type: ignore[arg-type]
            by_prov[provider_kind] = int(by_prov.get(provider_kind, 0)) + 1
            state["by_provider"] = by_prov
            if provider_kind in _CLOUD_PROVIDERS:
                state["cloud_requests_today"] = int(state.get("cloud_requests_today") or 0) + 1  # type: ignore[arg-type]
            if prompt_tokens:
                state["prompt_tokens"] = int(state.get("prompt_tokens") or 0) + int(prompt_tokens)  # type: ignore[arg-type]
            if completion_tokens:
                state["completion_tokens"] = int(state.get("completion_tokens") or 0) + int(  # type: ignore[arg-type]
                    completion_tokens
                )
            self._write_state(state)

    def summary(self) -> dict[str, object]:
        """Return safe daily quota usage summary for CLI/API diagnostics."""
        with self._lock:
            state = self._read_state()
            used = int(state.get("cloud_requests_today") or 0)  # type: ignore[arg-type]
            return {
                "date": state["date"],
                "cloud_requests_used": used,
                "cloud_requests_budget": self.settings.daily_cloud_request_budget,
                "cloud_requests_remaining": max(0, self.settings.daily_cloud_request_budget - used),
                "by_provider": state.get("by_provider", {}),
                "prompt_tokens": state.get("prompt_tokens", 0),
                "completion_tokens": state.get("completion_tokens", 0),
            }


def get_quota_summary(settings: AppSettings) -> dict[str, object]:
    """Read current UTC day's provider quota summary cleanly."""
    return ProviderQuotaTracker(settings).summary()
