"""Viewport-aware form observation and safe Playwright executor for HITL application (A2)."""

from __future__ import annotations

import uuid
from pathlib import Path

from playwright.sync_api import BrowserContext, Page

from app.application.policy import (
    ApplicationActionProposal,
    FormButtonDescriptor,
    FormFieldDescriptor,
    FormObservation,
    is_final_submission_button,
)
from app.discovery.browser import install_host_policy_route, launch_isolated_context
from app.discovery.policy import PolicyViolationError, strip_tracking_params, validate_browser_url

# Static read-only DOM form inspector; never embeds model or page strings.
_FORM_INSPECT_SCRIPT = """
() => {
  const MAX_TEXT = 6000;
  const vh = window.innerHeight || 720;
  const scrollY = Math.round(window.scrollY || 0);
  const maxY = Math.max(0, (document.documentElement?.scrollHeight || 0) - vh);

  const headings = Array.from(document.querySelectorAll('h1, h2, h3'))
    .map(el => (el.innerText || '').trim())
    .filter(Boolean)
    .slice(0, 12);

  let counter = 0;
  const assignId = (el) => {
    const id = 'af_' + counter++;
    el.setAttribute('data-hitl-app-id', id);
    return id;
  };

  const labelFor = (el) => {
    const id = el.id;
    if (id) {
      try {
        const lbl = document.querySelector(`label[for="${CSS.escape(id)}"]`);
        if (lbl && lbl.innerText) return lbl.innerText.replace(/\\s+/g, ' ').trim();
      } catch (_err) {}
    }
    const parentLabel = el.closest('label');
    if (parentLabel && parentLabel.innerText) {
      return parentLabel.innerText.replace(/\\s+/g, ' ').trim();
    }
    const aria = el.getAttribute('aria-label');
    if (aria) return aria.trim();
    const ariaBy = el.getAttribute('aria-labelledby');
    if (ariaBy) {
      const ref = document.getElementById(ariaBy.split(/\\s+/)[0]);
      if (ref && ref.innerText) return ref.innerText.replace(/\\s+/g, ' ').trim();
    }
    return (el.getAttribute('placeholder') || el.getAttribute('name') || '').trim();
  };

  const isInViewport = (el) => {
    const r = el.getBoundingClientRect();
    return r.bottom >= 0 && r.top <= vh;
  };

  const distFromViewport = (el) => {
    const r = el.getBoundingClientRect();
    if (r.bottom < 0) return Math.abs(r.bottom);
    if (r.top > vh) return r.top - vh;
    return 0;
  };

  const isVisible = (el) => {
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
    return !el.hidden;
  };

  let loginRequired = false;
  const fieldCandidates = [];
  const rawFields = Array.from(document.querySelectorAll('input, textarea, select'));
  for (let idx = 0; idx < rawFields.length; idx++) {
    const el = rawFields[idx];
    if (!isVisible(el)) continue;
    const tag = el.tagName.toLowerCase();
    const fallbackType = tag === 'textarea' ? 'textarea' : tag === 'select' ? 'select' : 'text';
    const type = (el.getAttribute('type') || fallbackType).toLowerCase();
    if (type === 'hidden' || type === 'submit' || type === 'button' || type === 'reset') {
      continue;
    }
    if (type === 'password') {
      loginRequired = true;
      continue;
    }
    let kind = 'other';
    const simpleTypes = ['text', 'email', 'tel', 'url', 'number', 'checkbox', 'radio', 'file'];
    if (tag === 'textarea') kind = 'textarea';
    else if (tag === 'select') kind = 'select';
    else if (simpleTypes.includes(type)) {
      kind = type;
    }

    const label = labelFor(el).slice(0, 300);
    const options = tag === 'select'
      ? Array.from(el.options)
          .map(o => (o.text || o.value || '').trim())
          .filter(Boolean)
          .slice(0, 60)
      : [];
    const hasValue = (type === 'checkbox' || type === 'radio')
      ? Boolean(el.checked)
      : Boolean((el.value || '').trim());

    const lowMeta = (label + ' ' + (el.name || '') + ' ' + (el.id || '')).toLowerCase();
    const legalRe = /i agree|i certify|i attest|terms|privacy|consent|declaration|veteran|eeo/;
    const isConsent = legalRe.test(lowMeta) || lowMeta.includes('disability');

    fieldCandidates.push({
      idx,
      dist: distFromViewport(el),
      payload: {
        element_id: assignId(el),
        kind,
        label,
        name_attr: (el.getAttribute('name') || '').slice(0, 120),
        id_attr: (el.id || '').slice(0, 120),
        placeholder: (el.getAttribute('placeholder') || '').slice(0, 160),
        required: Boolean(el.required || el.getAttribute('aria-required') === 'true'),
        has_value: hasValue,
        in_viewport: isInViewport(el),
        options,
        accept_attr: (el.getAttribute('accept') || '').slice(0, 120),
        is_consent_or_legal: isConsent,
      },
    });
  }

  fieldCandidates.sort((a, b) => (a.dist - b.dist) || (a.idx - b.idx));
  const topFields = fieldCandidates.slice(0, 45).sort((a, b) => a.idx - b.idx).map(x => x.payload);

  const buttonCandidates = [];
  const btnSelector = [
    'button',
    'input[type="submit"]',
    'input[type="button"]',
    'input[type="reset"]',
    'a[role="button"]',
  ].join(', ');
  const rawBtns = Array.from(document.querySelectorAll(btnSelector));
  for (let idx = 0; idx < rawBtns.length; idx++) {
    const el = rawBtns[idx];
    if (!isVisible(el)) continue;
    const tag = el.tagName.toLowerCase();
    const btype = tag === 'a'
      ? 'link'
      : ['button', 'submit', 'reset'].includes((el.getAttribute('type') || 'submit').toLowerCase())
        ? (el.getAttribute('type') || (tag === 'button' ? 'submit' : 'button')).toLowerCase()
        : 'button';
    const text = (el.innerText || el.value || '').replace(/\\s+/g, ' ').trim().slice(0, 160);
    const aria = (el.getAttribute('aria-label') || '').trim().slice(0, 160);
    const nameAttr = (el.getAttribute('name') || '').slice(0, 120);
    const idAttr = (el.id || '').slice(0, 120);
    const testId = (el.getAttribute('data-testid') || '').slice(0, 120);
    const form = el.form || el.closest('form');
    const formAction = el.getAttribute('formaction') || (form ? form.getAttribute('action') : null);

    const combined = (text + ' ' + aria + ' ' + nameAttr + ' ' + idAttr + ' ' + testId)
      .toLowerCase();
    const submitRe = /submit|apply now|send application|complete application|finalize/;
    const hasSubmitSignal = submitRe.test(combined)
      || /confirm\\s*&?\\s*apply|finish application/.test(combined);
    const nextText = (text + ' ' + aria).toLowerCase();
    const hasNextSignal = /next|continue|save\\s*&?\\s*continue|save\\s*&?\\s*next/.test(nextText)
      || nextText.includes('proceed to step');

    buttonCandidates.push({
      idx,
      dist: distFromViewport(el),
      payload: {
        element_id: assignId(el),
        text,
        aria_label: aria,
        button_type: btype,
        name_attr: nameAttr,
        id_attr: idAttr,
        data_testid: testId,
        form_action: formAction ? String(formAction).slice(0, 500) : null,
        in_viewport: isInViewport(el),
        disabled: Boolean(el.disabled),
        has_submit_signal: hasSubmitSignal,
        has_next_signal: hasNextSignal,
      },
    });
  }
  buttonCandidates.sort((a, b) => (a.dist - b.dist) || (a.idx - b.idx));
  const topButtons = buttonCandidates
    .slice(0, 20)
    .sort((a, b) => a.idx - b.idx)
    .map(x => x.payload);

  const clone = document.body ? document.body.cloneNode(true) : null;
  let fullText = '';
  if (clone) {
    for (const bad of clone.querySelectorAll('script, style, noscript, input, textarea, select')) {
      bad.remove();
    }
    fullText = (clone.innerText || '').replace(/\\s+/g, ' ').trim();
  }
  let visibleText = '';
  if (fullText.length <= MAX_TEXT || maxY <= 0) {
    visibleText = fullText.slice(0, MAX_TEXT);
  } else {
    const ratio = Math.min(1, Math.max(0, scrollY / maxY));
    const maxOffset = Math.max(0, fullText.length - MAX_TEXT);
    const start = Math.max(0, Math.round(ratio * maxOffset));
    visibleText = fullText.slice(start, start + MAX_TEXT);
  }

  const pageTextLow = fullText.toLowerCase();
  const stepMatch = pageTextLow.match(/step\\s+(\\d+)\\s+(?:of|\\/)\\s+(\\d+)/i);
  const stepIndicator = stepMatch ? stepMatch[0] : '';
  const wizardIsFinal = Boolean(stepMatch && Number(stepMatch[1]) >= Number(stepMatch[2]));
  const hasExplicitNext = Boolean(
    (stepMatch && Number(stepMatch[1]) < Number(stepMatch[2])) ||
    document.querySelector('[data-next-step="true"]')
  );
  const reviewRe = /review|summary|final step|confirm application|declaration/i;
  const pageHasReviewHeading = headings.some(h => reviewRe.test(h));

  const captchaSel = [
    'iframe[src*="recaptcha"]',
    'iframe[src*="hcaptcha"]',
    'iframe[src*="turnstile"]',
    '.g-recaptcha',
    '.h-captcha',
    '[data-sitekey]',
  ].join(', ');
  const captchaDetected = Boolean(
    document.querySelector(captchaSel) ||
    /verify you are human|complete captcha|i am not a robot/i.test(pageTextLow)
  );
  if (!loginRequired) {
    loginRequired = /sign in to apply|log in to continue|please sign in/i.test(pageTextLow);
  }

  const errSel = '[role="alert"], .error, .field-error, [aria-invalid="true"]';
  const validationErrors = Array.from(document.querySelectorAll(errSel))
    .map(el => {
      const msg = el.innerText || el.getAttribute('aria-errormessage') || '';
      return msg.replace(/\\s+/g, ' ').trim();
    })
    .filter(Boolean)
    .slice(0, 10);

  return {
    title: (document.title || '').trim(),
    headings,
    visible_text: visibleText,
    step_indicator: stepIndicator,
    wizard_is_final_step: wizardIsFinal,
    page_has_review_heading: pageHasReviewHeading,
    has_explicit_next_step: hasExplicitNext,
    captcha_detected: captchaDetected,
    login_required: loginRequired,
    validation_errors: validationErrors,
    fields: topFields,
    buttons: topButtons,
    scroll_y: scrollY,
    scroll_max: Math.round(maxY),
    viewport_height: vh,
  };
}
"""


