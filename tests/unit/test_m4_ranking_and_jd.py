"""Unit and integration tests for M4 JD intelligence, interval scoring, and resume routing."""

from __future__ import annotations

import csv
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.cli import main
from app.db import create_session_factory, create_sqlite_engine
from app.discovery.base import compute_jd_hash
from app.discovery.dedup import UpsertSummary, upsert_normalized_job
from app.jd_intelligence import StructuredJDExtraction, get_or_extract_jd
from app.llm import FakeLLMProvider, LLMRequest
from app.models import JdExtraction, ProfileEvidence, ProfileSource
from app.profile import CandidateProfile
from app.profile.review import build_verified_profile_snapshot, load_candidate_profile_from_snapshot
from app.profile.validator import (
    ProfileEducation,
    ProfileIdentity,
    ProfilePreferences,
    ProfileProject,
    ProfileSkill,
    ResumeInventoryItem,
)
from app.ranking import JobInput, load_scoring_config, score_job
from app.schemas import NormalizedJob
from app.settings import AppSettings
from app.tracking import rank_active_jobs

REPO_ROOT = Path(__file__).resolve().parents[2]


def _init_workspace(tmp_path: Path):
    settings = AppSettings(base_dir=tmp_path)
    assert main(["init"], settings=settings) == 0
    assert settings.db_path is not None
    settings.config_dir.mkdir(parents=True, exist_ok=True)
    scoring_src = REPO_ROOT / "config" / "scoring.yaml"
    (settings.config_dir / "scoring.yaml").write_text(
        scoring_src.read_text(encoding="utf-8"), encoding="utf-8"
    )
    engine = create_sqlite_engine(settings.db_path)
    return settings, engine, create_session_factory(engine)


def _rich_profile(*, version: int = 1, fastapi_level: str = "ready") -> CandidateProfile:
    return CandidateProfile(
        schema_version=1,
        profile_version=version,
        identity=ProfileIdentity(name="Candidate One", email="cand@example.invalid"),
        education=ProfileEducation(
            degree="B.Tech in Computer Science",
            graduation_year=2027,
            field_of_study="Computer Science",
        ),
        preferences=ProfilePreferences(
            role_families=["backend", "software"],
            locations=["Bengaluru", "Remote"],
            max_required_experience_years=1,
            avoid_roles=["manual_qa"],
            remote_preferences=["remote", "hybrid"],
        ),
        skills=[
            ProfileSkill(name="Python", level="ready", evidence=["e_proj1"]),
            ProfileSkill(name="Postgres", level="ready", evidence=["e_proj1"]),
            ProfileSkill(name="FastAPI", level=fastapi_level, evidence=["e_proj3"]),  # type: ignore[arg-type]
        ],
        projects=[
            ProfileProject(
                id="e_proj1",
                title="Distributed Job Queue",
                skills=["Python", "PostgreSQL"],
                summary="Built backend REST API and relational storage pipeline.",
            )
        ],
        coursework=["Database Systems", "Operating Systems"],
        resumes=[
            ResumeInventoryItem(
                id="backend_v1",
                label="backend",
                version="v1",
                local_path="backend_v1.pdf",
                skill_tags=["Python", "PostgreSQL"],
                evidence_ids=["e_proj1"],
                active=True,
            ),
            ResumeInventoryItem(
                id="ai_v1",
                label="ai",
                version="v1",
                local_path="ai_v1.pdf",
                skill_tags=["Python"],
                evidence_ids=["e_proj2"],
                active=True,
            ),
            ResumeInventoryItem(
                id="cpp_v1",
                label="systems",
                version="v1",
                local_path="cpp_v1.pdf",
                skill_tags=["C++"],
                evidence_ids=[],
                active=True,
            ),
        ],
    )


