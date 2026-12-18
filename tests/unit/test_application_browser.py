"""Milestone A2 tests: viewport observation, form inspector, upload, and anti-submit clicks."""

from __future__ import annotations

import http.server
import threading
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from app.application.browser import (
    execute_application_action,
    install_application_host_route,
    launch_application_context,
    observe_form_bounded,
)
from app.application.policy import (
    ApplicationActionProposal,
    ApplicationBudgetTracker,
    FieldFillDirective,
    validate_application_action,
)
from app.discovery.browser import (
    execute_validated_action,
    install_host_policy_route,
    launch_isolated_context,
    observe_bounded,
)
from app.discovery.policy import (
    BrowserActionProposal,
    BrowserBudgetTracker,
    PolicyViolationError,
    validate_action_proposal,
)
from app.schemas import SourceConfig


class _TestHTTPServer:
    def __init__(self, routes: dict[str, str]) -> None:
        self.routes = routes
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                return

            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]
                body = parent.routes.get(path)
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body.encode("utf-8"))

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> _TestHTTPServer:
        self._thread.start()
        return self

    def __exit__(self, *args: object) -> None:
        self._server.shutdown()
        self._server.server_close()


def test_discovery_viewport_aware_scroll_surfaces_items_past_60(tmp_path: Path) -> None:
    links = "\n".join(
        f'<div style="height: 90px;"><a href="/job/{i}">Role {i} - Python FastAPI</a></div>'
        for i in range(1, 121)
    )
    html = f"<html><body><h1>120 Roles</h1>{links}</body></html>"

    with _TestHTTPServer({"/": html}) as srv:
        url = f"http://127.0.0.1:{srv.port}/"
        src = SourceConfig(
            id="scroll_test",
            name="Scroll Test",
            kind="aggregator",
            priority=1,
            start_url=url,
            allowed_hosts=["127.0.0.1"],
            access_mode="browser",
            access_status="approved",
            enabled=True,
        )
        with sync_playwright() as pw:
            ctx = launch_isolated_context(pw, tmp_path / "disc_prof", headless=True)
            try:
                install_host_policy_route(
                    ctx, allowed_hosts=["127.0.0.1"], allow_loopback_for_tests=True
                )
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.set_viewport_size({"width": 1000, "height": 700})
                page.goto(url, wait_until="domcontentloaded")

                obs_top = observe_bounded(page)
                top_labels = [el.label for el in obs_top.elements]
                assert "Role 1 - Python FastAPI" in top_labels
                assert "Role 115 - Python FastAPI" not in top_labels

                # Scroll deep into the 120-item page.
                page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(150)

                obs_bottom = observe_bounded(page)
                bottom_labels = [el.label for el in obs_bottom.elements]
                assert "Role 115 - Python FastAPI" in bottom_labels
                assert "Role 115" in obs_bottom.visible_text

                # Scroll action via execute_validated_action still works cleanly.
                scroll_up = validate_action_proposal(
                    BrowserActionProposal(
                        kind="scroll",
                        observation_id=obs_bottom.observation_id,
                        direction="up",
                        reason="Scroll up",
                    ),
                    observation=obs_bottom,
                    source=src,
                    budget=BrowserBudgetTracker(),
                    allow_loopback_for_tests=True,
                )
                note = execute_validated_action(
                    page,
                    scroll_up,
                    obs_bottom,
                    allowed_hosts=["127.0.0.1"],
                    allow_loopback_for_tests=True,
                )
                assert note == "scrolled_up"
            finally:
                ctx.close()


