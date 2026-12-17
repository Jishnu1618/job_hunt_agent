"""Unit and integration tests for M3 multi-source aggregation, manual intake, and queues."""

from __future__ import annotations

import functools
import http.server
import json
import socketserver
import threading
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from sqlalchemy import select

from app.cli import main
from app.db import create_session_factory, create_sqlite_engine
from app.discovery.agent import BrowserDiscoveryReport
from app.discovery.base import compute_jd_hash
from app.discovery.dedup import UpsertSummary, upsert_normalized_job
from app.discovery.intake import (
    attach_job_link,
    intake_bulk_urls,
    intake_hiring_post,
    list_queue_jobs,
    merge_duplicate_jobs,
    split_possible_duplicate,
)
from app.discovery.policy import BrowserActionProposal
from app.discovery.scheduler import (
    compute_category_budgets,
    run_multi_source_discovery,
    select_scheduled_sources,
)
from app.llm import FakeLLMProvider, LLMRequest
from app.models import DiscoveryRun, Job, JobSource, ManualIntakeItem
from app.profile import CandidateProfile
from app.profile.validator import (
    ProfileEducation,
    ProfileIdentity,
    ProfilePreferences,
    ProfileSkill,
)
from app.schemas import DiscoveryLimitsConfig, NormalizedJob, SourceConfig, SourcesFileConfig
from app.settings import AppSettings


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        _ = format, args


@contextmanager
def _serve_dir(root: Path):
    handler = functools.partial(_QuietHandler, directory=str(root))
    with socketserver.TCPServer(("127.0.0.1", 0), handler) as server:
        port = int(server.server_address[1])
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield port
        finally:
            server.shutdown()


def _init_workspace(tmp_path: Path):
    settings = AppSettings(base_dir=tmp_path)
    assert main(["init"], settings=settings) == 0
    assert settings.db_path is not None
    engine = create_sqlite_engine(settings.db_path)
    return settings, engine, create_session_factory(engine)


def _sample_profile() -> CandidateProfile:
    return CandidateProfile(
        schema_version=1,
        profile_version=1,
        identity=ProfileIdentity(name="Candidate One", email="cand@example.com"),
        education=ProfileEducation(degree="B.Tech CS", graduation_year=2027),
        preferences=ProfilePreferences(role_families=["backend"], locations=["Bengaluru"]),
        skills=[ProfileSkill(name="Python", level="ready", evidence=["e1"])],
    )