def launch_application_context(
    pw,
    profile_dir: Path,
    *,
    headless: bool = False,
) -> BrowserContext:
    """Launch dedicated persistent Playwright context for HITL applications (headed by default)."""
    return launch_isolated_context(pw, profile_dir, headless=headless)


def install_application_host_route(
    context: BrowserContext,
    *,
    allowed_hosts: list[str],
    allow_loopback_for_tests: bool = False,
) -> None:
    """Enforce allowed host & non-private IP checks on application navigation/subresources."""
    install_host_policy_route(
        context,
        allowed_hosts=allowed_hosts,
        allow_loopback_for_tests=allow_loopback_for_tests,
    )


def observe_form_bounded(page: Page) -> FormObservation:
    """Capture viewport-aware form fields, rich button attributes, and safety gates."""
    raw = page.evaluate(_FORM_INSPECT_SCRIPT)
    return FormObservation(
        observation_id=f"fobs_{uuid.uuid4().hex[:10]}",
        safe_url=strip_tracking_params(page.url),
        title=str(raw.get("title") or "")[:200],
        headings=[str(h)[:160] for h in raw.get("headings", [])],
        visible_text=str(raw.get("visible_text") or ""),
        step_indicator=str(raw.get("step_indicator") or ""),
        wizard_is_final_step=bool(raw.get("wizard_is_final_step")),
        page_has_review_heading=bool(raw.get("page_has_review_heading")),
        has_explicit_next_step=bool(raw.get("has_explicit_next_step")),
        captcha_detected=bool(raw.get("captcha_detected")),
        login_required=bool(raw.get("login_required")),
        validation_errors=[str(e)[:200] for e in raw.get("validation_errors", [])],
        fields=[FormFieldDescriptor.model_validate(item) for item in raw.get("fields", [])],
        buttons=[FormButtonDescriptor.model_validate(item) for item in raw.get("buttons", [])],
        scroll_y=int(raw.get("scroll_y") or 0),
        scroll_max=max(0, int(raw.get("scroll_max") or 0)),
        viewport_height=max(200, int(raw.get("viewport_height") or 720)),
    )


