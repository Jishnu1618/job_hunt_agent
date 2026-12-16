"""M0 feasibility test verifying Playwright against a local 127.0.0.1 HTML fixture."""

from __future__ import annotations

import functools
import http.server
import socketserver
import threading
from pathlib import Path

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        _ = format, args


def _launch_isolated_browser_page(pw, user_data_dir: Path):
    """Launch an isolated Playwright persistent context (Chromium, Edge, or Chrome)."""
    attempts: list[dict[str, object]] = [
        {"headless": True},
        {"headless": True, "channel": "msedge"},
        {"headless": True, "channel": "chrome"},
    ]
    last_error: Exception | None = None
    for kwargs in attempts:
        try:
            return pw.chromium.launch_persistent_context(
                str(user_data_dir),
                accept_downloads=False,
                **kwargs,  # type: ignore[arg-type]
            )
        except PlaywrightError as exc:
            last_error = exc
    pytest.skip(f"No Playwright Chromium/Edge/Chrome binary available: {last_error}")


def test_playwright_reads_local_fixture_in_isolated_profile(tmp_path: Path) -> None:
    """Verify Playwright loads a local 127.0.0.1 HTML fixture with zero personal browser state."""
    site_dir = tmp_path / "site"
    site_dir.mkdir(parents=True)
    (site_dir / "jobs.html").write_text(
        "<!doctype html><html><head><title>Example Jobs</title></head>"
        "<body><h1>Open Positions</h1>"
        "<div class='job-card'><a href='/jobs/42'>Backend Engineering Intern</a></div>"
        "</body></html>",
        encoding="utf-8",
    )

    handler = functools.partial(_QuietHandler, directory=str(site_dir))
    with socketserver.TCPServer(("127.0.0.1", 0), handler) as server:
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as pw:
                context = _launch_isolated_browser_page(pw, tmp_path / "isolated_profile")
                try:
                    page = context.pages[0] if context.pages else context.new_page()
                    page.goto(f"http://127.0.0.1:{port}/jobs.html", wait_until="domcontentloaded")
                    assert page.locator("h1").inner_text() == "Open Positions"
                    link = page.locator(".job-card a")
                    assert link.inner_text() == "Backend Engineering Intern"
                    assert link.get_attribute("href") == "/jobs/42"
                finally:
                    context.close()
        finally:
            server.shutdown()
