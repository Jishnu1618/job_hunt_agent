"""Milestone A3 tests: batched PRIVATE field mapping, Q&A bank, and HITL Hard Stops 1 & 2."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from alembic import command
from sqlalchemy import select

from app.application.agent import (
    FieldApprovalDecision,
    approve_attempt_fields,
    confirm_application_submitted,
    prepare_application_attempt,
    run_application_agent,
)
from app.application.qa_bank import upsert_qa_entry
from app.db import create_session_factory, create_sqlite_engine
from app.llm import FakeLLMProvider
from app.models import Application, ApplicationAttempt, ApplicationFieldFill, Job, Resume
from app.profile.validator import (
    CandidateProfile,
    ProfileEducation,
    ProfileIdentity,
    ProfilePreferences,
    ProfileProject,
    ProfileSkill,
)
from app.settings import AppSettings
from tests.unit.test_application_browser import _TestHTTPServer
from tests.unit.test_db_and_migrations import _alembic_config_for


def test_hitl_application_agent_batch_maps_pauses_and_halts_before_submit(tmp_path: Path) -> None:
    settings = AppSettings(
        base_dir=tmp_path,
        enable_local_llm=True,
        enable_form_assistant=True,
    )
    settings.ensure_runtime_directories()
    command.upgrade(_alembic_config_for(settings.db_path), "head")

    resume_pdf = settings.resumes_dir / "backend_v1.pdf"
    resume_pdf.write_bytes(b"%PDF-1.4\nbackend")
    resume_sha = hashlib.sha256(resume_pdf.read_bytes()).hexdigest()

    engine = create_sqlite_engine(settings.db_path)
    try:
        sf = create_session_factory(engine)
        with sf.begin() as session:
            resume = Resume(
                label="backend",
                version="v1",
                sha256=resume_sha,
                local_path="backend_v1.pdf",
                skill_tags_json='["Python", "FastAPI"]',
                active=True,
            )
            session.add(resume)
            session.flush()
            resume_id = resume.id

            job = Job(
                company="FinCore Systems",
                title="Backend Engineering Intern",
                location="Bengaluru",
                jd_text="Build FastAPI REST services with PostgreSQL.",
                jd_hash="j" * 64,
                direct_job_url="https://127.0.0.1/placeholder",
                queue_state="ready",
                link_verification_state="verified",
            )
            session.add(job)
            session.flush()
            job_id = job.id

        upsert_qa_entry(
            sf,
            question_pattern="Are you legally authorized to work?",
            canonical_key="identity.work_authorization",
            answer_text="Yes",
            approved=True,
        )

        step1 = """
        <html><body>
          <h1>Personal Details &amp; Questions</h1>
          <p>Step 1 of 2</p>
          <form>
            <label for="full_name">Full Name</label>
            <input id="full_name" name="full_name" type="text" required />
            <label for="email">Email Address</label>
            <input id="email" name="email" type="email" required />
            <label for="work_auth">Are you legally authorized to work?</label>
            <input id="work_auth" name="work_auth" type="text" />
            <label for="why_fit">Why are you a strong fit for our backend team?</label>
            <textarea id="why_fit" name="why_fit" required></textarea>
            <label for="resume_up">Upload Resume</label>
            <input id="resume_up" name="resume_up" type="file" accept=".pdf" />
            <button id="next_btn" type="button" onclick="window.location='/review'">
              Save &amp; Continue
            </button>
          </form>
        </body></html>
        """
        review_page = """
        <html><body>
          <h1>Review &amp; Submit Application</h1>
          <p>Step 2 of 2</p>
          <form>
            <button id="submit_btn" type="submit">Submit Application</button>
          </form>
        </body></html>
        """

        profile = CandidateProfile(
            schema_version=1,
            profile_version=1,
            identity=ProfileIdentity(
                name="Example Candidate",
                email="candidate@example.invalid",
                work_authorization="Yes",
            ),
            education=ProfileEducation(degree="B.Tech", graduation_year=2027),
            preferences=ProfilePreferences(role_families=["backend"]),
            skills=[ProfileSkill(name="FastAPI", level="ready", evidence=["proj1"])],
            projects=[
                ProfileProject(
                    id="proj1",
                    title="Order API",
                    skills=["Python", "FastAPI"],
                    summary="Built FastAPI REST service.",
                )
            ],
        )

        with _TestHTTPServer({"/apply": step1, "/review": review_page}) as srv:
            target_url = f"http://127.0.0.1:{srv.port}/apply"
            with sf.begin() as session:
                job_row = session.get(Job, job_id)
                assert job_row is not None
                job_row.direct_job_url = target_url

            # Hard Stop 1: owner explicitly prepares attempt.
            attempt = prepare_application_attempt(
                sf,
                settings,
                job_id=job_id,
                resume_id=resume_id,
                allow_loopback_for_tests=True,
            )
            assert attempt.status == "approved_to_prepare"

            batch_calls = 0

            def fake_llm(req):
                nonlocal batch_calls
                assert req.classification == "PRIVATE"
                if req.task_name == "batched_application_field_mapping":
                    batch_calls += 1
                    payload = json.loads(req.user_prompt)
                    why_el = next(
                        f["element_id"]
                        for f in payload["unresolved_fields"]
                        if "strong fit" in f["label"].lower()
                    )
                    return json.dumps(
                        {
                            "mappings": [
                                {
                                    "element_id": why_el,
                                    "canonical_key": "screening_question",
                                    "draft_answer": "Built Order API in FastAPI (proj1).",
                                    "evidence_ids": ["proj1", "invented_id"],
                                    "needs_human_review": True,
                                    "reason": "Grounded in proj1",
                                }
                            ]
                        }
                    )

                payload = json.loads(req.user_prompt)
                obs = payload["observation"]
                oid = obs["observation_id"]
                if obs["page_has_review_heading"] or obs["wizard_is_final_step"]:
                    return json.dumps(
                        {
                            "kind": "ready_for_final_review",
                            "observation_id": oid,
                            "reason": "Reached final review page for human submission",
                        }
                    )

                ready_ids = [item["element_id"] for item in payload["ready_approved_fields"]]
                if ready_ids:
                    return json.dumps(
                        {
                            "kind": "fill_batch",
                            "observation_id": oid,
                            "fills": [
                                {"element_id": eid, "canonical_key": "approved"}
                                for eid in ready_ids
                            ],
                            "reason": "Populate verified and owner-approved fields in batch",
                        }
                    )

                if payload["has_verified_resume_ready"]:
                    f_el = next(f["element_id"] for f in obs["fields"] if f["kind"] == "file")
                    return json.dumps(
                        {
                            "kind": "upload_resume",
                            "observation_id": oid,
                            "element_id": f_el,
                            "reason": "Upload selected resume",
                        }
                    )

                n_btn = next(b["element_id"] for b in obs["buttons"] if b["has_next_signal"])
                return json.dumps(
                    {
                        "kind": "click_next_or_continue",
                        "observation_id": oid,
                        "element_id": n_btn,
                        "reason": "Advance to final review page",
                    }
                )

            provider = FakeLLMProvider(fake_llm)

            # Pass 1: maps step 1 fields in ONE batched call and pauses for screening approval.
            report1 = run_application_agent(
                settings=settings,
                session_factory=sf,
                attempt_id=attempt.id,
                profile=profile,
                provider=provider,
                headless=True,
                allow_loopback_for_tests=True,
            )
            assert batch_calls == 1
            assert report1.status == "awaiting_answer_approval"
            assert report1.pending_approval_count == 1

            with sf.begin() as session:
                pending_rows = session.scalars(
                    select(ApplicationFieldFill).where(
                        ApplicationFieldFill.attempt_id == attempt.id,
                        ApplicationFieldFill.approval_status == "pending_human",
                    )
                ).all()
                assert len(pending_rows) == 1
                # Invented evidence ID must be stripped!
                assert json.loads(pending_rows[0].evidence_ids_json) == ["proj1"]
                pending_id = pending_rows[0].id
                # Zero Applications exist before human confirms submission.
                assert session.scalar(select(Application.id)) is None

            # Owner approves edited screening answer.
            approve_attempt_fields(
                sf,
                attempt.id,
                [
                    FieldApprovalDecision(
                        field_fill_id=pending_id,
                        decision="approve",
                        approved_value="I built the Order API using Python and FastAPI.",
                    )
                ],
            )

            # Pass 2: fills approved batch + uploads resume + advances to /review + Hard Stop 2!
            report2 = run_application_agent(
                settings=settings,
                session_factory=sf,
                attempt_id=attempt.id,
                profile=profile,
                provider=provider,
                headless=True,
                allow_loopback_for_tests=True,
            )
            assert report2.status == "ready_for_final_review"
            assert report2.filled_count >= 4

            with sf.begin() as session:
                attempt_row = session.get(ApplicationAttempt, attempt.id)
                assert attempt_row is not None
                assert "/review" in (attempt_row.current_page_url or "")
                assert session.scalar(select(Application.id)) is None

            # Hard Stop 2 completion: human clicks Submit manually and confirms in tool.
            confirmed = confirm_application_submitted(sf, attempt.id, confirmed=True)
            assert confirmed.recruitment_status == "APPLIED"
            assert confirmed.submitted_resume_id == resume_id

            with sf.begin() as session:
                done_attempt = session.get(ApplicationAttempt, attempt.id)
                assert done_attempt is not None
                assert done_attempt.status == "submitted_confirmed"
                assert done_attempt.confirmed_application_id == confirmed.application_id
    finally:
        engine.dispose()
