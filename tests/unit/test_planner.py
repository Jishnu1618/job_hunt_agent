"""Unit tests for Phase 1B intelligent search planner, sanitization, and validation."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config

from app.db import create_session_factory, create_sqlite_engine, sqlite_url_for_path
from app.discovery.planner import (
    SanitizedSearchProfile,
    SearchPlanProposal,
    build_sanitized_search_profile,
    execute_search_plan,
    get_or_build_search_plan,
    preview_search_profile_payload,
    translate_queries_for_provider,
    validate_search_plan,
)
from app.profile import CandidateProfile
from app.schemas import TargetConfig
from app.settings import AppSettings

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"


class _FakePlannerProvider:
    def __init__(self, response_json: str) -> None:
        self.response_json = response_json
        self.calls = 0

    def propose_plan_json(
        self,
        *,
        sanitized_profile: SanitizedSearchProfile,
        approved_target_ids: list[str],
    ) -> str:
        _ = sanitized_profile, approved_target_ids
        self.calls += 1
        return self.response_json


def _sample_profile() -> CandidateProfile:
    return CandidateProfile.model_validate(
        {
            "schema_version": 1,
            "profile_version": 1,
            "identity": {
                "name": "Secret Candidate Name",
                "email": "private.person@example.invalid",
                "phone": "+91-9999999999",
            },
            "education": {"degree": "B.Tech", "graduation_year": 2027},
            "preferences": {
                "role_families": ["backend", "ai_data"],
                "locations": ["Bengaluru", "Remote"],
                "employment_types": ["internship"],
                "max_required_experience_years": 2,
                "avoid_roles": ["manual_qa"],
            },
            "skills": [
                {"name": "Python", "level": "ready", "evidence": ["proj_1"]},
                {"name": "FastAPI", "level": "learning", "evidence": []},
            ],
            "projects": [{"id": "proj_1", "title": "Proprietary Demo", "skills": ["Python"]}],
            "resumes": [
                {
                    "id": "backend_v1",
                    "label": "backend",
                    "version": "v1",
                    "local_path": "secret_resume.pdf",
                    "skill_tags": ["Python"],
                }
            ],
        }
    )


def _approved_targets() -> list[TargetConfig]:
    return [
        TargetConfig(provider="greenhouse", board="ghco", company="GH Co", enabled=True),
        TargetConfig(provider="lever", board="disabled_co", company="Disabled", enabled=False),
    ]


def test_sanitized_search_profile_strips_all_pii_and_private_evidence() -> None:
    """Verify sanitized search profile never leaks name, email, phone, projects, or resumes."""
    profile = _sample_profile()
    preview = preview_search_profile_payload(profile, include_graduation_cohort=False)
    sanitized = build_sanitized_search_profile(profile, include_graduation_cohort=False)

    assert "Secret Candidate Name" not in preview
    assert "private.person@example.invalid" not in preview
    assert "9999999999" not in preview
    assert "Proprietary Demo" not in preview
    assert "secret_resume.pdf" not in preview
    assert sanitized.graduation_year is None
    assert sanitized.skill_names == ["Python", "FastAPI"]


def test_validate_search_plan_rejects_unknown_targets_and_urls() -> None:
    """Verify planner validation blocks invented endpoints, URLs, and avoided terms."""
    targets = _approved_targets()

    with pytest.raises(ValueError, match="URLs"):
        validate_search_plan(
            SearchPlanProposal(
                role_aliases=["Backend Engineer"],
                skill_queries=["Python"],
                target_ids=["https://evil.example/jobs"],
                reason="bad url",
            ),
            approved_targets=targets,
            avoid_roles=["manual_qa"],
            source="local_llm",
            plan_hash="abc",
        )

    with pytest.raises(ValueError, match="Unknown or disabled"):
        validate_search_plan(
            SearchPlanProposal(
                role_aliases=["Backend Engineer"],
                skill_queries=["Python"],
                target_ids=["lever:disabled_co"],
                reason="disabled target",
            ),
            approved_targets=targets,
            avoid_roles=["manual_qa"],
            source="local_llm",
            plan_hash="abc",
        )

    valid = validate_search_plan(
        SearchPlanProposal(
            role_aliases=["Technology Analyst", "Manual QA Engineer", "https://spam.example"],
            skill_queries=["Python REST API graduate", "Python REST API graduate"],
            target_ids=["greenhouse:ghco"],
            reason="Include nonstandard graduate titles",
        ),
        approved_targets=targets,
        avoid_roles=["manual_qa"],
        source="local_llm",
        plan_hash="abc",
    )
    assert valid.role_aliases == ["Technology Analyst"]
    assert valid.skill_queries == ["Python REST API graduate"]
    assert valid.target_ids == ["greenhouse:ghco"]


def test_fake_llm_plan_caches_and_falls_back_when_invalid_or_unavailable(tmp_path: Path) -> None:
    """Verify nonstandard role alias generation, local caching, and manual fallback."""
    profile = _sample_profile()
    targets = _approved_targets()

    local_settings = AppSettings(base_dir=tmp_path, enable_local_llm=True)
    fake_good = _FakePlannerProvider(
        json.dumps(
            {
                "role_aliases": ["Technology Analyst", "Associate Backend Engineer"],
                "skill_queries": ["Python FastAPI junior"],
                "target_ids": ["greenhouse:ghco"],
                "reason": "Cover entry-level analyst and backend titles",
            }
        )
    )

    plan1 = get_or_build_search_plan(
        settings=local_settings,
        profile=profile,
        approved_targets=targets,
        local_provider=fake_good,
    )
    assert plan1.source == "local_llm"
    assert plan1.from_cache is False
    assert "Technology Analyst" in plan1.role_aliases
    assert fake_good.calls == 1

    # Second call hits local cache without invoking provider again.
    plan2 = get_or_build_search_plan(
        settings=local_settings,
        profile=profile,
        approved_targets=targets,
        local_provider=fake_good,
    )
    assert plan2.from_cache is True
    assert fake_good.calls == 1

    # Invalid LLM output falls back cleanly to deterministic manual template.
    fake_bad = _FakePlannerProvider(
        '{"role_aliases": [], "target_ids": ["unknown:board"], "reason": "x"}'
    )
    fallback_plan = get_or_build_search_plan(
        settings=local_settings,
        profile=profile,
        approved_targets=targets,
        local_provider=fake_bad,
        refresh=True,
    )
    assert fallback_plan.source == "manual_template"
    assert "Software Engineer I" in fallback_plan.role_aliases
    assert fallback_plan.warnings

    # Cloud planner must NOT run unless enable_sanitized_cloud_planning=True.
    cloud_blocked_settings = AppSettings(
        base_dir=tmp_path / "cloud_off",
        enable_public_llm=True,
        public_llm_provider="groq",
        enable_sanitized_cloud_planning=False,
    )
    cloud_spy = _FakePlannerProvider(fake_good.response_json)
    offline_plan = get_or_build_search_plan(
        settings=cloud_blocked_settings,
        profile=profile,
        approved_targets=targets,
        cloud_provider=cloud_spy,
    )
    assert offline_plan.source == "manual_template"
    assert cloud_spy.calls == 0


def test_execute_search_plan_runs_through_approved_adapter_only(tmp_path: Path) -> None:
    """Verify plan execution dispatches to approved ATS adapters and respects board-only caps."""
    settings = AppSettings(base_dir=tmp_path)
    settings.ensure_runtime_directories()
    assert settings.db_path is not None

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url_for_path(settings.db_path))
    command.upgrade(cfg, "head")

    targets = _approved_targets()
    plan = get_or_build_search_plan(
        settings=settings,
        profile=_sample_profile(),
        approved_targets=targets,
    )
    assert translate_queries_for_provider(plan, "greenhouse") == []

    gh_bytes = (FIXTURES_DIR / "greenhouse_jobs.json").read_bytes()
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, content=gh_bytes))
    )
    engine = create_sqlite_engine(settings.db_path)
    try:
        report = execute_search_plan(
            settings=settings,
            session_factory=create_session_factory(engine),
            plan=plan,
            approved_targets=targets,
            client=client,
            sleep_fn=lambda _s: None,
        )
        assert report.targets_processed == 1
        assert report.outcomes[0].fetched_count == 2
        assert report.board_only_coverage is True
    finally:
        client.close()
        engine.dispose()
