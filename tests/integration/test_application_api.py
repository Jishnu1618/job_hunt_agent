"""Milestone A4 integration tests: CSRF-guarded application agent API and CLI flows."""

from __future__ import annotations

import hashlib
import json
import secrets
from pathlib import Path

from alembic import command
from fastapi.testclient import TestClient

from app.api import create_app
from app.cli import main as cli_main
from app.db import create_session_factory, create_sqlite_engine
from app.llm import FakeLLMProvider
from app.models import Application, Job, Resume
from app.settings import AppSettings
from tests.unit.test_application_browser import _TestHTTPServer
from tests.unit.test_db_and_migrations import _alembic_config_for


def _fake_app_llm(req) -> str:
    assert req.classification == "PRIVATE"
    payload = json.loads(req.user_prompt)
    if req.task_name == "batched_application_field_mapping":
        mappings = []
        for f in payload["unresolved_fields"]:
            mappings.append(
                {
                    "element_id": f["element_id"],
                    "canonical_key": "screening_question",
                    "draft_answer": "I have built backend services with FastAPI.",
                    "evidence_ids": [],
                    "needs_human_review": True,
                    "reason": "Requires owner sign-off",
                }
            )
        return json.dumps({"mappings": mappings})

    obs = payload["observation"]
    oid = obs["observation_id"]
    if obs["page_has_review_heading"] or obs["wizard_is_final_step"]:
        return json.dumps(
            {
                "kind": "ready_for_final_review",
                "observation_id": oid,
                "reason": "Reached final review page",
            }
        )
    ready_ids = [item["element_id"] for item in payload["ready_approved_fields"]]
    if ready_ids:
        return json.dumps(
            {
                "kind": "fill_batch",
                "observation_id": oid,
                "fills": [{"element_id": eid, "canonical_key": "approved"} for eid in ready_ids],
                "reason": "Fill verified and approved fields",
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


def test_application_agent_api_end_to_end_and_cli_qa(tmp_path: Path) -> None:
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

    step1 = """
    <html><body>
      <h1>Application Step 1</h1>
      <p>Step 1 of 2</p>
      <form>
        <label for="city">Current Location</label>
        <input id="city" name="city" type="text" required />
        <label for="why">Why this company?</label>
        <textarea id="why" name="why" required></textarea>
        <button id="nextBtn" type="button" onclick="window.location='/review'">Continue</button>
      </form>
    </body></html>
    """
    review = """
    <html><body>
      <h1>Final Review</h1>
      <p>Step 2 of 2</p>
      <form><button id="subBtn" type="submit">Submit Application</button></form>
    </body></html>
    """

    engine = create_sqlite_engine(settings.db_path)
    try:
        sf = create_session_factory(engine)
        with sf.begin() as session:
            r = Resume(
                label="backend",
                version="v1",
                sha256=resume_sha,
                local_path="backend_v1.pdf",
                skill_tags_json='["Python", "FastAPI"]',
                active=True,
            )
            session.add(r)
            session.flush()
            resume_id = r.id

            j = Job(
                company="ScaleUp Labs",
                title="API Engineering Intern",
                location="Bengaluru",
                jd_text="FastAPI + SQL",
                jd_hash="a" * 64,
                direct_job_url="https://127.0.0.1/placeholder",
                queue_state="ready",
                link_verification_state="verified",
            )
            session.add(j)
            session.flush()
            job_id = j.id
    finally:
        engine.dispose()

    with _TestHTTPServer({"/apply": step1, "/review": review}) as srv:
        target_url = f"http://127.0.0.1:{srv.port}/apply"
        eng2 = create_sqlite_engine(settings.db_path)
        try:
            sf2 = create_session_factory(eng2)
            with sf2.begin() as session:
                job_row = session.get(Job, job_id)
                assert job_row is not None
                job_row.direct_job_url = target_url
        finally:
            eng2.dispose()

        # Verify CLI qa add/list and apply list smoke commands cleanly.
        assert (
            cli_main(
                [
                    "qa",
                    "add",
                    "--question",
                    "Notice period",
                    "--answer",
                    "Immediate",
                ],
                settings=settings,
            )
            == 0
        )
        assert cli_main(["qa", "list"], settings=settings) == 0

        tok = secrets.token_hex(8)
        csrf = secrets.token_hex(8)
        app = create_app(
            settings=settings,
            api_token=tok,
            csrf_token=csrf,
            llm_provider_override=FakeLLMProvider(_fake_app_llm),
            sync_application_for_test=True,
            allow_loopback_application_for_tests=True,
        )

        with TestClient(app, base_url="http://127.0.0.1:8000") as client:
            headers = {"Authorization": f"Bearer {tok}", "X-CSRF-Token": csrf}

            # CSRF protection check on new mutation endpoint.
            no_csrf = client.post(
                "/api/applications/attempts",
                headers={"Authorization": f"Bearer {tok}"},
                json={"job_id": job_id, "resume_id": resume_id},
            )
            assert no_csrf.status_code == 403

            # Update extended private form identity locally.
            id_resp = client.patch(
                "/api/profile/identity",
                headers=headers,
                json={"name": "Owner Name", "email": "owner@example.invalid", "city": "Bengaluru"},
            )
            assert id_resp.status_code == 200
            assert id_resp.json()["city"] == "Bengaluru"

            # Manage Q&A bank via API.
            qa_resp = client.post(
                "/api/profile/qa-bank",
                headers=headers,
                json={
                    "question_pattern": "Expected graduation",
                    "answer_text": "2027",
                    "canonical_key": "education.graduation_year",
                },
            )
            assert qa_resp.status_code == 201
            qa_id = qa_resp.json()["id"]
            assert len(client.get("/api/profile/qa-bank", headers=headers).json()) >= 2
            assert (
                client.delete(f"/api/profile/qa-bank/{qa_id}", headers=headers).status_code == 200
            )

            # Hard Stop 1: prepare attempt.
            prep = client.post(
                "/api/applications/attempts",
                headers=headers,
                json={"job_id": job_id, "resume_id": resume_id},
            )
            assert prep.status_code == 201
            attempt_id = prep.json()["id"]
            assert prep.json()["status"] == "approved_to_prepare"

            # Run 1 -> maps Step 1 and pauses at awaiting_answer_approval for textarea.
            run1 = client.post(
                f"/api/applications/attempts/{attempt_id}/run",
                headers=headers,
                json={"headless": True},
            )
            assert run1.status_code == 200
            detail1 = client.get(f"/api/applications/attempts/{attempt_id}", headers=headers).json()
            assert detail1["status"] == "awaiting_answer_approval"
            pending_fields = [
                f for f in detail1["fields"] if f["approval_status"] == "pending_human"
            ]
            assert len(pending_fields) == 1

            # Owner approves screening answer.
            app_resp = client.post(
                f"/api/applications/attempts/{attempt_id}/approve-fields",
                headers=headers,
                json={
                    "decisions": [
                        {
                            "field_fill_id": pending_fields[0]["id"],
                            "decision": "approve",
                            "approved_value": "I love building FastAPI systems.",
                        }
                    ]
                },
            )
            assert app_resp.status_code == 200
            assert app_resp.json()["status"] == "approved_to_prepare"

            # Run 2 -> populates approved batch, clicks Continue -> halts at Hard Stop 2.
            run2 = client.post(
                f"/api/applications/attempts/{attempt_id}/run",
                headers=headers,
                json={"headless": True},
            )
            assert run2.status_code == 200
            detail2 = client.get(f"/api/applications/attempts/{attempt_id}", headers=headers).json()
            assert detail2["status"] == "ready_for_final_review"
            assert "/review" in (detail2["current_page_url"] or "")
            assert client.get("/api/applications", headers=headers).json() == []

            # Hard Stop 2: explicit human confirmation creates Application row.
            conf = client.post(
                f"/api/applications/attempts/{attempt_id}/confirm-submitted",
                headers=headers,
                json={"confirmed": True},
            )
            assert conf.status_code == 200
            assert conf.json()["recruitment_status"] == "APPLIED"
            assert conf.json()["submitted_resume_id"] == resume_id

            apps_list = client.get("/api/applications", headers=headers).json()
            assert len(apps_list) == 1
            assert apps_list[0]["submitted_resume_id"] == resume_id

            # Verify abort lifecycle on a fresh attempt creates zero Applications.
            prep2 = client.post(
                "/api/applications/attempts",
                headers=headers,
                json={"job_id": job_id, "resume_id": resume_id},
            )
            aid2 = prep2.json()["id"]
            ab_resp = client.post(f"/api/applications/attempts/{aid2}/abort", headers=headers)
            assert ab_resp.status_code == 200
            assert ab_resp.json()["status"] == "aborted"

    # Confirm final DB row count is still 1.
    eng3 = create_sqlite_engine(settings.db_path)
    try:
        sf3 = create_session_factory(eng3)
        with sf3() as session:
            assert len(session.query(Application).all()) == 1
    finally:
        eng3.dispose()