def test_multi_source_priority_rotation_budgets_and_failure_isolation(tmp_path: Path) -> None:
    site_dir = tmp_path / "sites"
    (site_dir / "portal").mkdir(parents=True)
    (site_dir / "agg1").mkdir(parents=True)
    (site_dir / "agg2").mkdir(parents=True)

    (site_dir / "portal" / "careers.html").write_text(
        "<html><head><title>Acme Careers</title></head><body>"
        "<h1>Acme Engineering Careers</h1>"
        "<a href='/portal/req_101.html'>Systems Intern (Req 101)</a>"
        "</body></html>",
        encoding="utf-8",
    )
    (site_dir / "portal" / "req_101.html").write_text(
        "<html><head><title>Systems Intern</title></head><body>"
        "<h1>Systems Intern</h1>"
        "<p>Official portal full description: Python services, SQLAlchemy, PostgreSQL, testing.</p>"
        "</body></html>",
        encoding="utf-8",
    )
    (site_dir / "agg1" / "jobs.html").write_text(
        "<html><head><title>Board One</title></head><body>"
        "<h1>Board One Feed</h1>"
        "<a href='/agg1/job_a.html'>Data Platform Intern</a>"
        "</body></html>",
        encoding="utf-8",
    )
    (site_dir / "agg1" / "job_a.html").write_text(
        "<html><head><title>Data Platform Intern</title></head><body>"
        "<h1>Data Platform Intern</h1><p>Python ETL pipelines and SQLite analytics.</p>"
        "</body></html>",
        encoding="utf-8",
    )
    (site_dir / "agg2" / "feed.html").write_text(
        "<html><head><title>Board Two</title></head><body>"
        "<h1>Board Two Feed</h1>"
        "<a href='/agg2/role_b.html'>Backend Associate</a>"
        "</body></html>",
        encoding="utf-8",
    )
    (site_dir / "agg2" / "role_b.html").write_text(
        "<html><head><title>Backend Associate</title></head><body>"
        "<h1>Backend Associate</h1><p>FastAPI microservices and REST API design.</p>"
        "</body></html>",
        encoding="utf-8",
    )

    settings, engine, factory = _init_workspace(tmp_path)
    profile = _sample_profile()

    try:
        with factory.begin() as session:
            session.add(
                ManualIntakeItem(
                    input_kind="hiring_post",
                    status="pending",
                    source_url="https://www.linkedin.com/posts/founder-999",
                    raw_text=(
                        "Company: DeltaAI\nRole: Junior ML Engineer\n"
                        "Location: Remote\nReach out directly for interview."
                    ),
                )
            )

        with _serve_dir(site_dir) as port:
            sources_cfg = SourcesFileConfig(
                sources=[
                    SourceConfig(
                        id="agg_one",
                        name="Aggregator One",
                        kind="aggregator",
                        priority=2,
                        start_url=f"http://127.0.0.1:{port}/agg1/jobs.html",
                        allowed_hosts=["127.0.0.1"],
                        access_mode="browser",
                        access_status="approved",
                        enabled=True,
                    ),
                    SourceConfig(
                        id="portal_acme",
                        name="Acme Official Portal",
                        kind="company_portal",
                        priority=1,
                        start_url=f"http://127.0.0.1:{port}/portal/careers.html",
                        allowed_hosts=["127.0.0.1"],
                        access_mode="browser",
                        access_status="approved",
                        enabled=True,
                    ),
                    SourceConfig(
                        id="failing_board",
                        name="Broken Aggregator",
                        kind="aggregator",
                        priority=2,
                        start_url=f"http://127.0.0.1:{port}/missing.html",
                        allowed_hosts=["127.0.0.1"],
                        access_mode="browser",
                        access_status="approved",
                        enabled=True,
                    ),
                    SourceConfig(
                        id="agg_two",
                        name="Aggregator Two",
                        kind="aggregator",
                        priority=2,
                        start_url=f"http://127.0.0.1:{port}/agg2/feed.html",
                        allowed_hosts=["127.0.0.1"],
                        access_mode="browser",
                        access_status="approved",
                        enabled=True,
                    ),
                ],
                limits=DiscoveryLimitsConfig(total_run_seconds=300, total_llm_calls=40),
            )

            cat_budgets = compute_category_budgets(sources_cfg.sources, sources_cfg.limits)
            assert cat_budgets["aggregator"] > cat_budgets["company_portal"]
            assert cat_budgets["aggregator"] + cat_budgets["company_portal"] >= 298

            execution_order: list[str] = []

            def _planner(req: LLMRequest) -> str:
                payload = json.loads(req.user_prompt.split("\nPrevious proposal", 1)[0])
                obs = payload["observation"]
                obs_id = obs["observation_id"]
                url = obs["safe_url"]
                elements = obs["elements"]

                if "careers.html" in url or "jobs.html" in url or "feed.html" in url:
                    target = next(e for e in elements if e["kind"] == "listing_link")
                    return BrowserActionProposal(
                        kind="open_listing",
                        observation_id=obs_id,
                        element_id=target["element_id"],
                        reason="Open job listing detail",
                    ).model_dump_json()

                if "req_101.html" in url and not any(
                    "extracted:" in h for h in payload["recent_history"]
                ):
                    return BrowserActionProposal(
                        kind="extract_jobs",
                        observation_id=obs_id,
                        records=[
                            {
                                "title": "Systems Intern",
                                "company": "Acme Corp",
                                "location": "Bengaluru",
                                "source_url": url,
                                "jd_excerpt": obs["visible_text"],
                                "relevance": "promising",
                            }
                        ],
                        reason="Extract Acme official portal job",
                    ).model_dump_json()

                if "job_a.html" in url and not any(
                    "extracted:" in h for h in payload["recent_history"]
                ):
                    return BrowserActionProposal(
                        kind="extract_jobs",
                        observation_id=obs_id,
                        records=[
                            {
                                "title": "Data Platform Intern",
                                "company": "BoardOne Co",
                                "location": "Remote",
                                "source_url": url,
                                "jd_excerpt": obs["visible_text"],
                                "relevance": "promising",
                            }
                        ],
                        reason="Extract Board 1 job",
                    ).model_dump_json()

                if "role_b.html" in url and not any(
                    "extracted:" in h for h in payload["recent_history"]
                ):
                    return BrowserActionProposal(
                        kind="extract_jobs",
                        observation_id=obs_id,
                        records=[
                            {
                                "title": "Backend Associate",
                                "company": "BoardTwo Co",
                                "location": "Bengaluru",
                                "source_url": url,
                                "jd_excerpt": obs["visible_text"],
                                "relevance": "promising",
                            }
                        ],
                        reason="Extract Board 2 job",
                    ).model_dump_json()

                return BrowserActionProposal(
                    kind="finish",
                    observation_id=obs_id,
                    reason="Done with source",
                ).model_dump_json()

            from app.discovery.agent import run_browser_discovery

            def _isolated_runner(**kwargs) -> BrowserDiscoveryReport:
                src: SourceConfig = kwargs["source"]
                execution_order.append(src.id)
                if src.id == "failing_board":
                    raise RuntimeError("Simulated site outage")
                return run_browser_discovery(**kwargs)

            report = run_multi_source_discovery(
                settings=settings,
                session_factory=factory,
                sources_cfg=sources_cfg,
                profile=profile,
                provider=FakeLLMProvider(_planner),
                allow_loopback_for_tests=True,
                source_runner=_isolated_runner,
            )

            assert report.manual_items_processed == 1
            assert report.sources_attempted == 4
            assert report.sources_succeeded == 3
            assert report.sources_failed == 1
            assert report.total_jobs_inserted == 3
            # P1 company portal always ran before P2 aggregators
            assert execution_order[0] == "portal_acme"

        with factory() as session:
            # Verify manual hiring post + 3 browser jobs all persisted cleanly
            jobs = session.scalars(select(Job)).all()
            assert len(jobs) == 4
            needs_link = [j for j in jobs if j.queue_state == "needs_link"]
            assert len(needs_link) == 1
            assert needs_link[0].company == "DeltaAI"
            assert needs_link[0].post_url == "https://www.linkedin.com/posts/founder-999"
            assert needs_link[0].direct_job_url is None

            # Failed source logged without erasing successful DiscoveryRun rows
            fail_run = session.scalar(
                select(DiscoveryRun).where(DiscoveryRun.source_id == "failing_board")
            )
            assert fail_run is not None
            assert fail_run.status == "failed"

            # Verify rotation across runs: make agg_one newer so agg_two rotates first.
            r_one = session.scalar(select(DiscoveryRun).where(DiscoveryRun.source_id == "agg_one"))
            r_two = session.scalar(select(DiscoveryRun).where(DiscoveryRun.source_id == "agg_two"))
            assert r_one is not None and r_two is not None
            r_one.started_at = datetime.now(UTC) + timedelta(minutes=10)
            r_two.started_at = datetime.now(UTC)
            session.commit()

            rotated = select_scheduled_sources(session, sources_cfg)
            p2_ids = [s.id for s in rotated if s.priority == 2]
            assert p2_ids.index("agg_two") < p2_ids.index("agg_one")
    finally:
        engine.dispose()