def execute_application_action(
    page: Page,
    action: ApplicationActionProposal,
    observation: FormObservation,
    *,
    resolved_values: dict[str, str | bool] | None = None,
    resume_upload_path: Path | None = None,
    allowed_hosts: list[str],
    allow_loopback_for_tests: bool = False,
) -> list[str]:
    """Execute one already-validated Playwright form action and re-verify live DOM controls."""
    notes: list[str] = []

    if action.kind in {"observe_form", "pause_for_human", "ready_for_final_review", "abort"}:
        return [action.kind]

    if action.kind == "scroll":
        delta = max(350, observation.viewport_height - 140)
        dy = delta if action.direction == "down" else -delta
        page.evaluate("(offset) => window.scrollBy(0, offset)", dy)
        page.wait_for_timeout(150)
        return [f"scrolled_{action.direction}"]

    if action.kind == "fill_batch":
        values = resolved_values or {}
        fields_by_id = {f.element_id: f for f in observation.fields}
        for item in action.fills:
            field = fields_by_id[item.element_id]
            val = values.get(item.element_id)
            if val is None:
                notes.append(f"skipped_missing_value:{item.element_id}")
                continue
            locator = page.locator(f'[data-hitl-app-id="{item.element_id}"]').first
            if locator.count() == 0:
                raise PolicyViolationError(f"Form field {item.element_id!r} disappeared from DOM")
            locator.scroll_into_view_if_needed(timeout=4000)
            if field.kind in {"text", "email", "tel", "url", "number", "textarea"}:
                locator.fill(str(val), timeout=5000)
                notes.append(f"filled:{item.canonical_key}")
            elif field.kind == "select":
                locator.select_option(label=str(val), timeout=5000)
                notes.append(f"selected:{item.canonical_key}")
            elif field.kind == "checkbox":
                locator.set_checked(bool(val), timeout=5000)
                notes.append(f"checked:{item.canonical_key}")
            elif field.kind == "radio":
                if bool(val):
                    locator.check(timeout=5000)
                    notes.append(f"radio:{item.canonical_key}")
            else:
                raise PolicyViolationError(f"Unsupported input type {field.kind!r} in fill_batch")
        return notes

    if action.kind == "upload_resume":
        if not action.element_id or resume_upload_path is None:
            raise PolicyViolationError("upload_resume requires element_id and verified resume path")
        locator = page.locator(f'[data-hitl-app-id="{action.element_id}"]').first
        if locator.count() == 0:
            raise PolicyViolationError(f"File input {action.element_id!r} no longer exists on page")
        locator.scroll_into_view_if_needed(timeout=4000)
        locator.set_input_files(str(resume_upload_path), timeout=5000)
        return [f"uploaded_resume:{resume_upload_path.name}"]

    if action.kind == "click_next_or_continue":
        if not action.element_id:
            raise PolicyViolationError("click_next_or_continue requires element_id")
        locator = page.locator(f'[data-hitl-app-id="{action.element_id}"]').first
        if locator.count() == 0:
            raise PolicyViolationError(f"Button {action.element_id!r} disappeared before click")

        # Re-read live DOM control attributes right before clicking (TOCTOU anti-submit guard).
        live = locator.evaluate(
            """(el) => {
                const defaultType = el.tagName.toLowerCase() === 'button' ? 'submit' : 'button';
                return {
                    text: (el.innerText || el.value || '').replace(/\\s+/g, ' ').trim(),
                    aria_label: (el.getAttribute('aria-label') || '').trim(),
                    button_type: (el.getAttribute('type') || defaultType).toLowerCase(),
                    name_attr: el.getAttribute('name') || '',
                    id_attr: el.id || '',
                    data_testid: el.getAttribute('data-testid') || '',
                    disabled: Boolean(el.disabled),
                };
            }"""
        )
        refreshed_btn = FormButtonDescriptor(
            element_id=action.element_id,
            text=str(live.get("text") or ""),
            aria_label=str(live.get("aria_label") or ""),
            button_type=(
                live.get("button_type")
                if live.get("button_type") in {"button", "submit", "reset", "link"}
                else "button"
            ),
            name_attr=str(live.get("name_attr") or ""),
            id_attr=str(live.get("id_attr") or ""),
            data_testid=str(live.get("data_testid") or ""),
            disabled=bool(live.get("disabled")),
        )
        if refreshed_btn.disabled:
            raise PolicyViolationError(f"Button {action.element_id!r} became disabled before click")
        blocked, reason = is_final_submission_button(refreshed_btn, observation)
        if blocked:
            raise PolicyViolationError(
                f"Live DOM check blocked click on {action.element_id!r}: {reason}"
            )

        locator.scroll_into_view_if_needed(timeout=4000)
        locator.click(timeout=5000)
        page.wait_for_load_state("domcontentloaded", timeout=10000)
        page.wait_for_timeout(150)
        validate_browser_url(
            page.url,
            allowed_hosts=allowed_hosts,
            allow_loopback_for_tests=allow_loopback_for_tests,
        )
        return [f"next_step:{strip_tracking_params(page.url)}"]

    raise PolicyViolationError(f"Unhandled application action: {action.kind}")
