"""Playwright bounded DOM observation and validated read-only action executor."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urljoin, urlparse

from playwright.sync_api import BrowserContext, Page, Route
from playwright.sync_api import Error as PlaywrightError

from app.discovery.policy import (
    BrowserActionProposal,
    ObservedElement,
    PageObservation,
    PolicyViolationError,
    strip_tracking_params,
    validate_browser_url,
)

# Static internal read-only DOM inspection script; never includes model or webpage strings.
_DOM_INSPECT_SCRIPT = """
() => {
  const MAX_TEXT = 6000;
  const vh = window.innerHeight || 720;
  const scrollY = Math.round(window.scrollY || 0);
  const headings = Array.from(document.querySelectorAll('h1, h2, h3'))
    .map(el => (el.innerText || '').trim())
    .filter(Boolean)
    .slice(0, 12);

  const elements = [];
  let counter = 0;

  const assignId = (el) => {
    const id = 'el_' + counter++;
    el.setAttribute('data-hitl-obs-id', id);
    return id;
  };

  const inputSel = 'input[type="search"], input[type="text"], input:not([type])';
  for (const el of document.querySelectorAll(inputSel)) {
    const label =
      el.getAttribute('aria-label') ||
      el.getAttribute('placeholder') ||
      el.getAttribute('name') ||
      'search';
    const role = (el.getAttribute('role') || 'textbox').toLowerCase();
    const hint = (label + ' ' + (el.id || '') + ' ' + (el.className || '')).toLowerCase();
    const isSearch =
      hint.includes('search') ||
      hint.includes('keyword') ||
      hint.includes('query') ||
      el.type === 'search';
    const kind = isSearch ? 'search_input' : 'other';
    elements.push({
      element_id: assignId(el),
      role,
      kind,
      label: label.slice(0, 100),
      href: null,
      options: [],
    });
  }

  for (const el of document.querySelectorAll('select')) {
    const label = el.getAttribute('aria-label') || el.getAttribute('name') || 'filter';
    const options = Array.from(el.options)
      .map(o => (o.value || o.text || '').trim())
      .filter(Boolean)
      .slice(0, 25);
    elements.push({
      element_id: assignId(el),
      role: 'combobox',
      kind: 'filter_select',
      label: label.slice(0, 100),
      href: null,
      options,
    });
  }

  // Viewport-aware selection for links/buttons so scrolling reveals items past the first 60 nodes.
  const actionCandidates = [];
  const allControls = Array.from(document.querySelectorAll('a[href], button'));
  for (let idx = 0; idx < allControls.length; idx++) {
    const el = allControls[idx];
    const rawText = el.innerText || el.getAttribute('aria-label') || '';
    const text = rawText.replace(/\\s+/g, ' ').trim();
    if (!text) continue;
    const rect = el.getBoundingClientRect();
    let dist = 0;
    if (rect.bottom < 0) dist = Math.abs(rect.bottom);
    else if (rect.top > vh) dist = rect.top - vh;
    actionCandidates.push({ el, text, idx, dist });
  }
  actionCandidates.sort((a, b) => (a.dist - b.dist) || (a.idx - b.idx));

  const selected = actionCandidates.slice(0, Math.max(0, 60 - elements.length));
  selected.sort((a, b) => a.idx - b.idx);

  for (const item of selected) {
    const el = item.el;
    const text = item.text;
    const tag = el.tagName.toLowerCase();
    const href = tag === 'a' ? el.getAttribute('href') : null;
    const rel = el.getAttribute('rel') || '';
    const low = (text + ' ' + rel + ' ' + (el.className || '')).toLowerCase();
    let kind = 'other';
    if (low.includes('next') || low.includes('load more') || rel === 'next') {
      kind = 'next_page';
    } else if (
      low.includes('expand') ||
      low.includes('show more') ||
      low.includes('full description')
    ) {
      kind = 'expand_button';
    } else if (href && !href.startsWith('#') && !href.startsWith('javascript:')) {
      kind = 'listing_link';
    }
    elements.push({
      element_id: assignId(el),
      role: tag === 'a' ? 'link' : 'button',
      kind,
      label: text.slice(0, 120),
      href,
      options: [],
    });
  }

  const maxY = Math.max(0, (document.documentElement?.scrollHeight || 0) - vh);
  const clone = document.body ? document.body.cloneNode(true) : null;
  let visibleText = '';
  if (clone) {
    const stripSel = 'script, style, noscript, nav, footer, input, textarea';
    for (const bad of clone.querySelectorAll(stripSel)) {
      bad.remove();
    }
    const fullText = (clone.innerText || '').replace(/\\s+/g, ' ').trim();
    if (fullText.length <= MAX_TEXT || maxY <= 0) {
      visibleText = fullText.slice(0, MAX_TEXT);
    } else {
      const ratio = Math.min(1, Math.max(0, scrollY / maxY));
      const maxOffset = Math.max(0, fullText.length - MAX_TEXT);
      const start = Math.max(0, Math.round(ratio * maxOffset));
      visibleText = fullText.slice(start, start + MAX_TEXT);
    }
  }

  return {
    title: (document.title || '').trim(),
    headings,
    elements,
    visible_text: visibleText,
    scroll_y: scrollY,
    scroll_max: Math.round(maxY),
  };
}
"""


def launch_isolated_context(
    pw,
    profile_dir: Path,
    *,
    headless: bool = True,
) -> BrowserContext:
    """Launch a dedicated isolated Playwright browser context (never personal profile)."""
    profile_dir.mkdir(parents=True, exist_ok=True)
    attempts: list[dict[str, object]] = [
        {"headless": headless},
        {"headless": headless, "channel": "msedge"},
        {"headless": headless, "channel": "chrome"},
    ]
    last_err: Exception | None = None
    for kwargs in attempts:
        try:
            ctx = pw.chromium.launch_persistent_context(
                str(profile_dir),
                accept_downloads=False,
                **kwargs,  # type: ignore[arg-type]
            )
            ctx.on(
                "page",
                lambda new_page, active_ctx=ctx: (
                    new_page.close() if len(active_ctx.pages) > 1 else None
                ),
            )
            return ctx
        except PlaywrightError as exc:
            last_err = exc
    raise RuntimeError(f"Unable to launch Playwright browser context: {last_err}")


def install_host_policy_route(
    context: BrowserContext,
    *,
    allowed_hosts: list[str],
    allow_loopback_for_tests: bool = False,
    resolver: Callable[[str], list[str]] | None = None,
) -> None:
    """Abort any network navigation or subresource outside the approved host policy."""

    def _route_handler(route: Route) -> None:
        req_url = route.request.url
        parsed = urlparse(req_url)
        if parsed.scheme in {"about", "data", "blob"}:
            route.continue_()
            return
        try:
            kwargs: dict[str, object] = {
                "allowed_hosts": allowed_hosts,
                "allow_loopback_for_tests": allow_loopback_for_tests,
            }
            if resolver is not None:
                kwargs["resolver"] = resolver
            validate_browser_url(req_url, **kwargs)  # type: ignore[arg-type]
            route.continue_()
        except PolicyViolationError:
            route.abort("blockedbyclient")

    context.route("**/*", _route_handler)


def observe_bounded(page: Page) -> PageObservation:
    """Capture a bounded, sanitized snapshot with fresh ephemeral element IDs."""
    raw = page.evaluate(_DOM_INSPECT_SCRIPT)
    elements = [ObservedElement.model_validate(item) for item in raw.get("elements", [])]
    safe_url = strip_tracking_params(page.url)
    has_search = any(el.kind == "search_input" for el in elements)
    has_links = sum(1 for el in elements if el.kind == "listing_link") >= 2
    hint: str = "listing_feed" if (has_search or has_links) else "job_detail"

    return PageObservation(
        observation_id=f"obs_{uuid.uuid4().hex[:10]}",
        safe_url=safe_url,
        title=str(raw.get("title") or "")[:200],
        headings=[str(h)[:150] for h in raw.get("headings", [])],
        elements=elements,
        visible_text=str(raw.get("visible_text") or ""),
        scroll_y=int(raw.get("scroll_y") or 0),
        scroll_max=max(0, int(raw.get("scroll_max") or 0)),
        page_type_hint=hint,  # type: ignore[arg-type]
    )


def execute_validated_action(
    page: Page,
    action: BrowserActionProposal,
    observation: PageObservation,
    *,
    allowed_hosts: list[str],
    allow_loopback_for_tests: bool = False,
) -> str:
    """Execute one already-validated read-only Playwright navigation/inspection action."""
    if action.kind == "observe":
        return "observed"

    if action.kind == "back":
        page.go_back(wait_until="domcontentloaded", timeout=10000)
        return "navigated_back"

    if action.kind == "scroll":
        delta = 700 if action.direction == "down" else -700
        page.evaluate("(dy) => window.scrollBy(0, dy)", delta)
        page.wait_for_timeout(150)
        return f"scrolled_{action.direction}"

    if not action.element_id:
        raise PolicyViolationError(f"Action {action.kind} missing element_id")

    locator = page.locator(f'[data-hitl-obs-id="{action.element_id}"]').first
    if locator.count() == 0:
        raise PolicyViolationError(f"Element {action.element_id} no longer exists on page")

    if action.kind == "search":
        locator.fill(action.query or "", timeout=5000)
        locator.press("Enter", timeout=5000)
        page.wait_for_load_state("domcontentloaded", timeout=10000)
        return f"searched:{action.query}"

    if action.kind == "select_filter":
        locator.select_option(action.option_value or "", timeout=5000)
        page.wait_for_load_state("domcontentloaded", timeout=10000)
        return f"filtered:{action.option_value}"

    if action.kind == "expand_description":
        locator.click(timeout=5000)
        page.wait_for_timeout(150)
        return "expanded_description"

    if action.kind in {"open_listing", "next_page"}:
        elements_by_id = {el.element_id: el for el in observation.elements}
        obs_el = elements_by_id.get(action.element_id)
        if obs_el is not None and obs_el.href:
            target = validate_browser_url(
                urljoin(observation.safe_url, obs_el.href),
                allowed_hosts=allowed_hosts,
                allow_loopback_for_tests=allow_loopback_for_tests,
            )
            page.goto(target, wait_until="domcontentloaded", timeout=10000)
        else:
            locator.click(timeout=5000)
            page.wait_for_load_state("domcontentloaded", timeout=10000)
        validate_browser_url(
            page.url,
            allowed_hosts=allowed_hosts,
            allow_loopback_for_tests=allow_loopback_for_tests,
        )
        return f"{action.kind}:{strip_tracking_params(page.url)}"

    return "noop"