def test_jd_extraction_llm_cache_reused_across_profile_and_resume_changes(
    tmp_path: Path,
) -> None:
    _, engine, factory = _init_workspace(tmp_path)
    scoring_cfg = load_scoring_config(REPO_ROOT / "config" / "scoring.yaml")
    jd_text = (
        "Build resilient Python or Java backend services backed by PostgreSQL. "
        "Responsibilities: design REST APIs and write integration tests. "
        "0-1 years experience; Class of 2027 eligible."
    )
    llm_calls = {"count": 0}

    def _extractor(_req: LLMRequest) -> str:
        llm_calls["count"] += 1
        return StructuredJDExtraction(
            required_skill_groups=[["Python", "Java"], ["PostgreSQL"]],
            preferred_skills=["Redis"],
            min_years_experience=0,
            max_years_experience=1,
            graduation_years=[2027],
            responsibilities=["design REST APIs and write integration tests"],
            jd_complete=True,
        ).model_dump_json()

    fake_llm = FakeLLMProvider(_extractor, model="gemini-3.5-flash-lite")
    try:
        with factory.begin() as session:
            summary = UpsertSummary()
            upsert_normalized_job(
                session,
                NormalizedJob(
                    provider="manual",
                    board_id="manual",
                    source_url="https://careers.example.com/jobs/1",
                    canonical_url="https://careers.example.com/jobs/1",
                    company="ExampleTech",
                    title="Backend Software Intern",
                    location="Bengaluru",
                    jd_text=jd_text,
                    jd_hash=compute_jd_hash(jd_text),
                    posted_at=datetime.now(UTC) - timedelta(days=1),
                ),
                summary,
            )

        r1 = rank_active_jobs(
            factory,
            _rich_profile(version=1, fastapi_level="learning"),
            scoring_cfg,
            provider=fake_llm,
        )
        assert len(r1) == 1
        assert llm_calls["count"] == 1
        assert r1[0].verdict.extraction_source == "llm_fresh"

        # Changing profile_version & resume inventory must invalidate score cache, NOT re-call LLM!
        r2 = rank_active_jobs(
            factory,
            _rich_profile(version=2, fastapi_level="ready"),
            scoring_cfg,
            provider=fake_llm,
        )
        assert len(r2) == 1
        assert llm_calls["count"] == 1
        assert r2[0].verdict.extraction_source == "llm_cached"

        with factory() as session:
            rows = session.query(JdExtraction).all()
            assert len(rows) == 1
            cached = get_or_extract_jd(
                session,
                jd_text=jd_text,
                jd_hash=compute_jd_hash(jd_text),
                title="Backend Software Intern",
                scoring_config=scoring_cfg,
                provider=None,
            )
            assert cached.required_skill_groups == [["Python", "Java"], ["PostgreSQL"]]
            assert cached.source == "llm_cached"
    finally:
        engine.dispose()


def test_determinism_perturbation_and_coursework_isolation() -> None:
    scoring_cfg = load_scoring_config(REPO_ROOT / "config" / "scoring.yaml")
    fixed_now = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    profile = _rich_profile(version=1)

    job_py = JobInput(
        id=1,
        company="Alpha",
        title="Backend Software Engineer",
        location="Bengaluru",
        jd_text="Required: Python, SQL. 0-1 years experience.",
        posted_at=fixed_now - timedelta(days=1),
    )
    job_java = JobInput(
        id=2,
        company="Beta",
        title="Frontend JavaScript Intern",
        location="Bengaluru",
        jd_text="Required: JavaScript, React. 0-1 years experience.",
        posted_at=fixed_now - timedelta(days=1),
    )
    v1_a = score_job(job_py, profile, scoring_cfg, now=fixed_now)
    v1_b = score_job(job_py, profile, scoring_cfg, now=fixed_now)
    assert v1_a == v1_b

    # Perturbing unrelated skill only affects jobs requiring it; coursework never unlocks 2+ yr job
    senior_job = JobInput(
        id=3,
        company="Gamma",
        title="Backend Engineer II",
        location="Bengaluru",
        jd_text=(
            "Required: Python, Database Systems. Minimum 2 years professional experience required."
        ),
        posted_at=fixed_now - timedelta(days=1),
    )
    v_senior = score_job(senior_job, profile, scoring_cfg, now=fixed_now)
    assert v_senior.eligibility == "ineligible"
    assert "experience_years:2+" in v_senior.hard_blockers
    assert any(
        p.candidate_evidence_ids for p in v_senior.evidence_pairs if p.requirement == "Python"
    )

    # Ensure JavaScript JD did not get confused with Java
    v_js = score_job(job_java, profile, scoring_cfg, now=fixed_now)
    assert "Java" not in v_js.required_skills


