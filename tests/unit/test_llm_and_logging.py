"""Unit tests for unified LLM contracts, privacy policy, fake/mocked providers, and redaction."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel

from app.llm import (
    FakeLLMProvider,
    GeminiProvider,
    GroqProvider,
    LLMRequest,
    OllamaProvider,
    OpenRouterProvider,
    PrivacyPolicyError,
    ProviderUnavailableError,
    build_llm_provider,
    parse_structured_json,
)
from app.logging_utils import format_safe_event, redact_sensitive_text
from app.settings import AppSettings

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"


class _SampleOut(BaseModel):
    skills: list[str]


def test_logging_redacts_tokens_keys_query_secrets_and_emails() -> None:
    """Verify redactor scrubs Bearer tokens, provider keys, query secrets, and emails."""
    raw = (
        "Authorization: Bearer abcdef1234567890 "
        "key=gsk_supersecretkey12345 "
        "gemini=AQ.Abcdefghij1234567890 "
        "https://example.com/cb?token=xyz999&ok=1 "
        "contact=person@example.com"
    )
    scrubbed = redact_sensitive_text(raw)
    assert "abcdef1234567890" not in scrubbed
    assert "gsk_supersecretkey12345" not in scrubbed
    assert "AQ.Abcdefghij1234567890" not in scrubbed
    assert "xyz999" not in scrubbed
    assert "person@example.com" not in scrubbed
    assert "[REDACTED]" in scrubbed
    assert "[REDACTED_EMAIL]" in scrubbed

    evt = format_safe_event("run_error", detail="Bearer secret123", count=2)
    assert "secret123" not in evt
    assert '"count": 2' in evt


def test_privacy_policy_blocks_private_and_unapproved_sanitized_cloud_calls(
    tmp_path: Path,
) -> None:
    """Verify PRIVATE and unapproved SANITIZED payloads never route to Groq or OpenRouter."""
    settings = AppSettings(
        base_dir=tmp_path,
        enable_public_llm=True,
        public_llm_provider="groq",
        enable_sanitized_cloud_planning=False,
    )
    groq = GroqProvider(settings, api_key="test-key-not-used")  # noqa: S106

    with pytest.raises(PrivacyPolicyError):
        groq.generate_json(
            LLMRequest(
                task_name="resume_parse",
                classification="PRIVATE",
                system_prompt="Parse resume",
                user_prompt="My private resume",
            )
        )

    with pytest.raises(PrivacyPolicyError):
        groq.generate_json(
            LLMRequest(
                task_name="search_plan",
                classification="SANITIZED",
                system_prompt="Plan queries",
                user_prompt="backend python",
                sanitized_approved=False,
            )
        )


def test_disabled_or_missing_credentials_fail_clearly(tmp_path: Path) -> None:
    """Verify disabled or uncredentialed providers raise ProviderUnavailableError."""
    disabled = AppSettings(base_dir=tmp_path)
    with pytest.raises(ProviderUnavailableError, match="No LLM provider"):
        build_llm_provider(disabled)

    ollama = OllamaProvider(disabled)
    with pytest.raises(ProviderUnavailableError, match="disabled"):
        ollama.generate_json(
            LLMRequest(
                task_name="local_test",
                classification="PRIVATE",
                system_prompt="sys",
                user_prompt="usr",
            )
        )

    no_key_settings = AppSettings(
        base_dir=tmp_path,
        enable_public_llm=True,
        public_llm_provider="openrouter",
    )
    openrouter = OpenRouterProvider(no_key_settings)
    with pytest.raises(ProviderUnavailableError, match="Missing API key"):
        openrouter.generate_json(
            LLMRequest(
                task_name="jd_extract",
                classification="PUBLIC",
                system_prompt="sys",
                user_prompt="public jd",
            )
        )


def test_fake_ollama_and_cloud_providers_with_mock_transport(tmp_path: Path) -> None:
    """Verify FakeLLMProvider, OllamaProvider, and GroqProvider parse JSON cleanly."""
    fake = FakeLLMProvider(['```json\n{"skills": ["Python"]}\n```'])
    resp = fake.generate_json(
        LLMRequest(
            task_name="test",
            classification="PRIVATE",
            system_prompt="sys",
            user_prompt="usr",
        )
    )
    parsed = parse_structured_json(resp.raw_text, _SampleOut)
    assert parsed.skills == ["Python"]

    local_settings = AppSettings(base_dir=tmp_path, enable_local_llm=True)
    ollama_payloads: list[dict[str, object]] = []

    def _ollama_handler(request: httpx.Request) -> httpx.Response:
        ollama_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={"message": {"content": '{"skills": ["FastAPI"]}'}, "eval_count": 12},
        )

    ollama_client = httpx.Client(transport=httpx.MockTransport(_ollama_handler))
    try:
        ollama = OllamaProvider(local_settings, client=ollama_client)
        ol_resp = ollama.generate_json(
            LLMRequest(
                task_name="local_profile",
                classification="PRIVATE",
                system_prompt="sys",
                user_prompt="usr",
            )
        )
        assert ollama_payloads[0]["think"] is False
        assert parse_structured_json(ol_resp.raw_text, _SampleOut).skills == ["FastAPI"]
    finally:
        ollama_client.close()

    cloud_settings = AppSettings(
        base_dir=tmp_path,
        enable_public_llm=True,
        public_llm_provider="groq",
        enable_sanitized_cloud_planning=True,
    )
    groq_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": '{"skills": ["SQL"]}'}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )
        )
    )
    try:
        groq = GroqProvider(cloud_settings, api_key="test-key", client=groq_client)
        gr_resp = groq.generate_json(
            LLMRequest(
                task_name="search_plan",
                classification="SANITIZED",
                system_prompt="sys",
                user_prompt="backend",
            )
        )
        assert parse_structured_json(gr_resp.raw_text, _SampleOut).skills == ["SQL"]
    finally:
        groq_client.close()

    hybrid_settings = AppSettings(
        base_dir=tmp_path,
        enable_local_llm=True,
        enable_public_llm=True,
        public_llm_provider="groq",
        bulk_public_llm_provider="gemini",
        enable_sanitized_cloud_planning=True,
    )
    assert isinstance(build_llm_provider(hybrid_settings, classification="PRIVATE"), OllamaProvider)
    assert isinstance(build_llm_provider(hybrid_settings, classification="SANITIZED"), GroqProvider)
    assert isinstance(build_llm_provider(hybrid_settings, classification="PUBLIC"), GeminiProvider)

    captured_headers: dict[str, str] = {}

    def _gemini_handler(request: httpx.Request) -> httpx.Response:
        captured_headers.update(dict(request.headers))
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": '{"skills": ["Docker"]}'}]}}],
                "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 4},
            },
        )

    gemini_client = httpx.Client(transport=httpx.MockTransport(_gemini_handler))
    try:
        gemini = GeminiProvider(hybrid_settings, api_key="AQ.TestKey123456", client=gemini_client)  # noqa: S106
        with pytest.raises(PrivacyPolicyError):
            gemini.generate_json(
                LLMRequest(
                    task_name="resume_parse",
                    classification="PRIVATE",
                    system_prompt="sys",
                    user_prompt="private resume",
                )
            )
        gem_resp = gemini.generate_json(
            LLMRequest(
                task_name="jd_extract",
                classification="PUBLIC",
                system_prompt="sys",
                user_prompt="public jd",
            )
        )
        assert captured_headers.get("x-goog-api-key") == "AQ.TestKey123456"
        assert gem_resp.model == "gemini-3.5-flash-lite"
        assert parse_structured_json(gem_resp.raw_text, _SampleOut).skills == ["Docker"]
    finally:
        gemini_client.close()


def test_synthetic_m0_candidate_fixtures_load_cleanly() -> None:
    """Verify M0 synthetic candidate profile and sample material fixtures exist."""
    profile = json.loads(
        (FIXTURES_DIR / "candidate_profile_synthetic.json").read_text(encoding="utf-8")
    )
    assert profile["profile_version"] == "p1"
    assert profile["skills"]
    assert profile["coursework"]
    assert (FIXTURES_DIR / "sample_resume_backend.txt").is_file()
    assert (FIXTURES_DIR / "sample_transcript.txt").is_file()
    assert (FIXTURES_DIR / "sample_portfolio.md").is_file()
