"""Concrete fake, local Ollama, and opt-in Groq/OpenRouter LLM provider implementations."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import Any

import httpx

from app.llm.contracts import (
    DataClassification,
    LLMProviderKind,
    LLMRequest,
    LLMResponse,
    ProviderUnavailableError,
    enforce_llm_privacy_policy,
)
from app.llm.quota import ProviderQuotaTracker
from app.settings import AppSettings

DEFAULT_OLLAMA_MODEL = "qwen3.5:4b"
DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"
DEFAULT_OPENROUTER_MODEL = "meta-llama/llama-3.3-70b-instruct:free"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"


def load_runtime_secret(service_name: str, env_var: str) -> str | None:
    """Load an API secret from Windows Credential Manager (keyring) or explicit env var."""
    try:
        import keyring  # type: ignore[import-not-found]
    except ImportError:
        keyring = None

    if keyring is not None:
        try:
            secret = keyring.get_password("hitl-job-engine", service_name)
            if secret and secret.strip():
                return secret.strip()
        except OSError:
            pass

    env_val = os.environ.get(env_var, "").strip()
    return env_val or None


class FakeLLMProvider:
    """Deterministic fake provider for offline unit and integration tests."""

    provider_kind: LLMProviderKind = "fake"

    def __init__(
        self,
        responses: list[str] | Callable[[LLMRequest], str] | None = None,
        *,
        model: str = "fake-model-v1",
    ) -> None:
        self._responses = list(responses) if isinstance(responses, list) else None
        self._handler = responses if callable(responses) else None
        self.model = model
        self.requests_seen: list[LLMRequest] = []

    def generate_json(self, request: LLMRequest) -> LLMResponse:
        """Return queued or callback-computed JSON without network I/O."""
        self.requests_seen.append(request)
        if self._handler is not None:
            raw = self._handler(request)
        elif self._responses:
            raw = self._responses.pop(0)
        else:
            raise ProviderUnavailableError("FakeLLMProvider has no remaining queued responses.")
        return LLMResponse(provider="fake", model=request.model or self.model, raw_text=raw)


def _post_with_retry(
    *,
    client: httpx.Client | None,
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None,
    timeout_seconds: float,
    max_retries: int,
    backoff_seconds: float,
    label: str,
) -> httpx.Response:
    """Execute bounded HTTP POST retries on 429/503/network errors without paid fallback."""
    owns_client = client is None
    active = (
        httpx.Client(timeout=timeout_seconds, follow_redirects=False)
        if client is None
        else client
    )
    resp: httpx.Response | None = None
    last_exc: Exception | None = None
    try:
        for attempt in range(max_retries + 1):
            try:
                resp = active.post(url, json=payload, headers=headers)
                if resp.status_code in {429, 503} and attempt < max_retries:
                    if backoff_seconds > 0:
                        time.sleep(backoff_seconds)
                    continue
                return resp
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt < max_retries and backoff_seconds > 0:
                    time.sleep(backoff_seconds)
        raise ProviderUnavailableError(
            f"{label} request failed: {type(last_exc).__name__}"
        ) from last_exc
    finally:
        if owns_client:
            active.close()


class OllamaProvider:
    """Local-only loopback Ollama structured JSON provider."""

    provider_kind: LLMProviderKind = "ollama"

    def __init__(
        self,
        settings: AppSettings,
        *,
        model: str = DEFAULT_OLLAMA_MODEL,
        client: httpx.Client | None = None,
        max_retries: int = 1,
        retry_backoff_seconds: float = 0.25,
    ) -> None:
        self.settings = settings
        self.model = model
        self._client = client
        self._max_retries = max(0, max_retries)
        self._retry_backoff = max(0.0, retry_backoff_seconds)
        self._quota = ProviderQuotaTracker(settings)

    def generate_json(self, request: LLMRequest) -> LLMResponse:
        """Send a bounded local-only chat request to loopback Ollama."""
        enforce_llm_privacy_policy(request, "ollama", self.settings)
        chosen_model = request.model or self.model
        endpoint = f"{self.settings.ollama_base_url}/api/chat"
        payload = {
            "model": chosen_model,
            "stream": False,
            "think": False,
            "format": "json",
            "options": {"num_predict": request.max_tokens, "temperature": 0.1},
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
        }

        resp = _post_with_retry(
            client=self._client,
            url=endpoint,
            payload=payload,
            headers=None,
            timeout_seconds=request.timeout_seconds,
            max_retries=self._max_retries,
            backoff_seconds=self._retry_backoff,
            label=f"Local Ollama ({self.settings.ollama_base_url})",
        )

        if resp.status_code != 200:
            raise ProviderUnavailableError(f"Local Ollama returned HTTP {resp.status_code}.")

        try:
            body: dict[str, Any] = resp.json()
            content = str(body["message"]["content"])
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderUnavailableError(
                "Local Ollama returned unexpected response format."
            ) from exc

        prompt_tok = body.get("prompt_eval_count")
        comp_tok = body.get("eval_count")
        self._quota.record_call("ollama", prompt_tokens=prompt_tok, completion_tokens=comp_tok)
        return LLMResponse(
            provider="ollama",
            model=chosen_model,
            raw_text=content,
            prompt_tokens=prompt_tok,
            completion_tokens=comp_tok,
        )


class _OpenAICompatibleCloudProvider:
    """Shared client for opt-in Groq and OpenRouter public/sanitized endpoints."""

    provider_kind: LLMProviderKind
    endpoint_url: str
    default_model: str
    keyring_service: str
    env_var: str

    def __init__(
        self,
        settings: AppSettings,
        *,
        model: str | None = None,
        api_key: str | None = None,
        client: httpx.Client | None = None,
        max_retries: int = 1,
        retry_backoff_seconds: float = 0.25,
    ) -> None:
        self.settings = settings
        self.model = model or self.default_model
        self._explicit_api_key = api_key
        self._client = client
        self._max_retries = max(0, max_retries)
        self._retry_backoff = max(0.0, retry_backoff_seconds)
        self._quota = ProviderQuotaTracker(settings)

    def generate_json(self, request: LLMRequest) -> LLMResponse:
        """Send a quota-checked, bounded-retry PUBLIC/SANITIZED request to cloud endpoint."""
        enforce_llm_privacy_policy(request, self.provider_kind, self.settings)
        chosen_model = request.model or self.model
        self._quota.assert_can_call(self.provider_kind, chosen_model)

        token = self._explicit_api_key or load_runtime_secret(self.keyring_service, self.env_var)
        if not token:
            raise ProviderUnavailableError(
                f"Missing API key for {self.provider_kind}. "
                f"Set '{self.keyring_service}' in Windows Credential Manager or {self.env_var}."
            )

        payload = {
            "model": chosen_model,
            "temperature": 0.1,
            "max_tokens": request.max_tokens,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
        }
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

        resp = _post_with_retry(
            client=self._client,
            url=self.endpoint_url,
            payload=payload,
            headers=headers,
            timeout_seconds=request.timeout_seconds,
            max_retries=self._max_retries,
            backoff_seconds=self._retry_backoff,
            label=f"Cloud provider '{self.provider_kind}'",
        )

        if resp.status_code == 429:
            raise ProviderUnavailableError(
                f"Cloud provider '{self.provider_kind}' rate limited (429)."
            )
        if resp.status_code in {401, 403}:
            raise ProviderUnavailableError(
                f"Cloud provider '{self.provider_kind}' rejected credentials ({resp.status_code})."
            )
        if resp.status_code != 200:
            raise ProviderUnavailableError(
                f"Cloud provider '{self.provider_kind}' returned HTTP {resp.status_code}."
            )

        try:
            body: dict[str, Any] = resp.json()
            content = str(body["choices"][0]["message"]["content"])
            usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderUnavailableError(
                f"Cloud provider '{self.provider_kind}' returned malformed payload."
            ) from exc

        p_tok = usage.get("prompt_tokens")
        c_tok = usage.get("completion_tokens")
        self._quota.record_call(self.provider_kind, prompt_tokens=p_tok, completion_tokens=c_tok)
        return LLMResponse(
            provider=self.provider_kind,
            model=chosen_model,
            raw_text=content,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
        )


class GroqProvider(_OpenAICompatibleCloudProvider):
    """Opt-in Groq free-tier cloud provider for PUBLIC or approved SANITIZED tasks."""

    provider_kind: LLMProviderKind = "groq"
    endpoint_url = "https://api.groq.com/openai/v1/chat/completions"
    default_model = DEFAULT_GROQ_MODEL
    keyring_service = "groq_api_key"
    env_var = "GROQ_API_KEY"


class OpenRouterProvider(_OpenAICompatibleCloudProvider):
    """Opt-in OpenRouter free-tier cloud provider for PUBLIC or approved SANITIZED tasks."""

    provider_kind: LLMProviderKind = "openrouter"
    endpoint_url = "https://openrouter.ai/api/v1/chat/completions"
    default_model = DEFAULT_OPENROUTER_MODEL
    keyring_service = "openrouter_api_key"
    env_var = "OPENROUTER_API_KEY"


class GeminiProvider:
    """Opt-in Google Gemini free-tier REST provider for PUBLIC/SANITIZED tasks."""

    provider_kind: LLMProviderKind = "gemini"
    default_model = DEFAULT_GEMINI_MODEL
    keyring_service = "gemini_api_key"
    env_var = "GEMINI_API_KEY"

    def __init__(
        self,
        settings: AppSettings,
        *,
        model: str | None = None,
        api_key: str | None = None,
        client: httpx.Client | None = None,
        max_retries: int = 1,
        retry_backoff_seconds: float = 0.25,
    ) -> None:
        self.settings = settings
        self.model = model or self.default_model
        self._explicit_api_key = api_key
        self._client = client
        self._max_retries = max(0, max_retries)
        self._retry_backoff = max(0.0, retry_backoff_seconds)
        self._quota = ProviderQuotaTracker(settings)

    def generate_json(self, request: LLMRequest) -> LLMResponse:
        """Send a quota-checked, bounded-retry PUBLIC/SANITIZED request to Gemini REST API."""
        enforce_llm_privacy_policy(request, "gemini", self.settings)
        chosen_model = request.model or self.model
        self._quota.assert_can_call("gemini", chosen_model)

        token = self._explicit_api_key or load_runtime_secret(self.keyring_service, self.env_var)
        if not token:
            raise ProviderUnavailableError(
                "Missing API key for gemini. "
                "Set 'gemini_api_key' in Windows Credential Manager or GEMINI_API_KEY."
            )

        endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{chosen_model}:generateContent"
        )
        payload = {
            "systemInstruction": {"parts": [{"text": request.system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": request.user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "maxOutputTokens": request.max_tokens,
                "responseMimeType": "application/json",
            },
        }
        headers = {
            "x-goog-api-key": token,
            "Content-Type": "application/json",
        }

        resp = _post_with_retry(
            client=self._client,
            url=endpoint,
            payload=payload,
            headers=headers,
            timeout_seconds=request.timeout_seconds,
            max_retries=self._max_retries,
            backoff_seconds=self._retry_backoff,
            label="Cloud provider 'gemini'",
        )

        if resp.status_code == 429:
            raise ProviderUnavailableError("Cloud provider 'gemini' rate limited (429).")
        if resp.status_code in {401, 403}:
            raise ProviderUnavailableError(
                f"Cloud provider 'gemini' rejected credentials ({resp.status_code})."
            )
        if resp.status_code != 200:
            raise ProviderUnavailableError(
                f"Cloud provider 'gemini' returned HTTP {resp.status_code}."
            )

        try:
            body: dict[str, Any] = resp.json()
            parts = body["candidates"][0]["content"]["parts"]
            content = "".join(str(part.get("text", "")) for part in parts if isinstance(part, dict))
            if not content:
                raise ValueError("Empty Gemini response parts")
            usage = body.get("usageMetadata") if isinstance(body.get("usageMetadata"), dict) else {}
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderUnavailableError(
                "Cloud provider 'gemini' returned malformed payload."
            ) from exc

        p_tok = usage.get("promptTokenCount")
        c_tok = usage.get("candidatesTokenCount")
        self._quota.record_call("gemini", prompt_tokens=p_tok, completion_tokens=c_tok)
        return LLMResponse(
            provider="gemini",
            model=chosen_model,
            raw_text=content,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
        )


def _cloud_provider_for_name(
    name: str,
    settings: AppSettings,
    client: httpx.Client | None,
) -> GroqProvider | OpenRouterProvider | GeminiProvider | None:
    if name == "groq":
        return GroqProvider(settings, client=client)
    if name == "openrouter":
        return OpenRouterProvider(settings, client=client)
    if name == "gemini":
        return GeminiProvider(settings, client=client)
    return None


def build_llm_provider(
    settings: AppSettings,
    *,
    classification: DataClassification | None = None,
    prefer_local: bool = True,
    client: httpx.Client | None = None,
) -> OllamaProvider | GroqProvider | OpenRouterProvider | GeminiProvider:
    """Select an enabled runtime provider enforcing PRIVATE local-only and 4-tier routing."""
    if classification == "PRIVATE":
        if settings.enable_local_llm:
            return OllamaProvider(settings, client=client)
        raise ProviderUnavailableError(
            "PRIVATE inference requires local Ollama (JOB_ENGINE_ENABLE_LOCAL_LLM=true)."
        )

    if classification == "PUBLIC" and settings.enable_public_llm:
        bulk = _cloud_provider_for_name(settings.bulk_public_llm_provider, settings, client)
        if bulk is not None:
            return bulk
        primary = _cloud_provider_for_name(settings.public_llm_provider, settings, client)
        if primary is not None:
            return primary

    if classification == "SANITIZED" and settings.enable_public_llm:
        if settings.enable_sanitized_cloud_planning or not settings.enable_local_llm:
            primary = _cloud_provider_for_name(settings.public_llm_provider, settings, client)
            if primary is not None:
                return primary

    if prefer_local and settings.enable_local_llm:
        return OllamaProvider(settings, client=client)
    if settings.enable_public_llm:
        primary = _cloud_provider_for_name(settings.public_llm_provider, settings, client)
        if primary is not None:
            return primary
    if settings.enable_local_llm:
        return OllamaProvider(settings, client=client)
    raise ProviderUnavailableError(
        "No LLM provider is enabled. Enable local Ollama or opt-in public LLM in settings."
    )