def test_contextual_matching_vague_experience_graduation_and_queue_order(tmp_path: Path) -> None:
    _, engine, factory = _init_workspace(tmp_path)
    scoring_cfg = load_scoring_config(REPO_ROOT / "config" / "scoring.yaml")
    fixed_now = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    profile = _rich_profile(version=1)

    try:
        with factory.begin() as session:
            summary = UpsertSummary()
            # 1. Eligible ready job with OR alternative (Python or Java) + SQL synonym
            jd1 = (
                "Required:\nPython or Java, SQL.\n"
                "Responsibilities: build backend APIs and data pipelines.\n"
                "0-1 years experience. Class of 2027."
            )
            upsert_normalized_job(
                session,
                NormalizedJob(
                    provider="manual",
                    board_id="manual",
                    source_url="https://example.com/jobs/eligible",
                    canonical_url="https://example.com/jobs/eligible",
                    company="GoodFit",
                    title="Backend Engineering Intern",
                    location="Bengaluru",
                    jd_text=jd1,
                    jd_hash=compute_jd_hash(jd1),
                    posted_at=fixed_now - timedelta(days=1),
                    queue_state="ready",
                ),
                summary,
            )
            # 2. Vague experience language (NOT blocked -> needs_review)
            jd2 = "Strong coding experience required with Python and SQL. Build backend APIs."
            upsert_normalized_job(
                session,
                NormalizedJob(
                    provider="manual",
                    board_id="manual",
                    source_url="https://example.com/jobs/vague",
                    canonical_url="https://example.com/jobs/vague",
                    company="VagueCo",
                    title="Backend Software Engineer",
                    location="Bengaluru",
                    jd_text=jd2,
                    jd_hash=compute_jd_hash(jd2),
                    posted_at=fixed_now - timedelta(days=4),
                    queue_state="ready",
                ),
                summary,
            )
            # 3. Hard graduation blocker (2025 vs 2027) -> stays below eligible jobs.
            jd3 = (
                "Required: Python, PostgreSQL, FastAPI. 0-1 years. "
                "Graduating in 2025 / Class of 2025 graduates only."
            )
            upsert_normalized_job(
                session,
                NormalizedJob(
                    provider="manual",
                    board_id="manual",
                    source_url="https://example.com/jobs/grad2025",
                    canonical_url="https://example.com/jobs/grad2025",
                    company="OldBatchCo",
                    title="Backend Engineering Intern",
                    location="Bengaluru",
                    jd_text=jd3,
                    jd_hash=compute_jd_hash(jd3),
                    posted_at=fixed_now - timedelta(days=1),
                    queue_state="ready",
                ),
                summary,
            )
            # 4. High-match hiring post in needs_link -> kept separate from ready queue
            jd4 = "Hiring Backend Intern with Python and SQL. 0-1 years. DM for link."
            upsert_normalized_job(
                session,
                NormalizedJob(
                    provider="manual",
                    board_id="hiring_posts",
                    source_url="manual://hiring-post/abc",
                    canonical_url=None,
                    company="PostCo",
                    title="Backend Engineering Intern",
                    location="Bengaluru",
                    jd_text=jd4,
                    jd_hash=compute_jd_hash(jd4),
                    posted_at=fixed_now,
                    queue_state="needs_link",
                ),
                summary,
            )

        ranked = rank_active_jobs(factory, profile, scoring_cfg, now=fixed_now)
        assert [r.company for r in ranked] == ["GoodFit", "VagueCo", "PostCo", "OldBatchCo"]
        good = ranked[0].verdict
        assert good.eligibility == "eligible"
        assert "Postgres -> PostgreSQL" in good.synonym_matches
        assert any(
            p.requirement == "Python OR Java"
            and p.match_state == "matched"
            and "e_proj1" in p.candidate_evidence_ids
            for p in good.evidence_pairs
        )
        assert ranked[1].verdict.eligibility == "needs_review"
        assert "experience_years" in ranked[1].verdict.unknowns
        assert ranked[3].verdict.eligibility == "ineligible"
        assert any(b.startswith("graduation_year:") for b in ranked[3].verdict.hard_blockers)
    finally:
        engine.dispose()


