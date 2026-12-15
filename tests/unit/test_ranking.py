"""Unit tests for deterministic ranking, skill aliases, eligibility, and resume routing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.profile import CandidateProfile
from app.ranking import (
    JobInput,
    ScoringWeights,
    compare_resumes,
    compute_freshness_factor,
    extract_jd_skills,
    load_scoring_config,
    score_job,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _sample_profile() -> CandidateProfile:
    return CandidateProfile.model_validate(
        {
            "schema_version": 1,
            "profile_version": 1,
            "identity": {"name": "Example Candidate", "email": "candidate@example.invalid"},
            "education": {"degree": "B.Tech", "graduation_year": 2027},
            "preferences": {
                "role_families": ["backend", "ai_data", "software"],
                "locations": ["Bengaluru", "Remote"],
                "employment_types": ["internship", "full_time"],
                "max_required_experience_years": 2,
                "avoid_roles": ["manual_qa"],
            },
            "skills": [
                {"name": "Python", "level": "ready", "evidence": ["project_demo"]},
                {"name": "PostgreSQL", "level": "ready", "evidence": ["project_demo"]},
                {"name": "Redis", "level": "learning", "evidence": []},
            ],
            "projects": [
                {
                    "id": "project_demo",
                    "title": "Demo API",
                    "skills": ["Python", "PostgreSQL"],
                }
            ],
            "resumes": [
                {
                    "id": "backend_v1",
                    "label": "backend",
                    "version": "v1",
                    "local_path": "backend_v1.pdf",
                    "skill_tags": ["Python", "PostgreSQL", "SQL"],
                    "active": True,
                },
                {
                    "id": "ai_v1",
                    "label": "ai_data",
                    "version": "v1",
                    "local_path": "ai_v1.pdf",
                    "skill_tags": ["Python"],
                    "active": True,
                },
                {
                    "id": "legacy_v0",
                    "label": "backend",
                    "version": "v0",
                    "local_path": "legacy.pdf",
                    "skill_tags": ["Python", "PostgreSQL", "Redis"],
                    "active": False,
                },
            ],
        }
    )


def test_scoring_weights_must_sum_to_100() -> None:
    """Verify invalid weight sums fail validation and config/scoring.yaml loads cleanly."""
    with pytest.raises(ValidationError, match="sum to 100"):
        ScoringWeights(
            required_skills=30,
            experience=20,
            projects_domain=15,
            role_preference=15,
            location_work=10,
            preferred_skills=5,
            freshness=4,
        )

    cfg = load_scoring_config(REPO_ROOT / "config" / "scoring.yaml")
    assert cfg.scoring_version == 1


def test_skill_aliases_and_java_javascript_isolation() -> None:
    """Verify alias normalization and that JavaScript does not match Java."""
    cfg = load_scoring_config(REPO_ROOT / "config" / "scoring.yaml")
    jd = "Required:\nBuild services with Postgres and JavaScript.\nPreferred:\nDocker."
    req, pref = extract_jd_skills(jd, cfg.skill_aliases)

    assert "PostgreSQL" in req
    assert "JavaScript" in req
    assert "Java" not in req
    assert pref == ["Docker"]


def test_freshness_factor_boundaries() -> None:
    """Verify freshness decay thresholds and unknown timestamp handling."""
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    assert compute_freshness_factor(now - timedelta(hours=12), now) == 1.0
    assert compute_freshness_factor(now - timedelta(days=5), now) == 0.7
    assert compute_freshness_factor(now - timedelta(days=20), now) == 0.4
    assert compute_freshness_factor(now - timedelta(days=60), now) == 0.2
    assert compute_freshness_factor(None, now) == 0.5


def test_resume_comparison_renormalizes_and_ignores_inactive() -> None:
    """Verify 80/20 weighting, renormalization, and inactive resume exclusion."""
    cfg = load_scoring_config(REPO_ROOT / "config" / "scoring.yaml")
    profile = _sample_profile()

    scores, best = compare_resumes(
        profile.resumes,
        required_skills=["Python", "Postgres"],
        preferred_skills=[],
        skill_aliases=cfg.skill_aliases,
    )
    assert "legacy_v0" not in scores
    assert scores == {"backend_v1": 100, "ai_v1": 50}
    assert best == "backend_v1"

    empty_scores, empty_best = compare_resumes(profile.resumes, [], [], cfg.skill_aliases)
    assert empty_scores == {}
    assert empty_best is None


def test_score_job_eligibility_blockers_unknowns_and_range() -> None:
    """Verify eligible, needs_review, and ineligible blocker separation."""
    cfg = load_scoring_config(REPO_ROOT / "config" / "scoring.yaml")
    profile = _sample_profile()
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)

    eligible_job = JobInput(
        id=1,
        company="Example Co",
        title="Backend Engineering Intern",
        location="Bengaluru",
        remote_type="hybrid",
        jd_text="Required: Python, Postgres.\nPreferred: Redis.\n0-1 years experience.",
        posted_at=now - timedelta(days=1),
    )
    v_ok = score_job(eligible_job, profile, cfg, now=now)
    assert v_ok.eligibility == "eligible"
    assert v_ok.hard_blockers == []
    assert v_ok.recommended_resume_id == "backend_v1"
    assert 80 <= v_ok.score <= 100

    review_job = JobInput(
        id=2,
        company="Example Co",
        title="Backend Software Engineer",
        location=None,
        remote_type="unknown",
        jd_text="Must have Python. Work authorization required.",
        posted_at=None,
    )
    v_review = score_job(review_job, profile, cfg, now=now)
    assert v_review.eligibility == "needs_review"
    assert "work_authorization" in v_review.unknowns
    assert "experience_years" in v_review.unknowns
    assert 0 <= v_review.score <= 100

    blocked_job = JobInput(
        id=3,
        company="Example Co",
        title="Senior Manual QA Engineer",
        location="Bengaluru",
        jd_text="Minimum 5 years experience required.",
    )
    v_blocked = score_job(blocked_job, profile, cfg, now=now)
    assert v_blocked.eligibility == "ineligible"
    assert any(b.startswith("avoid_role:") for b in v_blocked.hard_blockers)
    assert any(b.startswith("experience_years:") for b in v_blocked.hard_blockers)