def test_cross_source_dedup_prefers_richer_jd_and_preserves_distinct_requisitions(
    tmp_path: Path,
) -> None:
    settings, engine, factory = _init_workspace(tmp_path)
    try:
        with factory.begin() as session:
            summary = UpsertSummary()
            # 1. Official portal imports Req-101 with detailed JD
            long_jd = (
                "Official Company Portal full specification: Python 3.12, FastAPI, PostgreSQL, "
                "SQLAlchemy migrations, integration testing, and distributed systems foundations."
            )
            portal_job = upsert_normalized_job(
                session,
                NormalizedJob(
                    provider="browser",
                    board_id="portal_acme",
                    external_id="req_101",
                    source_url="https://careers.acme.example/jobs/req-101",
                    canonical_url="https://careers.acme.example/jobs/req-101",
                    requisition_id="REQ-101",
                    company="Acme Corp",
                    title="Backend Engineer",
                    location="Bengaluru",
                    jd_text=long_jd,
                    jd_hash=compute_jd_hash(long_jd),
                    source_kind="company_portal",
                ),
                summary,
            )

            # 2. Aggregator finds SAME canonical URL with short snippet -> keeps richer portal JD.
            short_snippet = "Backend Engineer working on Python APIs."
            merged = upsert_normalized_job(
                session,
                NormalizedJob(
                    provider="browser",
                    board_id="agg_one",
                    external_id="agg_55",
                    source_url="https://careers.acme.example/jobs/req-101",
                    canonical_url="https://careers.acme.example/jobs/req-101",
                    company="Acme Corp",
                    title="Backend Engineer",
                    jd_text=short_snippet,
                    jd_hash=compute_jd_hash(short_snippet),
                    source_kind="aggregator",
                ),
                summary,
            )
            assert merged.id == portal_job.id
            assert merged.jd_text == long_jd
            assert summary.attached_sources == 1

            # 3. Same company & title with DIFFERENT requisition_id -> stays separate vacancy.
            req2_jd = "Second team requisition Req-202 for Data Backend Engineer with Python."
            second_req = upsert_normalized_job(
                session,
                NormalizedJob(
                    provider="browser",
                    board_id="portal_acme",
                    external_id="req_202",
                    source_url="https://careers.acme.example/jobs/req-202",
                    canonical_url="https://careers.acme.example/jobs/req-202",
                    requisition_id="REQ-202",
                    company="Acme Corp",
                    title="Backend Engineer",
                    location="Bengaluru",
                    jd_text=req2_jd,
                    jd_hash=compute_jd_hash(req2_jd),
                    source_kind="company_portal",
                ),
                summary,
            )
            assert second_req.id != portal_job.id

            # Verify split_possible_duplicate clears possible_duplicate flag without merging
            assert second_req.possible_duplicate_of_id == portal_job.id
            split_possible_duplicate(session, second_req.id)
            assert second_req.possible_duplicate_of_id is None

            # Verify explicit manual merge transfers sources & archives duplicate cleanly
            dup_candidate = upsert_normalized_job(
                session,
                NormalizedJob(
                    provider="manual",
                    board_id="manual",
                    source_url="https://mirror.example/acme-backend",
                    canonical_url="https://mirror.example/acme-backend",
                    company="Acme Corp",
                    title="Backend Engineer",
                    jd_text=short_snippet,
                    jd_hash=compute_jd_hash(short_snippet),
                ),
                summary,
            )
            kept = merge_duplicate_jobs(
                session, keep_job_id=portal_job.id, duplicate_job_id=dup_candidate.id
            )
            assert kept.id == portal_job.id
            assert not dup_candidate.active
            assert dup_candidate.queue_state == "archived"

            prov_count = session.scalars(
                select(JobSource).where(JobSource.job_id == portal_job.id)
            ).all()
            assert len(prov_count) == 3
    finally:
        engine.dispose()


