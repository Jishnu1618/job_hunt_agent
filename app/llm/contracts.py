"""Typed LLM contracts, privacy classification rules, and strict JSON parsing."""

from __future__ import annotations

import re
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from app.settings import AppSettings

DataClassification = Literal["PUBLIC", "SANITIZED", "PRIVATE"]
LLMProviderKind = Literal["fake", "ollama", "groq", "openrouter", "gemini"]

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I)


class PrivacyPolicyError(ValueError):
    """Raised when a request violates local-only or sanitized-opt-in privacy rules."""


class ProviderUnavailableError(RuntimeError):
    """Raised clearly when a configured provider is disabled, missing auth, or unreachable."""


class LLMMessage(BaseModel):
    """Role/content pair passed to a provider."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user"]
    content: str = Field(min_length=1)


class LLMRequest(BaseModel):
    """Bounded, privacy-classified structured inference request."""

    model_config = ConfigDict(extra="forbid")

    task_name: str = Field(min_length=1, max_length=100)
    classification: DataClassification = "PRIVATE"
    system_prompt: str = Field(min_length=1, max_length=8000)
    user_prompt: str = Field(min_length=1, max_length=24000)
    sanitized_approved: bool = False
    max_tokens: int = Field(default=1024, ge=32, le=8192)
    timeout_seconds: float = Field(default=30.0, gt=0.5, le=180.0)
    model: str | None = None


class LLMResponse(BaseModel):
    """Provider response metadata and raw structured text output."""

    model_config = ConfigDict(extra="forbid")

    provider: LLMProviderKind
    model: str
    raw_text: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class LLMProvider(Protocol):
    """Common structured JSON provider contract used across discovery, extraction, and review."""

    provider_kind: LLMProviderKind

    def generate_json(self, request: LLMRequest) -> LLMResponse:
        """Execute a bounded stateless structured generation request."""
        ...


def enforce_llm_privacy_policy(
    request: LLMRequest,
    provider_kind: LLMProviderKind,
    settings: AppSettings,
) -> None:
    """Enforce PUBLIC / SANITIZED / PRIVATE routing before any external provider call."""
    if provider_kind == "fake":
        return

    if provider_kind == "ollama":
        if not settings.enable_local_llm:
            raise ProviderUnavailableError(
                "Local Ollama provider is disabled in settings (enable_local_llm=false)."
            )
        return

    # Remote cloud providers (groq / openrouter / gemini):
    if request.classification == "PRIVATE":
        raise PrivacyPolicyError(
            f"PRIVATE task '{request.task_name}' cannot use cloud provider '{provider_kind}'."
        )

    allowed_cloud = {settings.public_llm_provider, settings.bulk_public_llm_provider} - {"none"}
    if not settings.enable_public_llm or provider_kind not in allowed_cloud:
        raise ProviderUnavailableError(
            f"Cloud provider '{provider_kind}' is not enabled in settings."
        )

    if request.classification == "SANITIZED" and not (
        request.sanitized_approved or settings.enable_sanitized_cloud_planning
    ):
        raise PrivacyPolicyError(
            f"SANITIZED task '{request.task_name}' requires explicit owner opt-in before cloud use."
        )


def parse_structured_json[TModel: BaseModel](raw_text: str, model_cls: type[TModel]) -> TModel:
    """Strip optional markdown JSON fences and validate against a strict Pydantic model."""
    cleaned = _CODE_FENCE_RE.sub("", raw_text.strip()).strip()
    return model_cls.model_validate_json(cleaned)
