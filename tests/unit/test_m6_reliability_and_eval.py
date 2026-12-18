"""M6 Gate tests: quota/retries, no paid fallback, recovery, idempotency, restore, and eval."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.backup import create_backup
from app.cli import main
from app.db import create_session_factory, create_sqlite_engine
from app.discovery.agent import BrowserDiscoveryReport
from app.discovery.base import compute_jd_hash
from app.discovery.dedup import UpsertSummary, upsert_normalized_job
from app.discovery.scheduler import reconcile_stale_running_runs, run_multi_source_discovery
from app.evaluation import LabeledFixtureCase, evaluate_ranking_against_labeled_set
from app.jd_intelligence import StructuredJDExtraction
from app.llm import (
    FakeLLMProvider,
    GeminiProvider,
    GroqProvider,
    LLMRequest,
    OllamaProvider,
    OpenRouterProvider,
    ProviderQuotaError,
    get_quota_summary,
)
from app.models import DiscoveryRun, Job
from app.profile import CandidateProfile
from app.profile.validator import (
    ProfileEducation,
    ProfileIdentity,
    ProfilePreferences,
    ProfileProject,
    ProfileSkill,
)
from app.ranking import JobInput, load_scoring_config
from app.schemas import NormalizedJob, SourceConfig, SourcesFileConfig
from app.settings import AppSettings
from app.tracking import rank_active_jobs

REPO_ROOT = Path(__file__).resolve().parents[2]


def _init_workspace(tmp_path: Path, **setting_kwargs):
    settings = AppSettings(base_dir=tmp_path, **setting_kwargs)
    assert main(["init"], settings=settings) == 0
    assert settings.db_path is not None
    settings.config_dir.mkdir(parents=True, exist_ok=True)
    (settings.config_dir / "scoring.yaml").write_text(
        (REPO_ROOT / "config" / "scoring.yaml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    engine = create_sqlite_engine(settings.db_path)
    return settings, engine, create_session_factory(engine)


def _sample_profile() -> CandidateProfile:
    return CandidateProfile(
        schema_version=1,
        profile_version=1,
        identity=ProfileIdentity(name="Candidate One", email="cand@example.invalid"),
        education=ProfileEducation(degree="B.Tech CS", graduation_year=2027),
        preferences=ProfilePreferences(
            role_families=["backend", "software"],
            locations=["Bengaluru", "Remote"],
            max_required_experience_years=1,
            avoid_roles=["sales", "manual_qa"],
            remote_preferences=["remote", "hybrid"],
        ),
        skills=[
            ProfileSkill(name="Python", level="ready", evidence=["e1"]),
            ProfileSkill(name="PostgreSQL", level="ready", evidence=["e1"]),
            ProfileSkill(name="FastAPI", level="ready", evidence=["e1"]),
        ],
        projects=[
            ProfileProject(
                id="e1",
                title="API Backend Service",
                skills=["Python", "PostgreSQL", "FastAPI"],
            )
        ],
    )


def test_quota_enforcement_bounded_retry_and_no_paid_fallback(tmp_path: Path) -> None:
    settings = AppSettings(
        base_dir=tmp_path,
        enable_local_llm=True,
        enable_public_llm=True,
        public_llm_provider="groq",
        bulk_public_llm_provider="gemini",
        enable_sanitized_cloud_planning=True,
        daily_cloud_request_budget=2,
    )

    # 1. Paid OpenRouter model rejected before any network call
    or_settings = AppSettings(
        base_dir=tmp_path,
        enable_public_llm=True,
        public_llm_provider="openrouter",
    )
    paid_or = OpenRouterProvider(
        or_settings,
        model="anthropic/claude-3.5-sonnet",
        api_key="sk-or-test",  # noqa: S106
    )
    with pytest.raises(ProviderQuotaError, match=":free"):
        paid_or.generate_json(
            LLMRequest(
                task_name="jd_extract",
                classification="PUBLIC",
                system_prompt="sys",
                user_prompt="jd",
            )
        )

    # 2. Transient HTTP 429 recovers via bounded retry (1 retry)
    attempts = {"n": 0}

    def _groq_retry(_req: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return httpx.Response(429, json={"error": "rate_limit"})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"ok": true}'}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 4},
            },
        )

    groq_client = httpx.Client(transport=httpx.MockTransport(_groq_retry))
    gemini_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                json={
                    "candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}],
                    "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 3},
                },
            )
        )
    )
    ollama_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                json={
                    "message": {"content": '{"ok": true}'},
                    "prompt_eval_count": 5,
                    "eval_count": 2,
                },
            )
        )
    )
    try:
        groq = GroqProvider(
            settings,
            api_key="gsk_test",  # noqa: S106
            client=groq_client,
            max_retries=1,
            retry_backoff_seconds=0.0,
        )
        gemini = GeminiProvider(
            settings,
            api_key="AQ.test",  # noqa: S106
            client=gemini_client,
            retry_backoff_seconds=0.0,
        )
        ollama = OllamaProvider(settings, client=ollama_client, retry_backoff_seconds=0.0)

        groq.generate_json(
            LLMRequest(
                task_name="plan",
                classification="SANITIZED",
                system_prompt="sys",
                user_prompt="plan",
            )
        )
        assert attempts["n"] == 2
        gemini.generate_json(
            LLMRequest(
                task_name="jd",
                classification="PUBLIC",
                system_prompt="sys",
                user_prompt="jd",
            )
        )
        summary = get_quota_summary(settings)
        assert summary["cloud_requests_used"] == 2
        assert summary["cloud_requests_remaining"] == 0

        # 3rd cloud call fails deterministically on budget without blocking local Ollama!
        with pytest.raises(ProviderQuotaError, match="Daily cloud request budget exhausted"):
            groq.generate_json(
                LLMRequest(
                    task_name="plan2",
                    classification="SANITIZED",
                    system_prompt="sys",
                    user_prompt="plan",
                )
            )
        local_resp = ollama.generate_json(
            LLMRequest(
                task_name="local",
                classification="PRIVATE",
                system_prompt="sys",
                user_prompt="private",
            )
        )
        assert local_resp.provider == "ollama"
    finally:
        groq_client.close()
        gemini_client.close()
        ollama_client.close()


def test_stale_running_discovery_reconciled_and_partial_jobs_kept(tmp_path: Path) -> None:
    settings, engine, factory = _init_workspace(tmp_path)
    try:
        with factory.begin() as session:
            summary = UpsertSummary()
            upsert_normalized_job(
                session,
                NormalizedJob(
                    provider="browser",
                    board_id="board_a",
                    external_id="j1",
                    source_url="https://example.com/jobs/1",
                    canonical_url="https://example.com/jobs/1",
                    company="ExampleCo",
                    title="Backend Intern",
                    jd_text="Python APIs",
                    jd_hash=compute_jd_hash("Python APIs"),
                ),
                summary,
            )
            stale_run = DiscoveryRun(
                source_id="board_a",
                status="running",
                jobs_inserted=1,
                started_at=datetime.now(UTC) - timedelta(hours=2),
            )
            session.add(stale_run)
            session.flush()
            stale_id = stale_run.id

        with factory.begin() as session:
            marked = reconcile_stale_running_runs(session, stale_after_minutes=30)
            assert marked == 1

        # CLI health also reports zero error and keeps DB intact
        assert main(["health"], settings=settings) == 0

        with factory() as session:
            row = session.get(DiscoveryRun, stale_id)
            assert row is not None
            assert row.status == "interrupted"
            assert row.stop_reason == "interrupted_or_stale"
            assert session.scalars(select(Job)).all()
    finally:
        engine.dispose()


def test_repeat_discovery_and_ranking_idempotent(tmp_path: Path) -> None:
    settings, engine, factory = _init_workspace(tmp_path)
    scoring_cfg = load_scoring_config(REPO_ROOT / "config" / "scoring.yaml")
    profile = _sample_profile()
    sources_cfg = SourcesFileConfig(
        sources=[
            SourceConfig(
                id="portal_1",
                name="Portal 1",
                kind="company_portal",
                priority=1,
                start_url="https://careers.example.com/jobs",
                allowed_hosts=["careers.example.com"],
                access_mode="browser",
                access_status="approved",
                enabled=True,
            )
        ]
    )

    def _idempotent_runner(
        *, session_factory, source: SourceConfig, **_kw
    ) -> BrowserDiscoveryReport:
        with session_factory.begin() as session:
            summary = UpsertSummary()
            jd = "Required: Python, PostgreSQL, FastAPI. 0-1 years experience."
            upsert_normalized_job(
                session,
                NormalizedJob(
                    provider="browser",
                    board_id=source.id,
                    external_id="req_77",
                    source_url="https://careers.example.com/jobs/77",
                    canonical_url="https://careers.example.com/jobs/77",
                    company="ExampleCo",
                    title="Backend Engineering Intern",
                    location="Bengaluru",
                    jd_text=jd,
                    jd_hash=compute_jd_hash(jd),
                ),
                summary,
            )
        return BrowserDiscoveryReport(
            run_id=1,
            source_id=source.id,
            status="completed",
            stop_reason="finished",
            jobs_inserted=1,
        )

    calls = {"extract": 0}

    def _fake_extractor(_req: LLMRequest) -> str:
        calls["extract"] += 1
        return StructuredJDExtraction(
            required_skill_groups=[["Python"], ["PostgreSQL"], ["FastAPI"]],
            min_years_experience=0,
            jd_complete=True,
        ).model_dump_json()

    fake_llm = FakeLLMProvider(_fake_extractor, model="gemini-3.5-flash-lite")

    try:
        run_multi_source_discovery(
            settings=settings,
            session_factory=factory,
            sources_cfg=sources_cfg,
            profile=profile,
            provider=fake_llm,
            source_runner=_idempotent_runner,
        )
        run_multi_source_discovery(
            settings=settings,
            session_factory=factory,
            sources_cfg=sources_cfg,
            profile=profile,
            provider=fake_llm,
            source_runner=_idempotent_runner,
        )
        with factory() as session:
            assert len(session.scalars(select(Job)).all()) == 1

        r1 = rank_active_jobs(factory, profile, scoring_cfg, provider=fake_llm)
        r2 = rank_active_jobs(factory, profile, scoring_cfg, provider=fake_llm)
        assert len(r1) == 1 and len(r2) == 1
        assert calls["extract"] == 1
        assert r1[0].cache_hit is False
        assert r2[0].cache_hit is True
    finally:
        engine.dispose()


def test_backup_and_cli_restore_includes_sources_and_scoring(tmp_path: Path, capsys) -> None:
    settings, engine, factory = _init_workspace(tmp_path)
    try:
        assert settings.sources_path is not None
        settings.sources_path.write_text(
            "sources: []\nlimits:\n  per_source_actions: 15\n", encoding="utf-8"
        )
        with factory.begin() as session:
            upsert_normalized_job(
                session,
                NormalizedJob(
                    provider="manual",
                    board_id="manual",
                    source_url="https://example.com/jobs/backup-1",
                    canonical_url="https://example.com/jobs/backup-1",
                    company="BackupCo",
                    title="Backend Intern",
                    jd_text="Python APIs",
                    jd_hash=compute_jd_hash("Python APIs"),
                ),
                UpsertSummary(),
            )
    finally:
        engine.dispose()

    backup_res = create_backup(settings, verify_restore=True)
    assert backup_res.integrity_ok is True
    assert "config/sources.yaml" in backup_res.included_files
    assert "config/scoring.yaml" in backup_res.included_files

    restore_target = tmp_path / "restored"
    rc = main(
        ["restore", str(backup_res.archive_path), "--to", str(restore_target)], settings=settings
    )
    assert rc == 0
    assert "Restore OK:" in capsys.readouterr().out
    assert (restore_target / "config" / "sources.yaml").is_file()
    assert (restore_target / "config" / "scoring.yaml").is_file()
    assert (restore_target / "jobs.db").is_file()


def test_m6_synthetic_evaluation_precision_recall_and_baseline_delta() -> None:
    scoring_cfg = load_scoring_config(REPO_ROOT / "config" / "scoring.yaml")
    fixed_now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    profile = _sample_profile()

    cases: list[LabeledFixtureCase] = [
        LabeledFixtureCase(
            job=JobInput(
                id=1,
                company="Alpha",
                title="Backend Engineering Intern",
                location="Bengaluru",
                jd_text="Required: Python, PostgreSQL, FastAPI. 0-1 years.",
                posted_at=fixed_now - timedelta(days=1),
            ),
            expected_relevant=True,
        ),
        LabeledFixtureCase(
            job=JobInput(
                id=2,
                company="Beta",
                title="Software Engineer Trainee",
                location="Remote",
                remote_type="remote",
                jd_text="Required: Python, PostgreSQL. 0-1 years.",
                posted_at=fixed_now - timedelta(days=2),
            ),
            expected_relevant=True,
        ),
        # Relevant roles with unconventional titles (missed by naive title-only matching!)
        LabeledFixtureCase(
            job=JobInput(
                id=3,
                company="Gamma",
                title="Platform Operations Fellow",
                location="Bengaluru",
                jd_text="Required: Python, FastAPI, PostgreSQL. 0-1 years.",
                posted_at=fixed_now - timedelta(days=1),
            ),
            expected_relevant=True,
        ),
        LabeledFixtureCase(
            job=JobInput(
                id=4,
                company="Delta",
                title="Founding Systems Apprentice",
                location="Bengaluru",
                jd_text="Required: Python, PostgreSQL, FastAPI. 0-1 years.",
                posted_at=fixed_now - timedelta(days=2),
            ),
            expected_relevant=True,
        ),
        LabeledFixtureCase(
            job=JobInput(
                id=5,
                company="Epsilon",
                title="Associate Developer",
                location="Bengaluru",
                jd_text="Required: Python, FastAPI. 0-1 years.",
                posted_at=fixed_now - timedelta(days=1),
            ),
            expected_relevant=True,
        ),
        # Non-relevant / ineligible cases
        LabeledFixtureCase(
            job=JobInput(
                id=6,
                company="SalesCo",
                title="Enterprise Field Sales Lead",
                location="Mumbai",
                jd_text="Outbound sales quota management.",
                posted_at=fixed_now - timedelta(days=1),
            ),
            expected_relevant=False,
        ),
        LabeledFixtureCase(
            job=JobInput(
                id=7,
                company="SeniorCo",
                title="Staff Backend Architect",
                location="Bengaluru",
                jd_text="Required: Python, PostgreSQL, FastAPI. Minimum 6 years experience.",
                posted_at=fixed_now - timedelta(days=1),
            ),
            expected_relevant=False,
        ),
        LabeledFixtureCase(
            job=JobInput(
                id=8,
                company="GradCo",
                title="Backend Graduate Role",
                location="Bengaluru",
                jd_text="Required: Python. Class of 2024 graduates only.",
                posted_at=fixed_now - timedelta(days=1),
            ),
            expected_relevant=False,
        ),
        LabeledFixtureCase(
            job=JobInput(
                id=9,
                company="QACo",
                title="Manual QA Tester",
                location="Bengaluru",
                jd_text="Manual regression testing.",
                posted_at=fixed_now - timedelta(days=1),
            ),
            expected_relevant=False,
        ),
        LabeledFixtureCase(
            job=JobInput(
                id=10,
                company="InfraCo",
                title="Senior Principal Platform Engineer",
                location="Delhi",
                jd_text="Required: Go, Rust. Minimum 8 years experience.",
                posted_at=fixed_now - timedelta(days=20),
            ),
            expected_relevant=False,
        ),
    ]

    report = evaluate_ranking_against_labeled_set(
        cases,
        profile=profile,
        scoring_config=scoring_cfg,
        now=fixed_now,
        top_k=5,
    )
    assert report.fixture_only is True
    assert report.relevant_recall >= 0.90
    assert report.top_k_precision >= 0.80
    assert report.ineligible_leaked_into_top == 0
    assert report.relevant_recall > report.title_only_baseline_recall