def test_manual_bulk_urls_source_homepage_and_restricted_preservation(tmp_path: Path) -> None:
    settings, engine, factory = _init_workspace(tmp_path)
    public_dns = lambda _host: ["93.184.216.34"]  # noqa: E731

    def _mock_http(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/jobs/888" in url:
            return httpx.Response(
                200,
                text=(
                    "<html><head><title>Platform Engineer - BetaTech</title></head>"
                    "<body><h1>Platform Engineer</h1>"
                    "<p>Build reliable distributed APIs in Python and SQLite for scale.</p>"
                    "</body></html>"
                ),
            )
        if "/careers" in url:
            return httpx.Response(
                200,
                text=(
                    "<html><head><title>BetaTech Careers</title></head><body>"
                    "<a href='/jobs/1'>Role 1</a><a href='/jobs/2'>Role 2</a>"
                    "<a href='/jobs/3'>Role 3</a><a href='/jobs/4'>Role 4</a>"
                    "</body></html>"
                ),
            )
        if "restricted.example" in url:
            return httpx.Response(403, text="Login required")
        return httpx.Response(404, text="Not found")

    client = httpx.Client(transport=httpx.MockTransport(_mock_http))
    try:
        raw_input = "\n".join(
            [
                "https://betatech.example/jobs/888?utm_source=digest&trk=123",
                "https://betatech.example/careers",
                "https://restricted.example/jobs/999",
                "http://169.254.169.254/latest/meta-data",
            ]
        )
        with factory.begin() as session:
            bulk = intake_bulk_urls(
                session,
                raw_input,
                client=client,
                resolver=public_dns,
            )
            assert bulk.submitted_count == 4
            assert bulk.jobs_created_or_updated == 1
            assert bulk.saved_source_reviews == 1
            assert bulk.restricted_count == 2

            saved_review = session.scalar(
                select(ManualIntakeItem).where(ManualIntakeItem.status == "saved_source_review")
            )
            assert saved_review is not None
            assert saved_review.detected_category == "company_portal"
            assert saved_review.source_url == "https://betatech.example/careers"

            job = session.scalar(select(Job))
            assert job is not None
            assert job.title == "Platform Engineer"
            assert job.direct_job_url == "https://betatech.example/jobs/888"
            assert job.queue_state == "ready"
            assert job.link_verification_state == "verified"
    finally:
        client.close()
        engine.dispose()


def test_hiring_post_missing_link_workflow_and_cli(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        "app.discovery.policy.socket.getaddrinfo",
        lambda *_a, **_kw: [(2, 1, 6, "", ("93.184.216.34", 0))],
    )
    settings, engine, factory = _init_workspace(tmp_path)
    try:
        post_text = (
            "Hiring for Backend Engineering Intern at ExampleLabs!\n"
            "Location: Bengaluru\n"
            "Working on Python, FastAPI, SQLite, and automated data workflows. DM for details."
        )
        assert (
            main(
                [
                    "intake",
                    "post",
                    "--text",
                    post_text,
                    "--post-url",
                    "https://www.linkedin.com/posts/examplelabs-backend-123?utm_source=share",
                ],
                settings=settings,
            )
            == 0
        )
        out1 = capsys.readouterr().out
        assert "queue_state=needs_link" in out1

        assert main(["jobs", "queue", "--state", "needs_link"], settings=settings) == 0
        out2 = capsys.readouterr().out
        assert "ExampleLabs" in out2
        assert "[needs_link]" in out2

        with factory() as session:
            needs_jobs = list_queue_jobs(session, queue_state="needs_link")
            assert len(needs_jobs) == 1
            job_id = needs_jobs[0].id
            assert needs_jobs[0].direct_job_url is None
            assert (
                needs_jobs[0].post_url == "https://www.linkedin.com/posts/examplelabs-backend-123"
            )

        assert (
            main(
                [
                    "jobs",
                    "attach-link",
                    str(job_id),
                    "--url",
                    "https://careers.examplelabs.com/jobs/intern-1?utm_medium=social",
                ],
                settings=settings,
            )
            == 0
        )
        out3 = capsys.readouterr().out
        assert "queue_state=ready" in out3
        assert "utm_medium" not in out3

        with factory() as session:
            ready_jobs = list_queue_jobs(session, queue_state="ready")
            assert len(ready_jobs) == 1
            assert ready_jobs[0].direct_job_url == "https://careers.examplelabs.com/jobs/intern-1"
            assert ready_jobs[0].link_verification_state == "unverified"

        # Verify direct python helper preserves pasted-without-link intake in needs_link
        with factory.begin() as session:
            no_link_res = intake_hiring_post(
                session,
                text="Looking for a Python Intern at SmallCo in Kolkata. Send portfolio directly.",
            )
            assert no_link_res.status == "needs_link"
            assert no_link_res.queue_state == "needs_link"
            attached = attach_job_link(
                session,
                no_link_res.job_id or 0,
                "https://smallco.example/jobs/py-1",
                mark_verified=True,
                resolver=lambda _h: ["93.184.216.34"],
            )
            assert attached.queue_state == "ready"
            assert attached.link_verification_state == "verified"
    finally:
        engine.dispose()