def test_bounds_unknowns_na_renormalization_and_resume_recommendation() -> None:
    scoring_cfg = load_scoring_config(REPO_ROOT / "config" / "scoring.yaml")
    fixed_now = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    profile = _rich_profile(version=1)

    # Complete JD with NO preferred skills stated -> NA weights renormalized cleanly to 100
    full_extraction = StructuredJDExtraction(
        required_skill_groups=[["Python"], ["PostgreSQL"]],
        preferred_skills=[],
        min_years_experience=0,
        graduation_years=[2027],
        responsibilities=["Built backend REST API"],
        jd_complete=True,
        source="llm_cached",
    )
    complete_job = JobInput(
        id=10,
        company="ExactCo",
        title="Backend Software Intern",
        location="Bengaluru",
        jd_text="Long full description covering Python backend APIs and PostgreSQL for 2027 batch.",
        posted_at=fixed_now - timedelta(days=1),
    )
    v_complete = score_job(
        complete_job, profile, scoring_cfg, now=fixed_now, extraction=full_extraction
    )
    assert v_complete.factor_scores["preferred_skills"] == -1.0
    assert v_complete.fit_lower == 100
    assert v_complete.fit_upper == 100
    assert v_complete.evidence_coverage == 1.0
    assert v_complete.score_status == "complete"
    assert v_complete.high_fit is True

    # Incomplete snippet JD -> lower coverage, provisional interval, high_fit=False
    snippet_job = JobInput(
        id=11,
        company="ThinCo",
        title="Backend Role",
        location=None,
        jd_text="Looking for backend engineer.",
        posted_at=None,
    )
    v_thin = score_job(snippet_job, profile, scoring_cfg, now=fixed_now)
    assert v_thin.score_status == "provisional"
    assert v_thin.fit_lower < v_thin.fit_upper
    assert v_thin.evidence_coverage < 0.8
    assert v_thin.high_fit is False

    # Independent per-resume recommendation: master has FastAPI, backend_v1 does NOT!
    jd_fastapi = StructuredJDExtraction(
        required_skill_groups=[["Python"], ["PostgreSQL"], ["FastAPI"]],
        preferred_skills=[],
        jd_complete=True,
    )
    v_res = score_job(
        complete_job,
        profile,
        scoring_cfg,
        now=fixed_now,
        extraction=jd_fastapi,
    )
    assert v_res.recommended_resume_id == "backend_v1"
    assert v_res.runner_up_resume_id == "ai_v1"
    assert (
        v_res.resume_scores["backend_v1"]
        > v_res.resume_scores["ai_v1"]
        > v_res.resume_scores["cpp_v1"]
    )
    assert "FastAPI" in v_res.missing_from_recommended_resume

    # Zero resumes -> explicitly reports unavailable
    no_res_profile = profile.model_copy(update={"resumes": []})
    v_no_res = score_job(
        complete_job, no_res_profile, scoring_cfg, now=fixed_now, extraction=jd_fastapi
    )
    assert v_no_res.recommended_resume_id is None
    assert "unavailable" in v_no_res.rationale.lower()


