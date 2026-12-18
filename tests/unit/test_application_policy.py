"""Milestone A1 tests: migration 0010, identity fields, PRIVATE policy, and submit guards."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from alembic import command
from pydantic import ValidationError
from sqlalchemy import inspect

from app.application.policy import (
    ApplicationActionProposal,
    ApplicationBudgetTracker,
    FieldFillDirective,
    FormButtonDescriptor,
    FormFieldDescriptor,
    FormObservation,
    assert_private_application_provider,
    validate_application_action,
    validate_verified_resume_path,
)
from app.db import create_sqlite_engine
from app.discovery.policy import PolicyViolationError
from app.llm.contracts import PrivacyPolicyError
from app.profile.validator import CandidateProfile
from app.settings import AppSettings
from tests.unit.test_db_and_migrations import _alembic_config_for


def _make_observation(**overrides: object) -> FormObservation:
    defaults: dict[str, object] = {
        "observation_id": "form_obs_1",
        "safe_url": "https://careers.example.org/apply/1",
        "title": "Apply - Backend Intern",
        "step_indicator": "Step 1 of 3",
        "has_explicit_next_step": True,
        "fields": [
            FormFieldDescriptor(
                element_id="f_email",
                kind="email",
                label="Email Address",
                name_attr="email",
                required=True,
            ),
            FormFieldDescriptor(
                element_id="f_resume",
                kind="file",
                label="Upload Resume",
                name_attr="resume",
                accept_attr=".pdf",
            ),
            FormFieldDescriptor(
                element_id="f_consent",
                kind="checkbox",
                label="I certify all information is accurate",
                name_attr="attestation",
            ),
        ],
        "buttons": [
            FormButtonDescriptor(
                element_id="btn_next",
                text="Continue",
                button_type="submit",
                has_next_signal=True,
            ),
            FormButtonDescriptor(
                element_id="btn_sneaky_submit",
                text="Continue",
                aria_label="Submit Application",
                id_attr="submit_application_btn",
                button_type="button",
                has_next_signal=True,
            ),
        ],
    }
    defaults.update(overrides)
    return FormObservation.model_validate(defaults)


def test_migration_0010_creates_and_downgrades_application_tables(tmp_path: Path) -> None:
    db_path = tmp_path / "app_agent.db"
    cfg = _alembic_config_for(db_path)
    command.upgrade(cfg, "head")

    engine = create_sqlite_engine(db_path)
    try:
        tables = set(inspect(engine).get_table_names())
        assert {
            "application_attempts",
            "application_field_fills",
            "qa_bank_entries",
        }.issubset(tables)
    finally:
        engine.dispose()

    command.downgrade(cfg, "0009_discovery_queues_and_intake")
    engine = create_sqlite_engine(db_path)
    try:
        tables_after = set(inspect(engine).get_table_names())
        assert "application_attempts" not in tables_after
        assert "application_field_fills" not in tables_after
        assert "qa_bank_entries" not in tables_after
        assert "jobs" in tables_after
    finally:
        engine.dispose()


def test_profile_identity_supports_extended_local_form_fields() -> None:
    profile = CandidateProfile.model_validate(
        {
            "schema_version": 1,
            "profile_version": 1,
            "identity": {
                "name": "Example Candidate",
                "email": "candidate@example.invalid",
                "phone": "+91-9000000000",
                "city": "Bengaluru",
                "country": "India",
                "linkedin_url": "https://linkedin.com/in/example",
                "github_url": "https://github.com/example",
                "highest_degree": "B.Tech Computer Science",
                "gpa_text": "8.7/10",
            },
            "education": {"degree": "B.Tech", "graduation_year": 2027},
            "preferences": {},
        }
    )
    assert profile.identity.city == "Bengaluru"
    assert profile.identity.github_url == "https://github.com/example"


def test_private_only_application_provider_blocks_cloud_inference(tmp_path: Path) -> None:
    settings = AppSettings(
        base_dir=tmp_path,
        enable_local_llm=True,
        enable_public_llm=True,
        public_llm_provider="groq",
        bulk_public_llm_provider="gemini",
        enable_sanitized_cloud_planning=True,
    )
    for cloud_kind in ("groq", "openrouter", "gemini"):
        with pytest.raises(PrivacyPolicyError):
            assert_private_application_provider(cloud_kind, settings)

    assert_private_application_provider("ollama", settings)
    assert_private_application_provider("fake", settings)


def test_click_submit_absent_and_multi_signal_submit_guards(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        ApplicationActionProposal.model_validate(
            {
                "kind": "click_submit",
                "observation_id": "form_obs_1",
                "element_id": "btn_next",
                "reason": "submit",
            }
        )

    obs = _make_observation()
    budget = ApplicationBudgetTracker()
    resolver = lambda _h: ["93.184.216.34"]  # noqa: E731

    # Genuine Next button on Step 1 of 3 with has_next_signal + has_explicit_next_step passes.
    valid_next = ApplicationActionProposal(
        kind="click_next_or_continue",
        observation_id="form_obs_1",
        element_id="btn_next",
        reason="Advance to step 2",
    )
    assert (
        validate_application_action(
            valid_next,
            observation=obs,
            allowed_hosts=["careers.example.org"],
            budget=budget,
            resolver=resolver,
        ).element_id
        == "btn_next"
    )

    # Button labeled "Continue" but hidden aria-label/id signals Submit MUST fail.
    sneaky = ApplicationActionProposal(
        kind="click_next_or_continue",
        observation_id="form_obs_1",
        element_id="btn_sneaky_submit",
        reason="Looks like continue",
    )
    with pytest.raises(PolicyViolationError, match="submit|DOM attributes|identifiers"):
        validate_application_action(
            sneaky,
            observation=obs,
            allowed_hosts=["careers.example.org"],
            budget=budget,
            resolver=resolver,
        )

    # Same Next button MUST fail if page_has_review_heading or wizard_is_final_step is True.
    review_obs = _make_observation(page_has_review_heading=True)
    with pytest.raises(PolicyViolationError, match="final review"):
        validate_application_action(
            valid_next,
            observation=review_obs,
            allowed_hosts=["careers.example.org"],
            budget=budget,
            resolver=resolver,
        )

    # Single-step unknown form (<button type="submit">Next</button> without next-step cue) blocks!
    single_step_obs = _make_observation(has_explicit_next_step=False, step_indicator="")
    with pytest.raises(PolicyViolationError, match="multi-step"):
        validate_application_action(
            valid_next,
            observation=single_step_obs,
            allowed_hosts=["careers.example.org"],
            budget=budget,
            resolver=resolver,
        )

    # External form_action host must fail closed.
    ext_obs = _make_observation(
        buttons=[
            FormButtonDescriptor(
                element_id="btn_ext",
                text="Continue",
                button_type="button",
                form_action="https://evil.example.net/steal",
                has_next_signal=True,
            )
        ]
    )
    with pytest.raises(PolicyViolationError, match="allowed_hosts|host"):
        validate_application_action(
            ApplicationActionProposal(
                kind="click_next_or_continue",
                observation_id="form_obs_1",
                element_id="btn_ext",
                reason="Advance",
            ),
            observation=ext_obs,
            allowed_hosts=["careers.example.org"],
            budget=budget,
            resolver=resolver,
        )

    # Consent checkbox without explicit override must fail.
    consent_fill = ApplicationActionProposal(
        kind="fill_batch",
        observation_id="form_obs_1",
        fills=[FieldFillDirective(element_id="f_consent", canonical_key="attestation")],
        reason="Try unapproved consent",
    )
    with pytest.raises(PolicyViolationError, match="consent"):
        validate_application_action(
            consent_fill,
            observation=obs,
            allowed_hosts=["careers.example.org"],
            budget=budget,
            resolver=resolver,
        )

    # CAPTCHA / login gate blocks filling until pause_for_human.
    captcha_obs = _make_observation(captcha_detected=True)
    with pytest.raises(PolicyViolationError, match="CAPTCHA"):
        validate_application_action(
            ApplicationActionProposal(
                kind="fill_batch",
                observation_id="form_obs_1",
                fills=[FieldFillDirective(element_id="f_email", canonical_key="email")],
                reason="Fill email",
            ),
            observation=captcha_obs,
            allowed_hosts=["careers.example.org"],
            budget=budget,
            resolver=resolver,
        )


def test_validate_verified_resume_path_blocks_traversal_and_hash_mismatch(tmp_path: Path) -> None:
    settings = AppSettings(base_dir=tmp_path)
    settings.ensure_runtime_directories()

    pdf = settings.resumes_dir / "backend_v1.pdf"
    pdf.write_bytes(b"%PDF-1.4\nhello")
    sha = hashlib.sha256(pdf.read_bytes()).hexdigest()

    assert (
        validate_verified_resume_path("backend_v1.pdf", settings, expected_sha256=sha)
        == pdf.resolve()
    )

    with pytest.raises(PolicyViolationError, match="sha256|SHA-256"):
        validate_verified_resume_path("backend_v1.pdf", settings, expected_sha256="f" * 64)

    outside = tmp_path / "secret.pdf"
    outside.write_bytes(b"%PDF-1.4\nsecret")
    with pytest.raises(PolicyViolationError, match="traversal|escapes"):
        validate_verified_resume_path(str(outside), settings)
