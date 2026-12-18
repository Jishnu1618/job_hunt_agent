"""Safety contracts, strict PRIVATE privacy policy, and multi-signal anti-submit guards (A1)."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Literal
from urllib.parse import urljoin

from pydantic import BaseModel, ConfigDict, Field

from app.discovery.policy import PolicyViolationError, validate_browser_url
from app.llm.contracts import (
    LLMProviderKind,
    LLMRequest,
    enforce_llm_privacy_policy,
)
from app.profile.validator import compute_file_sha256
from app.settings import AppSettings

ApplicationActionKind = Literal[
    "observe_form",
    "fill_batch",
    "upload_resume",
    "scroll",
    "click_next_or_continue",
    "pause_for_human",
    "ready_for_final_review",
    "abort",
]

FormFieldKind = Literal[
    "text",
    "email",
    "tel",
    "url",
    "number",
    "textarea",
    "select",
    "radio",
    "checkbox",
    "file",
    "other",
]

_ALLOWED_RESUME_UPLOAD_EXTS = frozenset({".pdf", ".docx", ".txt"})

# Multi-signal submission/consent intent detection beyond plain visible label matching.
_SUBMIT_INTENT_RE = re.compile(
    r"\b(?:"
    r"submit(?:\s+application)?|apply\s+now|send\s+application|complete\s+application|"
    r"confirm\s*(?:&|and)?\s*apply|confirm\s*(?:&|and)?\s*submit|finalize(?:\s+application)?|"
    r"finish\s+application|place\s+application|attest(?:\s+and\s+submit)?|"
    r"submit_application|submit_app|final_submit|submitApplication|btn_submit"
    r")\b",
    re.I,
)
_SUBMIT_SUBSTRING_TOKENS = (
    "submit_app",
    "submitapplication",
    "final_submit",
    "finalsubmit",
    "send_application",
    "complete_application",
    "apply_submit",
)
_SAFE_NEXT_STEP_RE = re.compile(
    r"\b(?:next|continue|save\s*(?:&|and)?\s*continue|save\s*(?:&|and)?\s*next|proceed\s+to\s+step)\b",
    re.I,
)
_CONSENT_LEGAL_RE = re.compile(
    r"\b(?:i\s+agree|i\s+certify|i\s+attest|terms\s+(?:and|&)\s+conditions|privacy\s+policy|"
    r"consent|declaration|veteran|disability|race|ethnicity|gender|eeo|equal\s+opportunity)\b",
    re.I,
)


class FormFieldDescriptor(BaseModel):
    """Sanitized descriptor for one visible form input/control bound to an ephemeral ID."""

    model_config = ConfigDict(extra="forbid")

    element_id: str = Field(min_length=1, max_length=64)
    kind: FormFieldKind
    label: str = Field(default="", max_length=300)
    name_attr: str = Field(default="", max_length=120)
    id_attr: str = Field(default="", max_length=120)
    placeholder: str = Field(default="", max_length=160)
    required: bool = False
    has_value: bool = False
    in_viewport: bool = True
    options: list[str] = Field(default_factory=list, max_length=60)
    accept_attr: str = Field(default="", max_length=120)
    is_consent_or_legal: bool = False


class FormButtonDescriptor(BaseModel):
    """Rich multi-attribute descriptor for form buttons to block hidden submit controls."""

    model_config = ConfigDict(extra="forbid")

    element_id: str = Field(min_length=1, max_length=64)
    text: str = Field(default="", max_length=160)
    aria_label: str = Field(default="", max_length=160)
    button_type: Literal["button", "submit", "reset", "link"] = "button"
    name_attr: str = Field(default="", max_length=120)
    id_attr: str = Field(default="", max_length=120)
    data_testid: str = Field(default="", max_length=120)
    form_action: str | None = Field(default=None, max_length=500)
    in_viewport: bool = True
    disabled: bool = False
    has_submit_signal: bool = False
    has_next_signal: bool = False


class FormObservation(BaseModel):
    """Compact viewport-aware form snapshot passed strictly to local PRIVATE models."""

    model_config = ConfigDict(extra="forbid")

    observation_id: str = Field(min_length=1, max_length=64)
    safe_url: str
    title: str = ""
    headings: list[str] = Field(default_factory=list)
    visible_text: str = ""
    step_indicator: str = ""
    wizard_is_final_step: bool = False
    page_has_review_heading: bool = False
    has_explicit_next_step: bool = False
    captcha_detected: bool = False
    login_required: bool = False
    validation_errors: list[str] = Field(default_factory=list)
    fields: list[FormFieldDescriptor] = Field(default_factory=list)
    buttons: list[FormButtonDescriptor] = Field(default_factory=list)
    scroll_y: int = 0
    scroll_max: int = 0
    viewport_height: int = 720


class FieldFillDirective(BaseModel):
    """One verified mapping between a DOM field ID and a canonical key or approved fill row."""

    model_config = ConfigDict(extra="forbid")

    element_id: str = Field(min_length=1, max_length=64)
    canonical_key: str = Field(min_length=1, max_length=120)
    approved_fill_id: int | None = None
    allow_consent_override: bool = False


class ApplicationActionProposal(BaseModel):
    """Strict LLM action schema — notice click_submit intentionally does not exist."""

    model_config = ConfigDict(extra="forbid")

    kind: ApplicationActionKind
    observation_id: str = Field(min_length=1, max_length=64)
    element_id: str | None = Field(default=None, max_length=64)
    fills: list[FieldFillDirective] = Field(default_factory=list, max_length=40)
    direction: Literal["down", "up"] = "down"
    reason: str = Field(min_length=1, max_length=300)


class ApplicationBudgetTracker(BaseModel):
    """Execution bounds for one HITL application preparation session."""

    model_config = ConfigDict(extra="forbid")

    max_actions: int = Field(default=25, ge=1, le=200)
    max_pages: int = Field(default=8, ge=1, le=30)
    max_llm_calls: int = Field(default=15, ge=0, le=100)
    actions_used: int = 0
    pages_visited: int = 0
    llm_calls_used: int = 0


def assert_private_application_provider(
    provider_kind: LLMProviderKind,
    settings: AppSettings,
) -> None:
    """Enforce that application form/screening inference runs ONLY on local PRIVATE providers."""
    probe = LLMRequest(
        task_name="application_form_agent",
        classification="PRIVATE",
        system_prompt="Local application assistant privacy gate.",
        user_prompt="privacy check",
        sanitized_approved=False,
    )
    enforce_llm_privacy_policy(probe, provider_kind, settings)


def is_consent_or_legal_field(field: FormFieldDescriptor) -> bool:
    """Return True if a checkbox/control appears to be consent, declaration, or EEO."""
    if field.is_consent_or_legal:
        return True
    combined = " ".join([field.label, field.name_attr, field.id_attr, field.placeholder])
    return bool(_CONSENT_LEGAL_RE.search(combined))


def is_final_submission_button(
    button: FormButtonDescriptor,
    observation: FormObservation,
) -> tuple[bool, str | None]:
    """Multi-signal check beyond text label matching to block any final submission click."""
    if button.has_submit_signal:
        return True, "DOM detector flagged final submit signal on control."

    if observation.wizard_is_final_step:
        return True, "Wizard step indicator signals final step; handed over for human review."

    if observation.page_has_review_heading:
        return True, "Page heading indicates final review/summary; handed over for human submit."

    attrs_text = " ".join(
        [
            button.text,
            button.aria_label,
            button.name_attr,
            button.id_attr,
            button.data_testid,
            button.form_action or "",
        ]
    )
    if _SUBMIT_INTENT_RE.search(attrs_text):
        return True, "Button text or DOM attributes match final submission pattern."

    low_compact = re.sub(r"[^a-z0-9_]+", "", attrs_text.lower())
    if any(tok in low_compact for tok in _SUBMIT_SUBSTRING_TOKENS):
        return True, "Button DOM identifiers match hidden submit signature."

    next_text = f"{button.text} {button.aria_label}".strip()
    has_next_signal = button.has_next_signal or bool(_SAFE_NEXT_STEP_RE.search(next_text))
    if button.button_type == "submit" and not (
        has_next_signal and observation.has_explicit_next_step
    ):
        return (
            True,
            "HTML submit button lacks verified multi-step Next/Continue confirmation.",
        )

    if not has_next_signal:
        return (
            True,
            "Button lacks explicit non-terminal Next/Continue step navigation signal.",
        )

    return False, None


def validate_verified_resume_path(
    raw_path: str,
    settings: AppSettings,
    *,
    expected_sha256: str | None = None,
) -> Path:
    """Resolve and verify an approved resume artifact before Playwright file upload."""
    candidate_raw = Path(raw_path)
    if ".." in candidate_raw.parts:
        raise PolicyViolationError(f"Resume path must not contain '..': {raw_path}")

    resolved = (
        candidate_raw.resolve()
        if candidate_raw.is_absolute()
        else (settings.resumes_dir / candidate_raw).resolve()
    )

    allowed_roots = [settings.resumes_dir.resolve()]
    uploads_dir = (settings.data_dir / "profile_uploads").resolve()
    allowed_roots.append(uploads_dir)

    if not any(resolved != root and resolved.is_relative_to(root) for root in allowed_roots):
        raise PolicyViolationError(
            f"Resume upload path {resolved} escapes approved resumes/uploads directories."
        )

    if resolved.suffix.lower() not in _ALLOWED_RESUME_UPLOAD_EXTS:
        raise PolicyViolationError(
            f"Unsupported resume file extension '{resolved.suffix}' for upload."
        )

    if not resolved.is_file():
        raise PolicyViolationError(f"Resume file does not exist on disk: {resolved.name}")

    if expected_sha256 is not None:
        actual_sha = compute_file_sha256(resolved)
        if actual_sha.lower() != expected_sha256.strip().lower():
            raise PolicyViolationError(
                f"Resume SHA-256 mismatch for {resolved.name}; re-verify resume before uploading."
            )

    return resolved


def validate_application_action(
    proposal: ApplicationActionProposal,
    *,
    observation: FormObservation,
    allowed_hosts: list[str],
    budget: ApplicationBudgetTracker,
    allow_loopback_for_tests: bool = False,
    resolver: Callable[[str], list[str]] | None = None,
) -> ApplicationActionProposal:
    """Enforce ephemeral ID binding, budgets, host safety, consent lock, and anti-submit rules."""
    if proposal.observation_id != observation.observation_id:
        raise PolicyViolationError(
            f"Stale or mismatched observation_id {proposal.observation_id!r} "
            f"(expected {observation.observation_id!r})"
        )

    if proposal.kind in {"observe_form", "pause_for_human", "ready_for_final_review", "abort"}:
        return proposal

    if budget.actions_used >= budget.max_actions:
        raise PolicyViolationError("Application session action budget exhausted")

    if observation.captcha_detected or observation.login_required:
        raise PolicyViolationError(
            "Page requires login or CAPTCHA verification; must pause_for_human."
        )

    if proposal.kind == "scroll":
        return proposal

    fields_by_id = {f.element_id: f for f in observation.fields}
    buttons_by_id = {b.element_id: b for b in observation.buttons}

    if proposal.kind == "fill_batch":
        if not proposal.fills:
            raise PolicyViolationError("fill_batch requires at least one FieldFillDirective")
        for item in proposal.fills:
            field = fields_by_id.get(item.element_id)
            if field is None:
                raise PolicyViolationError(
                    f"fill_batch element_id {item.element_id!r} not in current snapshot"
                )
            if field.kind == "file":
                raise PolicyViolationError(
                    f"File input {item.element_id!r} must use upload_resume, not fill_batch"
                )
            if is_consent_or_legal_field(field) and not item.allow_consent_override:
                raise PolicyViolationError(
                    f"Legal/consent/EEO control {item.element_id!r} requires explicit human consent"
                )
        return proposal

    if proposal.kind == "upload_resume":
        if not proposal.element_id or proposal.element_id not in fields_by_id:
            raise PolicyViolationError("upload_resume requires a valid file input element_id")
        field = fields_by_id[proposal.element_id]
        if field.kind != "file":
            raise PolicyViolationError(f"Element {field.element_id!r} is not a file upload field")
        return proposal

    if proposal.kind == "click_next_or_continue":
        if budget.pages_visited >= budget.max_pages:
            raise PolicyViolationError("Application wizard page budget exhausted")
        if not proposal.element_id or proposal.element_id not in buttons_by_id:
            raise PolicyViolationError("click_next_or_continue requires a valid button element_id")
        btn = buttons_by_id[proposal.element_id]
        if btn.disabled:
            raise PolicyViolationError(f"Button {btn.element_id!r} is disabled")
        if btn.form_action:
            resolved_action = urljoin(observation.safe_url, btn.form_action)
            url_kwargs: dict[str, object] = {
                "allowed_hosts": allowed_hosts,
                "allow_loopback_for_tests": allow_loopback_for_tests,
            }
            if resolver is not None:
                url_kwargs["resolver"] = resolver
            validate_browser_url(resolved_action, **url_kwargs)  # type: ignore[arg-type]
        blocked, reason = is_final_submission_button(btn, observation)
        if blocked:
            raise PolicyViolationError(f"Blocked navigation button {btn.element_id!r}: {reason}")
        return proposal

    raise PolicyViolationError(f"Unsupported application action: {proposal.kind}")