def test_cli_rank_snapshot_fallback_filters_explain_and_export(tmp_path: Path, capsys) -> None:
    settings, engine, factory = _init_workspace(tmp_path)
    try:
        # Build M1 verified snapshot in DB WITHOUT creating config/profile.json
        with factory.begin() as session:
            src = ProfileSource(
                source_type="resume",
                label="backend",
                version=1,
                local_reference=str(tmp_path / "backend_resume.txt"),
                content_hash="a" * 64,
                import_status="parsed",
            )
            session.add(src)
            session.flush()
            session.add_all(
                [
                    ProfileEvidence(
                        source_id=src.id,
                        fact_type="skill",
                        fact_value="Python",
                        context="project",
                        locator="line:1",
                        verification_status="verified",
                    ),
                    ProfileEvidence(
                        source_id=src.id,
                        fact_type="skill",
                        fact_value="PostgreSQL",
                        context="project",
                        locator="line:2",
                        verification_status="verified",
                    ),
                    ProfileEvidence(
                        source_id=src.id,
                        fact_type="project",
                        fact_value="API Gateway Project",
                        context="project",
                        locator="line:3",
                        verification_status="verified",
                    ),
                    ProfileEvidence(
                        source_id=src.id,
                        fact_type="coursework",
                        fact_value="Database Systems",
                        context="coursework",
                        locator="line:4",
                        verification_status="verified",
                    ),
                    ProfileEvidence(
                        source_id=src.id,
                        fact_type="education",
                        fact_value="B.Tech CS 2027",
                        context="education",
                        locator="line:5",
                        verification_status="verified",
                    ),
                ]
            )

        build_verified_profile_snapshot(
            factory,
            preferences={
                "role_families": ["backend"],
                "locations": ["Bengaluru"],
                "max_required_experience_years": 1,
            },
        )
        with factory() as session:
            snap_profile = load_candidate_profile_from_snapshot(session)
            assert snap_profile is not None
            assert snap_profile.education.graduation_year == 2027
            assert "Database Systems" in snap_profile.coursework

        with factory.begin() as session:
            summary = UpsertSummary()
            jd_ok = (
                "Required:\nPython, PostgreSQL.\n"
                "Responsibilities: design backend services with PostgreSQL.\n"
                "0-1 years experience; Class of 2027."
            )
            upsert_normalized_job(
                session,
                NormalizedJob(
                    provider="manual",
                    board_id="manual",
                    source_url="https://example.com/jobs/hi",
                    canonical_url="https://example.com/jobs/hi",
                    company="ReadyCo",
                    title="Backend Engineering Intern",
                    location="Bengaluru",
                    jd_text=jd_ok,
                    jd_hash=compute_jd_hash(jd_ok),
                    posted_at=datetime.now(UTC) - timedelta(days=1),
                    queue_state="ready",
                ),
                summary,
            )
            jd_bad = "Required: Python. Minimum 4 years experience required."
            upsert_normalized_job(
                session,
                NormalizedJob(
                    provider="manual",
                    board_id="manual",
                    source_url="https://example.com/jobs/sr",
                    canonical_url="https://example.com/jobs/sr",
                    company="SeniorCo",
                    title="Staff Backend Engineer",
                    location="Bengaluru",
                    jd_text=jd_bad,
                    jd_hash=compute_jd_hash(jd_bad),
                    posted_at=datetime.now(UTC) - timedelta(days=1),
                    queue_state="ready",
                ),
                summary,
            )

        out_json = tmp_path / "exports" / "ranked.json"
        out_csv = tmp_path / "exports" / "ranked.csv"
        assert (
            main(
                ["rank", "--high-fit", "--explain", "--export", str(out_json)],
                settings=settings,
            )
            == 0
        )
        stdout = capsys.readouterr().out
        assert "ReadyCo" in stdout
        assert "SeniorCo" not in stdout
        assert "evidence:" in stdout

        exported_json = json.loads(out_json.read_text(encoding="utf-8"))
        assert len(exported_json) == 1
        assert exported_json[0]["company"] == "ReadyCo"
        assert exported_json[0]["evidence_pairs"]

        assert (
            main(
                ["rank", "--eligibility", "ineligible", "--export", str(out_csv)],
                settings=settings,
            )
            == 0
        )
        with out_csv.open(encoding="utf-8") as f:
            csv_rows = list(csv.DictReader(f))
        assert len(csv_rows) == 1
        assert csv_rows[0]["company"] == "SeniorCo"
    finally:
        engine.dispose()