def test_form_inspector_fills_uploads_advances_and_blocks_submit_toctou(tmp_path: Path) -> None:
    step1 = """
    <html><body>
      <h1>Candidate Application</h1>
      <p>Step 1 of 3</p>
      <form id="appForm">
        <label for="full_name">Full Name</label>
        <input id="full_name" name="full_name" type="text" required />
        <label for="work_type">Work Mode</label>
        <select id="work_type" name="work_type">
          <option value="">Choose</option>
          <option value="remote">Remote</option>
        </select>
        <label for="resume_file">Resume PDF</label>
        <input id="resume_file" name="resume_file" type="file" accept=".pdf" />
        <button id="nextBtn" type="button" onclick="window.location='/step2'">
          Save &amp; Continue
        </button>
      </form>
    </body></html>
    """
    step2 = """
    <html><body>
      <h1>Review &amp; Confirm Application</h1>
      <p>Step 3 of 3</p>
      <form>
        <label for="agree_terms">I certify all answers are truthful</label>
        <input id="agree_terms" type="checkbox" />
        <button id="sneakyBtn" type="submit">Continue</button>
      </form>
    </body></html>
    """
    resume_file = tmp_path / "backend_v1.pdf"
    resume_file.write_bytes(b"%PDF-1.4\ntest")

    with _TestHTTPServer({"/step1": step1, "/step2": step2}) as srv:
        url1 = f"http://127.0.0.1:{srv.port}/step1"
        with sync_playwright() as pw:
            ctx = launch_application_context(pw, tmp_path / "app_prof", headless=True)
            try:
                install_application_host_route(
                    ctx, allowed_hosts=["127.0.0.1"], allow_loopback_for_tests=True
                )
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(url1, wait_until="domcontentloaded")

                obs1 = observe_form_bounded(page)
                assert obs1.step_indicator.lower() == "step 1 of 3"
                assert obs1.has_explicit_next_step is True
                assert obs1.captcha_detected is False
                assert obs1.login_required is False

                f_name = next(f for f in obs1.fields if f.name_attr == "full_name")
                f_select = next(f for f in obs1.fields if f.name_attr == "work_type")
                f_resume = next(f for f in obs1.fields if f.name_attr == "resume_file")
                btn_next = next(b for b in obs1.buttons if b.id_attr == "nextBtn")

                budget = ApplicationBudgetTracker()
                fill_prop = validate_application_action(
                    ApplicationActionProposal(
                        kind="fill_batch",
                        observation_id=obs1.observation_id,
                        fills=[
                            FieldFillDirective(
                                element_id=f_name.element_id, canonical_key="identity.name"
                            ),
                            FieldFillDirective(
                                element_id=f_select.element_id, canonical_key="preferences.remote"
                            ),
                        ],
                        reason="Fill Step 1 fields",
                    ),
                    observation=obs1,
                    allowed_hosts=["127.0.0.1"],
                    budget=budget,
                    allow_loopback_for_tests=True,
                )
                notes = execute_application_action(
                    page,
                    fill_prop,
                    obs1,
                    resolved_values={
                        f_name.element_id: "Example Candidate",
                        f_select.element_id: "Remote",
                    },
                    allowed_hosts=["127.0.0.1"],
                    allow_loopback_for_tests=True,
                )
                assert "filled:identity.name" in notes
                assert "selected:preferences.remote" in notes
                assert page.locator("#full_name").input_value() == "Example Candidate"

                upload_prop = validate_application_action(
                    ApplicationActionProposal(
                        kind="upload_resume",
                        observation_id=obs1.observation_id,
                        element_id=f_resume.element_id,
                        reason="Upload verified PDF resume",
                    ),
                    observation=obs1,
                    allowed_hosts=["127.0.0.1"],
                    budget=budget,
                    allow_loopback_for_tests=True,
                )
                up_notes = execute_application_action(
                    page,
                    upload_prop,
                    obs1,
                    resume_upload_path=resume_file,
                    allowed_hosts=["127.0.0.1"],
                    allow_loopback_for_tests=True,
                )
                assert up_notes == ["uploaded_resume:backend_v1.pdf"]

                # TOCTOU check: even if obs1 thought nextBtn was safe, if page DOM mutates
                # its text to "Submit Application" before click, live DOM check blocks it!
                page.evaluate(
                    "() => { document.getElementById('nextBtn').innerText = 'Submit Application'; }"
                )
                next_prop = validate_application_action(
                    ApplicationActionProposal(
                        kind="click_next_or_continue",
                        observation_id=obs1.observation_id,
                        element_id=btn_next.element_id,
                        reason="Advance to step 2",
                    ),
                    observation=obs1,
                    allowed_hosts=["127.0.0.1"],
                    budget=budget,
                    allow_loopback_for_tests=True,
                )
                with pytest.raises(PolicyViolationError, match="Live DOM check blocked"):
                    execute_application_action(
                        page,
                        next_prop,
                        obs1,
                        allowed_hosts=["127.0.0.1"],
                        allow_loopback_for_tests=True,
                    )

                # Restore safe button label and advance cleanly to /step2.
                page.evaluate(
                    "() => { document.getElementById('nextBtn').innerText = 'Save & Continue'; }"
                )
                step_notes = execute_application_action(
                    page,
                    next_prop,
                    obs1,
                    allowed_hosts=["127.0.0.1"],
                    allow_loopback_for_tests=True,
                )
                assert any(n.endswith("/step2") for n in step_notes)

                obs2 = observe_form_bounded(page)
                assert obs2.wizard_is_final_step is True
                assert obs2.page_has_review_heading is True
                btn_sneaky = next(b for b in obs2.buttons if b.id_attr == "sneakyBtn")
                with pytest.raises(PolicyViolationError, match="final step|final review"):
                    validate_application_action(
                        ApplicationActionProposal(
                            kind="click_next_or_continue",
                            observation_id=obs2.observation_id,
                            element_id=btn_sneaky.element_id,
                            reason="Should halt for human review",
                        ),
                        observation=obs2,
                        allowed_hosts=["127.0.0.1"],
                        budget=budget,
                        allow_loopback_for_tests=True,
                    )
            finally:
                ctx.close()


def test_form_inspector_detects_login_and_captcha_gates(tmp_path: Path) -> None:
    login_html = """
    <html><body>
      <h1>Sign in to apply</h1>
      <form><input type="email" name="user" /><input type="password" name="pw" /></form>
      <div class="g-recaptcha" data-sitekey="fake"></div>
    </body></html>
    """
    with _TestHTTPServer({"/auth": login_html}) as srv:
        url = f"http://127.0.0.1:{srv.port}/auth"
        with sync_playwright() as pw:
            ctx = launch_application_context(pw, tmp_path / "auth_prof", headless=True)
            try:
                install_application_host_route(
                    ctx, allowed_hosts=["127.0.0.1"], allow_loopback_for_tests=True
                )
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(url, wait_until="domcontentloaded")
                obs = observe_form_bounded(page)
                assert obs.login_required is True
                assert obs.captcha_detected is True
                # Password fields must never be exposed into FormFieldDescriptor list.
                assert not any(f.name_attr == "pw" for f in obs.fields)
            finally:
                ctx.close()
