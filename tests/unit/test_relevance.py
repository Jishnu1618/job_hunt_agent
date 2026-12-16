"""Unit tests for Phase 1C batched semantic relevance screening and backlog tracking."""

from __future__ import annotations

import json
from pathlib import Path

from alembic import command
from alembic.config import Config

from app.db import create_session_factory, create_sqlite_engine, sqlite_url_for_path
from app.discovery.planner import SanitizedSearchProfile
from app.discovery.relevance import (
    ScreeningBatchJobInput,
    get_latest_relevance_facts,
    screen_active_jobs,
)
from app.discovery.service import import_manual_job, list_jobs
from app.profile import CandidateProfile
from app.ranking import load_scoring_config
from app.settings import AppSettings
from app.tracking import rank_active_jobs

REPO_ROOT = Path(__file__).resolve().parents[2]


class _FakeClassifier:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.batches_seen: list[list[int]] = []

    def classify_batch_json(
        self,
        *,
        sanitized_profile: SanitizedSearchProfile,
        jobs: list[ScreeningBatchJobInput],
    ) -> str:
        _ = sanitized_profile
        self.batches_seen.append([j.job_id for j in jobs])
        return self._handler(jobs)


def _setup_env(tmp_path: Path, *, enable_local_llm: bool = True):
    settings = AppSettings(base_dir=tmp_path, enable_local_llm=enable_local_llm)
    settings.ensure_runtime_directories()
    assert settings.db_path is not None
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url_for_path(settings.db_path))
    command.upgrade(cfg, "head")
    engine = create_sqlite_engine(settings.db_path)
    profile = CandidateProfile.model_validate(
        json.loads((REPO_ROOT / "config" / "profile.example.json").read_text(encoding="utf-8"))
    )
    return settings, engine, create_session_factory(engine), profile


def test_rules_fallback_handles_unusual_title_misleading_senior_and_missing_jd(
    tmp_path: Path,
) -> None:
    """Verify offline rules keep unusual/entry-level JDs and mark missing JD uncertain."""
    settings, engine, factory, profile = _setup_env(tmp_path, enable_local_llm=False)
    try:
        j_unusual = import_manual_job(
            factory,
            company="Alpha",
            title="Technology Analyst",
            jd_text="Build Python APIs and backend services. 0-1 years experience.",
        )
        j_misleading = import_manual_job(
            factory,
            company="Beta",
            title="Senior Member of Technical Staff",
            jd_text="Entry-level graduate role (0-1 years) building Python backends.",
        )
        j_missing = import_manual_job(
            factory,
            company="Gamma",
            title="Backend Developer",
            jd_text="Apply today.",
        )
        j_blocked = import_manual_job(
            factory,
            company="Delta",
            title="Manual QA Tester",
            jd_text="Execute manual QA regression suites and test plans.",
        )

        summary = screen_active_jobs(
            settings=settings,
            session_factory=factory,
            profile=profile,
        )
        assert summary.degraded_mode is True
        assert summary.relevant == 2
        assert summary.uncertain == 1
        assert summary.unlikely == 1

        rel_jobs = list_jobs(factory, relevance="relevant")
        assert {j.id for j in rel_jobs} == {j_unusual.id, j_misleading.id}
        unc_jobs = list_jobs(factory, relevance="uncertain")
        assert [j.id for j in unc_jobs] == [j_missing.id]
        unl_jobs = list_jobs(factory, relevance="unlikely")
        assert [j.id for j in unl_jobs] == [j_blocked.id]
    finally:
        engine.dispose()


def test_batched_llm_evidence_validation_partial_batch_budget_and_phase2_reuse(
    tmp_path: Path,
) -> None:
    """Verify fake LLM validation, unverified snippet rejection, budget backlog, and reuse."""
    settings, engine, factory, profile = _setup_env(tmp_path, enable_local_llm=True)
    try:
        j1 = import_manual_job(
            factory,
            company="Alpha",
            title="Technology Analyst",
            jd_text="Build Python and PostgreSQL services for graduate engineers.",
        )
        j2 = import_manual_job(
            factory,
            company="Beta",
            title="Associate Engineer",
            jd_text="Develop distributed services in Go and Kubernetes.",
        )
        j3 = import_manual_job(
            factory,
            company="Gamma",
            title="Software Engineer",
            jd_text="Build Python backend pipelines and SQL data models.",
        )

        def handler(batch: list[ScreeningBatchJobInput]) -> str:
            items = []
            for item in batch:
                if item.job_id == j1.id:
                    items.append(
                        {
                            "job_id": j1.id,
                            "relevance": "relevant",
                            "role_family": "backend",
                            "evidence_snippets": ["Build Python and PostgreSQL services"],
                            "required_skills": ["Python", "PostgreSQL"],
                            "preferred_skills": ["Redis"],
                            "explanation": "Strong Python/PostgreSQL backend match.",
                        }
                    )
                elif item.job_id == j2.id:
                    # Hallucinated evidence snippet + fabricated extra job_id=9999.
                    items.append(
                        {
                            "job_id": j2.id,
                            "relevance": "relevant",
                            "role_family": "backend",
                            "evidence_snippets": ["10 years of nonexistent Rust"],
                            "required_skills": [],
                            "preferred_skills": [],
                            "explanation": "Hallucinated evidence.",
                        }
                    )
                    items.append(
                        {
                            "job_id": 9999,
                            "relevance": "relevant",
                            "role_family": "backend",
                            "evidence_snippets": ["anything"],
                            "required_skills": [],
                            "preferred_skills": [],
                            "explanation": "Fabricated ID.",
                        }
                    )
            return json.dumps({"items": items})

        fake_llm = _FakeClassifier(handler)
        # Budget=1 with batch_size=2 leaves j3 in not_screened backlog.
        s1 = screen_active_jobs(
            settings=settings,
            session_factory=factory,
            profile=profile,
            local_provider=fake_llm,
            batch_size=2,
            remaining_budget=1,
        )
        assert s1.batches_used == 1
        assert s1.stop_reason == "budget_exhausted"
        assert s1.relevant == 1
        assert s1.uncertain == 1
        assert s1.not_screened == 1

        backlog = list_jobs(factory, relevance="not_screened")
        assert [j.id for j in backlog] == [j3.id]

        # Next run with fresh budget hits cache for j1/j2 and screens j3 only.
        fake_llm.batches_seen.clear()
        s2 = screen_active_jobs(
            settings=settings,
            session_factory=factory,
            profile=profile,
            local_provider=fake_llm,
            batch_size=2,
            remaining_budget=2,
        )
        assert s2.screened_from_cache == 2
        assert fake_llm.batches_seen == [[j3.id]]

        # Phase 2 ranking reuses verified public facts from j1 screening.
        scoring_cfg = load_scoring_config(REPO_ROOT / "config" / "scoring.yaml")
        ranked = rank_active_jobs(factory, profile, scoring_cfg)
        j1_verdict = next(r.verdict for r in ranked if r.job_id == j1.id)
        assert "Redis" in j1_verdict.preferred_skills

        with factory() as session:
            facts = get_latest_relevance_facts(session, j1.id, "missing")
            assert facts is None
    finally:
        engine.dispose()
