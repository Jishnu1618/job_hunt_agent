"""Unit tests for optional public-only JD extraction and privacy routing."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select

from app.db import create_session_factory, create_sqlite_engine, sqlite_url_for_path
from app.intelligence import (
    MAX_PUBLIC_JD_CHARS,
    PrivacyBoundaryError,
    PublicJobPayload,
    build_bounded_public_prompt,
    extract_public_jd_facts,
)
from app.models import JdExtraction
from app.settings import AppSettings

REPO_ROOT = Path(__file__).resolve().parents[2]


class _FakeProvider:
    def __init__(self, response_text: str) -> None:
        self.response_text = response_text
        self.prompts_seen: list[str] = []

    def extract_json(self, *, bounded_prompt_text: str) -> str:
        self.prompts_seen.append(bounded_prompt_text)
        return self.response_text


def _init_db(tmp_path: Path):
    settings = AppSettings(
        base_dir=tmp_path,
        enable_public_llm=True,
        public_llm_provider="groq",
    )
    settings.ensure_runtime_directories()
    assert settings.db_path is not None
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url_for_path(settings.db_path))
    command.upgrade(cfg, "head")
    engine = create_sqlite_engine(settings.db_path)
    return settings, engine, create_session_factory(engine)


def test_privacy_boundary_blocks_private_or_unclassified_inputs(tmp_path: Path) -> None:
    """Verify private tasks and unclassified JDs cannot reach public cloud extraction."""
    settings = AppSettings(
        base_dir=tmp_path,
        enable_public_llm=True,
        public_llm_provider="groq",
    )
    fake = _FakeProvider("{}")

    unclassified = PublicJobPayload(
        title="Backend Intern",
        company="Example Co",
        jd_text="Private pasted JD",
        is_explicitly_public=False,
        task_kind="public_jd",
    )
    with pytest.raises(PrivacyBoundaryError):
        extract_public_jd_facts(settings=settings, payload=unclassified, provider=fake)

    private_task = PublicJobPayload(
        title="Backend Intern",
        company="Example Co",
        jd_text="Candidate email candidate@example.invalid",
        is_explicitly_public=True,
        task_kind="private",
    )
    with pytest.raises(PrivacyBoundaryError):
        extract_public_jd_facts(settings=settings, payload=private_task, provider=fake)

    assert fake.prompts_seen == []


def test_bounded_prompt_never_includes_candidate_data_and_truncates_long_jd() -> None:
    """Verify prompt length is bounded and contains only title, company, and JD text."""
    long_jd = "Python " * 3000
    payload = PublicJobPayload(
        title="Backend Engineer",
        company="Example Co",
        jd_text=long_jd,
        is_explicitly_public=True,
        task_kind="public_jd",
    )
    prompt = build_bounded_public_prompt(payload)
    decoded = json.loads(prompt)
    assert len(decoded["jd_text"]) <= MAX_PUBLIC_JD_CHARS
    assert set(decoded.keys()) == {"instruction", "title", "company", "jd_text"}


def test_disabled_by_default_and_budget_exhaustion_fall_back_to_rules(tmp_path: Path) -> None:
    """Verify disabled config and exhausted budget fall back safely without calling provider."""
    disabled_settings = AppSettings(base_dir=tmp_path)
    fake = _FakeProvider("{}")
    payload = PublicJobPayload(
        title="Backend Intern",
        company="Example Co",
        jd_text="Requires Python and SQL.",
        is_explicitly_public=True,
        task_kind="public_jd",
    )

    res_disabled = extract_public_jd_facts(
        settings=disabled_settings, payload=payload, provider=fake
    )
    assert res_disabled.success is False
    assert res_disabled.fallback_to_rules is True
    assert fake.prompts_seen == []

    enabled_settings = AppSettings(
        base_dir=tmp_path, enable_public_llm=True, public_llm_provider="groq"
    )
    res_budget = extract_public_jd_facts(
        settings=enabled_settings, payload=payload, provider=fake, remaining_budget=0
    )
    assert res_budget.success is False
    assert res_budget.fallback_to_rules is True
    assert fake.prompts_seen == []


def test_failed_or_ungrounded_extraction_is_never_cached_and_valid_is_cached(
    tmp_path: Path,
) -> None:
    """Verify bad JSON / ungrounded evidence is not cached while valid output caches cleanly."""
    settings, engine, factory = _init_db(tmp_path)
    try:
        payload = PublicJobPayload(
            title="Backend Intern",
            company="Example Co",
            jd_text="Required: Python and PostgreSQL. 0-1 years.",
            is_explicitly_public=True,
            task_kind="public_jd",
        )

        bad_provider = _FakeProvider("not json at all")
        res_bad = extract_public_jd_facts(
            settings=settings,
            payload=payload,
            provider=bad_provider,
            session_factory=factory,
        )
        assert res_bad.success is False
        assert res_bad.fallback_to_rules is True

        ungrounded_provider = _FakeProvider(
            json.dumps(
                {
                    "required_skills": ["Rust"],
                    "preferred_skills": [],
                    "min_experience_years": 0,
                    "remote_type": "unknown",
                    "evidence_snippets": ["Must know Rust"],
                }
            )
        )
        res_ungrounded = extract_public_jd_facts(
            settings=settings,
            payload=payload,
            provider=ungrounded_provider,
            session_factory=factory,
        )
        assert res_ungrounded.success is False

        with factory() as session:
            assert session.scalars(select(JdExtraction)).all() == []

        good_provider = _FakeProvider(
            json.dumps(
                {
                    "required_skills": ["Python", "PostgreSQL"],
                    "preferred_skills": [],
                    "min_experience_years": 0,
                    "remote_type": "unknown",
                    "evidence_snippets": ["Required: Python and PostgreSQL"],
                }
            )
        )
        first = extract_public_jd_facts(
            settings=settings,
            payload=payload,
            provider=good_provider,
            session_factory=factory,
        )
        assert first.success is True
        assert first.from_cache is False
        assert len(good_provider.prompts_seen) == 1

        second = extract_public_jd_facts(
            settings=settings,
            payload=payload,
            provider=good_provider,
            session_factory=factory,
        )
        assert second.success is True
        assert second.from_cache is True
        assert len(good_provider.prompts_seen) == 1
    finally:
        engine.dispose()
