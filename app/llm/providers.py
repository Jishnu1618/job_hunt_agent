"""Concrete fake, local Ollama, and opt-in Groq/OpenRouter LLM provider implementations."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

import httpx

from app.llm.contracts import (
    LLMProviderKind,
    LLMRequest,
    LLMResponse,
    ProviderUnavailableError,
    enforce_llm_privacy_policy,
)
from app.settings import AppSettings

DEFAULT_OLLAMA_MODEL = "qwen2.5:3b"
DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"
DEFAULT_OPENROUTER_MODEL = "meta-llama/llama-3.3-70b-instruct:free"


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


class OllamaProvider:
    """Local-only loopback Ollama structured JSON provider."""

    provider_kind: LLMProviderKind = "ollama"

    def __init__(
        self,
        settings: AppSettings,
        *,
        model: str = DEFAULT_OLLAMA_MODEL,
        client: httpx.Client | None = None,
    ) -> None:
        self.settings = settings
        self.model = model
        self._client = client

    def generate_json(self, request: LLMRequest) -> LLMResponse:
        """Send a bounded local-only chat request to loopback Ollama."""
        enforce_llm_privacy_policy(request, "ollama", self.settings)
        chosen_model = request.model or self.model
        endpoint = f"{self.settings.ollama_base_url}/api/chat"
        payload = {
            "model": chosen_model,
            "stream": False,
            "format": "json",
            "options": {"num_predict": request.max_tokens},
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_prompt},
            ],
        }

        owns_client = self._client is None
        active = (
            httpx.Client(timeout=request.timeout_seconds, follow_redirects=False)
            if self._client is None
            else self._client
        )
        try:
            resp = active.post(endpoint, json=payload)
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(
                f"Local Ollama unavailable at {self.settings.ollama_base_url}: {type(exc).__name__}"
            ) from exc
        finally:
            if owns_client:
                active.close()

        if resp.status_code != 200:
            raise ProviderUnavailableError(f"Local Ollama returned HTTP {resp.status_code}.")

        try:
            body: dict[str, Any] = resp.json()
            content = str(body["message"]["content"])
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderUnavailableError(
                "Local Ollama returned unexpected response format."
            ) from exc

        return LLMResponse(
            provider="ollama",
            model=chosen_model,
            raw_text=content,
            prompt_tokens=body.get("prompt_eval_count"),
            completion_tokens=body.get("eval_count"),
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
    ) -> None:
        self.settings = settings
        self.model = model or self.default_model
        self._explicit_api_key = api_key
        self._client = client

    def generate_json(self, request: LLMRequest) -> LLMResponse:
        """Send a strictly policy-checked PUBLIC/SANITIZED request to cloud endpoint."""
        enforce_llm_privacy_policy(request, self.provider_kind, self.settings)
        token = self._explicit_api_key or load_runtime_secret(self.keyring_service, self.env_var)
        if not token:
            raise ProviderUnavailableError(
                f"Missing API key for {self.provider_kind}. "
                f"Set '{self.keyring_service}' in Windows Credential Manager or {self.env_var}."
            )

        chosen_model = request.model or self.model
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

        owns_client = self._client is None
        active = (
            httpx.Client(timeout=request.timeout_seconds, follow_redirects=False)
            if self._client is None
            else self._client
        )
        try:
            resp = active.post(self.endpoint_url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(
                f"Cloud provider '{self.provider_kind}' request failed: {type(exc).__name__}"
            ) from exc
        finally:
            if owns_client:
                active.close()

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

        return LLMResponse(
            provider=self.provider_kind,
            model=chosen_model,
            raw_text=content,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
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


def build_llm_provider(
    settings: AppSettings,
    *,
    prefer_local: bool = True,
    client: httpx.Client | None = None,
) -> OllamaProvider | GroqProvider | OpenRouterProvider:
    """Select an enabled runtime provider according to local-first policy."""
    if prefer_local and settings.enable_local_llm:
        return OllamaProvider(settings, client=client)
    if settings.enable_public_llm:
        if settings.public_llm_provider == "groq":
            return GroqProvider(settings, client=client)
        if settings.public_llm_provider == "openrouter":
            return OpenRouterProvider(settings, client=client)
    if settings.enable_local_llm:
        return OllamaProvider(settings, client=client)
    raise ProviderUnavailableError(
        "No LLM provider is enabled. Enable local Ollama or opt-in public LLM in settings."
    )
