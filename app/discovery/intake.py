"""Manual URL/text/hiring-post intake and discovery review queue management (M3)."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.discovery.base import (
    DEFAULT_MAX_RESPONSE_BYTES,
    DEFAULT_TIMEOUT_SECONDS,
    USER_AGENT,
    clean_html_to_text,
    compute_jd_hash,
    infer_remote_type,
)
from app.discovery.dedup import UpsertSummary, upsert_normalized_job
from app.discovery.policy import (
    PolicyViolationError,
    strip_tracking_params,
    validate_browser_url,
)
from app.llm import (
    LLMProvider,
    LLMRequest,
    ProviderUnavailableError,
    parse_structured_json,
)
from app.models import Job, JobSource, ManualIntakeItem, utc_now
from app.schemas import NormalizedJob

VALID_QUEUE_STATES = frozenset(
    {"ready", "needs_link", "needs_review", "unscreened", "not_relevant", "archived"}
)
_URL_RE = re.compile(r"https?://[^\s<>()\"']+")
_SINGLE_JOB_PATH_RE = re.compile(
    r"(/jobs?/[0-9A-Za-z_-]{3,}|/positions?/[0-9A-Za-z_-]+|/apply(?:/|$)|job_id=|gh_jid=|requisition)",
    re.I,
)
_LISTING_HUB_PATH_RE = re.compile(
    r"(^/$|^/careers/?$|^/jobs/?$|^/jobs/search/?$|^/search/?$|^/open-positions/?$|^/category/)",
    re.I,
)
_POST_FIELD_RE = {
    "company": re.compile(r"^(?:company|organization|employer)\s*[:\-]\s*(.+)$", re.I | re.M),
    "title": re.compile(r"^(?:role|title|position|hiring)\s*[:\-]\s*(.+)$", re.I | re.M),
    "location": re.compile(r"^(?:location|city|where)\s*[:\-]\s*(.+)$", re.I | re.M),
}
_HIRING_AT_RE = re.compile(
    r"(?i:hiring(?:\s+for)?|looking\s+for)\s+(?:(?i:a|an)\s+)?"
    r"([A-Z][A-Za-z0-9 /&+-]{2,60}?)\s+(?i:at|@)\s+([A-Z][A-Za-z0-9 .&-]{1,60})",
)


class _LLMHiringPostOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company: str | None = None
    title: str | None = None
    location: str | None = None
    direct_job_url: str | None = None
    missing_fields: list[str] = Field(default_factory=list)


@dataclass(slots=True)
class IntakeResult:
    """Outcome for one manual URL, pasted JD, or hiring post import."""

    intake_id: int
    status: str
    detected_category: str
    job_id: int | None = None
    queue_state: str | None = None
    source_url: str | None = None
    note: str = ""


@dataclass(slots=True)
class BulkIntakeReport:
    """Aggregated outcome from bulk manual URL submission."""

    submitted_count: int = 0
    jobs_created_or_updated: int = 0
    saved_source_reviews: int = 0
    restricted_count: int = 0
    items: list[IntakeResult] = field(default_factory=list)


def _manual_synthetic_url(prefix: str, content: str) -> str:
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
    return f"manual://{prefix}/{digest}"


def _extract_urls(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in _URL_RE.findall(text):
        cleaned = strip_tracking_params(match.rstrip(".,;:!?"))
        if cleaned not in seen:
            seen.add(cleaned)
            found.append(cleaned)
    return found


def classify_manual_url(
    url: str,
    *,
    html_title: str = "",
    html_body: str = "",
) -> Literal["single_vacancy", "aggregator_listing", "company_portal", "unknown"]:
    """Distinguish single job pages from aggregator feeds and company career homepages."""
    parsed = urlparse(url)
    path_and_query = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    low_url = url.lower()
    low_title = html_title.lower()

    if _SINGLE_JOB_PATH_RE.search(path_and_query):
        return "single_vacancy"

    if html_body:
        soup = BeautifulSoup(html_body, "html.parser")
        job_links = [
            a
            for a in soup.find_all("a", href=True)
            if "/job" in str(a["href"]).lower() or "job_id=" in str(a["href"]).lower()
        ]
        if len(job_links) >= 3:
            if any(
                kw in low_url or kw in low_title
                for kw in ("board", "aggregator", "search", "jobs", "listings")
            ):
                return "aggregator_listing"
            return "company_portal"

    if _LISTING_HUB_PATH_RE.match(parsed.path or "/") or "careers" in low_title:
        if any(kw in low_url for kw in ("search", "aggregator", "board", "find-jobs")):
            return "aggregator_listing"
        return "company_portal"

    return "single_vacancy"


def _fetch_manual_https_page(
    url: str,
    *,
    allow_loopback_for_tests: bool = False,
    client: httpx.Client | None = None,
    resolver: Callable[[str], list[str]] | None = None,
    max_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> tuple[str, int, str]:
    """Fetch any validated public HTTPS URL with hop-by-hop redirect validation."""
    kwargs: dict[str, object] = {
        "allowed_hosts": [],
        "allow_loopback_for_tests": allow_loopback_for_tests,
    }
    if resolver is not None:
        kwargs["resolver"] = resolver

    current_url = validate_browser_url(url, **kwargs)  # type: ignore[arg-type]
    owns_client = client is None
    active = (
        httpx.Client(
            timeout=timeout_seconds,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT},
        )
        if client is None
        else client
    )
    try:
        for _hop in range(4):
            resp = active.get(current_url, follow_redirects=False)
            if resp.status_code in {301, 302, 303, 307, 308}:
                loc = resp.headers.get("Location")
                if not loc:
                    raise PolicyViolationError("Redirect response missing Location header")
                current_url = validate_browser_url(
                    urljoin(current_url, loc),
                    **kwargs,  # type: ignore[arg-type]
                )
                continue
            body = resp.text[:max_bytes]
            return current_url, resp.status_code, body
        raise PolicyViolationError("Too many redirects while fetching URL")
    finally:
        if owns_client:
            active.close()


def intake_single_url(
    session: Session,
    url: str,
    *,
    company: str | None = None,
    title: str | None = None,
    location: str | None = None,
    allow_loopback_for_tests: bool = False,
    client: httpx.Client | None = None,
    resolver: Callable[[str], list[str]] | None = None,
) -> IntakeResult:
    """Import one manual URL: vacancy -> Job, hub -> source review, blocked -> preserved."""
    safe_url = strip_tracking_params(url.strip())
    try:
        final_url, status_code, html_body = _fetch_manual_https_page(
            safe_url,
            allow_loopback_for_tests=allow_loopback_for_tests,
            client=client,
            resolver=resolver,
        )
    except (PolicyViolationError, httpx.HTTPError) as exc:
        intake = ManualIntakeItem(
            input_kind="single_url",
            detected_category="unknown",
            status="restricted",
            source_url=safe_url,
            note=f"Inaccessible or blocked ({type(exc).__name__}); paste JD text instead.",
            processed_at=utc_now(),
        )
        session.add(intake)
        session.flush()
        return IntakeResult(
            intake_id=intake.id,
            status="restricted",
            detected_category="unknown",
            source_url=safe_url,
            note=intake.note,
        )

    if status_code in {401, 403, 429} or status_code >= 400:
        intake = ManualIntakeItem(
            input_kind="single_url",
            detected_category="unknown",
            status="restricted",
            source_url=final_url,
            note=f"HTTP {status_code} access restricted; URL preserved. Paste JD text to import.",
            processed_at=utc_now(),
        )
        session.add(intake)
        session.flush()
        return IntakeResult(
            intake_id=intake.id,
            status="restricted",
            detected_category="unknown",
            source_url=final_url,
            note=intake.note,
        )

    soup = BeautifulSoup(html_body, "html.parser")
    h1 = soup.find("h1")
    h1_text = h1.get_text(" ", strip=True) if h1 is not None else ""
    doc_title = soup.title.get_text(" ", strip=True) if soup.title is not None else ""
    category = classify_manual_url(final_url, html_title=doc_title or h1_text, html_body=html_body)

    if category in {"aggregator_listing", "company_portal"}:
        intake = ManualIntakeItem(
            input_kind="source_homepage",
            detected_category=category,
            status="saved_source_review",
            source_url=final_url,
            note="Saved listing page for owner review; not auto-enrolled into sources.yaml.",
            processed_at=utc_now(),
        )
        session.add(intake)
        session.flush()
        return IntakeResult(
            intake_id=intake.id,
            status="saved_source_review",
            detected_category=category,
            source_url=final_url,
            note=intake.note,
        )

    jd_text = clean_html_to_text(html_body)
    inferred_title = (title or h1_text or doc_title or "Untitled Role").strip()[:300]
    inferred_company = (company or urlparse(final_url).hostname or "Unknown Employer").strip()[:200]
    thin_jd = len(jd_text.strip()) < 40
    q_state = "needs_review" if thin_jd else "ready"
    missing = ["jd_text"] if thin_jd else []

    normalized = NormalizedJob(
        provider="manual",
        board_id="manual",
        external_id=None,
        source_url=final_url,
        canonical_url=final_url,
        company=inferred_company,
        title=inferred_title,
        location=location.strip() if location else None,
        jd_text=jd_text,
        jd_hash=compute_jd_hash(jd_text or inferred_title),
        observed_at=datetime.now(UTC),
        remote_type=infer_remote_type(location, jd_text),
        source_kind="manual",
        direct_job_url=final_url,
        queue_state=q_state,
        link_verification_state="verified",
        missing_fields=missing,
    )
    summary = UpsertSummary()
    job = upsert_normalized_job(session, normalized, summary)
    intake = ManualIntakeItem(
        input_kind="single_url",
        detected_category="single_vacancy",
        status="processed",
        source_url=final_url,
        job_id=job.id,
        note=f"Imported job #{job.id} ({q_state}).",
        processed_at=utc_now(),
    )
    session.add(intake)
    session.flush()
    return IntakeResult(
        intake_id=intake.id,
        status="processed",
        detected_category="single_vacancy",
        job_id=job.id,
        queue_state=job.queue_state,
        source_url=final_url,
        note=intake.note,
    )


def intake_bulk_urls(
    session: Session,
    raw_urls_text: str,
    *,
    allow_loopback_for_tests: bool = False,
    client: httpx.Client | None = None,
    resolver: Callable[[str], list[str]] | None = None,
) -> BulkIntakeReport:
    """Process multiple owner-supplied URLs cleanly without halting on one failure."""
    urls = _extract_urls(raw_urls_text)
    report = BulkIntakeReport(submitted_count=len(urls))
    for url in urls:
        res = intake_single_url(
            session,
            url,
            allow_loopback_for_tests=allow_loopback_for_tests,
            client=client,
            resolver=resolver,
        )
        report.items.append(res)
        if res.job_id is not None:
            report.jobs_created_or_updated += 1
        elif res.status == "saved_source_review":
            report.saved_source_reviews += 1
        elif res.status == "restricted":
            report.restricted_count += 1
    return report


def _parse_hiring_post_deterministic(text: str, *, post_url: str | None) -> _LLMHiringPostOut:
    cleaned = text.strip()
    company_m = _POST_FIELD_RE["company"].search(cleaned)
    title_m = _POST_FIELD_RE["title"].search(cleaned)
    loc_m = _POST_FIELD_RE["location"].search(cleaned)

    company = company_m.group(1).strip() if company_m else None
    title = title_m.group(1).strip() if title_m else None
    location = loc_m.group(1).strip() if loc_m else None

    if not company or not title:
        at_m = _HIRING_AT_RE.search(cleaned)
        if at_m:
            title = title or at_m.group(1).strip()
            company = company or at_m.group(2).strip(" .,:;")

    extracted_urls = _extract_urls(cleaned)
    norm_post = strip_tracking_params(post_url) if post_url else None
    direct_url: str | None = None
    for candidate in extracted_urls:
        if norm_post and candidate == norm_post:
            continue
        if "linkedin.com/feed" in candidate.lower() or "linkedin.com/posts" in candidate.lower():
            norm_post = norm_post or candidate
            continue
        direct_url = candidate
        break

    missing: list[str] = []
    if not direct_url:
        missing.append("direct_job_url")
    if not company:
        missing.append("company")
    if not title:
        missing.append("title")
    if not location:
        missing.append("location")

    return _LLMHiringPostOut(
        company=company,
        title=title,
        location=location,
        direct_job_url=direct_url,
        missing_fields=missing,
    )


def intake_hiring_post(
    session: Session,
    *,
    text: str,
    post_url: str | None = None,
    company: str | None = None,
    title: str | None = None,
    location: str | None = None,
    provider: LLMProvider | None = None,
    allow_loopback_for_tests: bool = False,
    resolver: Callable[[str], list[str]] | None = None,
) -> IntakeResult:
    """Import a copied hiring post, preserving missing-link opportunities in needs_link."""
    cleaned_text = text.strip()
    if not cleaned_text:
        raise ValueError("Hiring post text must not be empty.")

    parsed = _parse_hiring_post_deterministic(cleaned_text, post_url=post_url)
    if provider is not None and (not parsed.company or not parsed.title):
        try:
            resp = provider.generate_json(
                LLMRequest(
                    task_name="hiring_post_parse",
                    classification="PUBLIC",
                    system_prompt=(
                        "Extract job posting fields from text. Never guess URLs or employer "
                        "names not stated in text. Return JSON matching _LLMHiringPostOut."
                    ),
                    user_prompt=cleaned_text[:6000],
                    max_tokens=512,
                )
            )
            llm_out = parse_structured_json(resp.raw_text, _LLMHiringPostOut)
            parsed.company = parsed.company or llm_out.company
            parsed.title = parsed.title or llm_out.title
            parsed.location = parsed.location or llm_out.location
            if parsed.direct_job_url is None and llm_out.direct_job_url:
                parsed.direct_job_url = llm_out.direct_job_url
        except (ProviderUnavailableError, ValueError):
            pass

    safe_post_url: str | None = None
    if post_url and post_url.strip():
        try:
            kwargs: dict[str, object] = {
                "allowed_hosts": [],
                "allow_loopback_for_tests": allow_loopback_for_tests,
            }
            if resolver is not None:
                kwargs["resolver"] = resolver
            safe_post_url = validate_browser_url(post_url.strip(), **kwargs)  # type: ignore[arg-type]
        except PolicyViolationError:
            safe_post_url = None

    safe_direct_url: str | None = None
    if parsed.direct_job_url:
        try:
            kwargs = {
                "allowed_hosts": [],
                "allow_loopback_for_tests": allow_loopback_for_tests,
            }
            if resolver is not None:
                kwargs["resolver"] = resolver
            safe_direct_url = validate_browser_url(parsed.direct_job_url, **kwargs)  # type: ignore[arg-type]
        except PolicyViolationError:
            safe_direct_url = None

    final_company = (company or parsed.company or "Unknown Employer").strip()[:200]
    final_title = (title or parsed.title or "Partial Hiring Post Role").strip()[:300]
    final_location = (location or parsed.location or "").strip() or None

    missing: list[str] = []
    if not safe_direct_url:
        missing.append("direct_job_url")
    if final_company == "Unknown Employer":
        missing.append("company")
    if final_location is None:
        missing.append("location")

    if safe_direct_url is None:
        queue_state = "needs_link"
        link_state = "missing"
    elif len(cleaned_text) < 40:
        queue_state = "needs_review"
        link_state = "unverified"
    else:
        queue_state = "ready"
        link_state = "unverified"

    source_ref = (
        safe_direct_url or safe_post_url or _manual_synthetic_url("hiring-post", cleaned_text)
    )
    normalized = NormalizedJob(
        provider="manual",
        board_id="hiring_posts",
        external_id=None,
        source_url=source_ref,
        canonical_url=safe_direct_url,
        company=final_company,
        title=final_title,
        location=final_location,
        jd_text=cleaned_text,
        jd_hash=compute_jd_hash(cleaned_text),
        observed_at=datetime.now(UTC),
        remote_type=infer_remote_type(final_location, cleaned_text),
        source_kind="hiring_post",
        post_url=safe_post_url,
        direct_job_url=safe_direct_url,
        queue_state=queue_state,
        link_verification_state=link_state,
        missing_fields=missing,
    )
    summary = UpsertSummary()
    job = upsert_normalized_job(session, normalized, summary)
    intake = ManualIntakeItem(
        input_kind="hiring_post",
        detected_category="hiring_post",
        status="needs_link" if queue_state == "needs_link" else "processed",
        source_url=safe_post_url or safe_direct_url,
        raw_text=cleaned_text[:4000],
        job_id=job.id,
        note=f"Hiring post stored as job #{job.id} ({queue_state}).",
        processed_at=utc_now(),
    )
    session.add(intake)
    session.flush()
    return IntakeResult(
        intake_id=intake.id,
        status=intake.status,
        detected_category="hiring_post",
        job_id=job.id,
        queue_state=job.queue_state,
        source_url=safe_post_url or safe_direct_url,
        note=intake.note,
    )


def intake_pasted_jd(
    session: Session,
    *,
    company: str,
    title: str,
    jd_text: str,
    direct_job_url: str | None = None,
    location: str | None = None,
    allow_loopback_for_tests: bool = False,
    resolver: Callable[[str], list[str]] | None = None,
) -> IntakeResult:
    """Import pasted JD text cleanly without requiring a direct URL upfront."""
    cleaned_jd = jd_text.strip()
    if not cleaned_jd:
        raise ValueError("Pasted JD text must not be empty.")

    safe_direct_url: str | None = None
    if direct_job_url and direct_job_url.strip():
        kwargs: dict[str, object] = {
            "allowed_hosts": [],
            "allow_loopback_for_tests": allow_loopback_for_tests,
        }
        if resolver is not None:
            kwargs["resolver"] = resolver
        safe_direct_url = validate_browser_url(direct_job_url.strip(), **kwargs)  # type: ignore[arg-type]

    missing: list[str] = []
    if not safe_direct_url:
        missing.append("direct_job_url")
    if len(cleaned_jd) < 40:
        missing.append("jd_text")

    queue_state = "needs_link" if not safe_direct_url else ("needs_review" if missing else "ready")
    source_ref = safe_direct_url or _manual_synthetic_url(
        "pasted-jd", f"{company}|{title}|{cleaned_jd}"
    )

    normalized = NormalizedJob(
        provider="manual",
        board_id="manual_paste",
        external_id=None,
        source_url=source_ref,
        canonical_url=safe_direct_url,
        company=company.strip(),
        title=title.strip(),
        location=location.strip() if location else None,
        jd_text=cleaned_jd,
        jd_hash=compute_jd_hash(cleaned_jd),
        observed_at=datetime.now(UTC),
        remote_type=infer_remote_type(location, cleaned_jd),
        source_kind="manual",
        direct_job_url=safe_direct_url,
        queue_state=queue_state,
        link_verification_state="unverified" if safe_direct_url else "missing",
        missing_fields=missing,
    )
    summary = UpsertSummary()
    job = upsert_normalized_job(session, normalized, summary)
    intake = ManualIntakeItem(
        input_kind="pasted_jd",
        detected_category="single_vacancy",
        status="needs_link" if queue_state == "needs_link" else "processed",
        source_url=safe_direct_url,
        raw_text=cleaned_jd[:4000],
        job_id=job.id,
        note=f"Pasted JD imported as job #{job.id} ({queue_state}).",
        processed_at=utc_now(),
    )
    session.add(intake)
    session.flush()
    return IntakeResult(
        intake_id=intake.id,
        status=intake.status,
        detected_category="single_vacancy",
        job_id=job.id,
        queue_state=job.queue_state,
        source_url=safe_direct_url,
        note=intake.note,
    )


def list_queue_jobs(
    session: Session,
    *,
    queue_state: str | None = None,
    limit: int = 50,
) -> list[Job]:
    """List jobs filtered optionally by M3 queue_state."""
    stmt = select(Job).order_by(Job.last_seen_at.desc(), Job.id.desc())
    if queue_state is not None:
        if queue_state not in VALID_QUEUE_STATES:
            raise ValueError(f"Invalid queue_state: {queue_state!r}")
        stmt = stmt.where(Job.queue_state == queue_state)
    if queue_state != "archived":
        stmt = stmt.where(Job.active.is_(True))
    return list(session.scalars(stmt.limit(limit)).all())


def attach_job_link(
    session: Session,
    job_id: int,
    url: str,
    *,
    mark_verified: bool = False,
    allow_loopback_for_tests: bool = False,
    resolver: Callable[[str], list[str]] | None = None,
) -> Job:
    """Attach a validated public HTTPS job link to an incomplete/needs_link vacancy."""
    job = session.get(Job, job_id)
    if job is None:
        raise LookupError(f"Job #{job_id} not found.")

    kwargs: dict[str, object] = {
        "allowed_hosts": [],
        "allow_loopback_for_tests": allow_loopback_for_tests,
    }
    if resolver is not None:
        kwargs["resolver"] = resolver
    safe_url = validate_browser_url(url.strip(), **kwargs)  # type: ignore[arg-type]

    job.direct_job_url = safe_url
    if not job.canonical_url:
        job.canonical_url = safe_url
    job.link_verification_state = "verified" if mark_verified else "unverified"

    try:
        missing = [item for item in json.loads(job.missing_fields_json) if item != "direct_job_url"]
    except ValueError:
        missing = []
    job.missing_fields_json = json.dumps(missing, ensure_ascii=True)
    if job.queue_state in {"needs_link", "needs_review"}:
        job.queue_state = "ready" if len(job.jd_text.strip()) >= 40 else "needs_review"
    session.flush()
    return job


def update_job_metadata(
    session: Session,
    job_id: int,
    *,
    title: str | None = None,
    company: str | None = None,
    location: str | None = None,
    jd_text: str | None = None,
    queue_state: str | None = None,
) -> Job:
    """Edit job metadata and recompute JD hash/readiness state deterministically."""
    job = session.get(Job, job_id)
    if job is None:
        raise LookupError(f"Job #{job_id} not found.")

    if title is not None:
        job.title = title.strip()[:300]
    if company is not None:
        job.company = company.strip()[:200]
    if location is not None:
        job.location = location.strip()[:200] or None
    if jd_text is not None:
        cleaned = jd_text.strip()
        job.jd_text = cleaned
        job.jd_hash = compute_jd_hash(cleaned or job.title)
        if len(cleaned) >= 40 and job.direct_job_url and job.queue_state == "needs_review":
            job.queue_state = "ready"
    if queue_state is not None:
        if queue_state not in VALID_QUEUE_STATES:
            raise ValueError(f"Invalid queue_state: {queue_state!r}")
        job.queue_state = queue_state
        if queue_state == "archived":
            job.active = False
    session.flush()
    return job


def merge_duplicate_jobs(session: Session, *, keep_job_id: int, duplicate_job_id: int) -> Job:
    """Merge provenance from duplicate_job_id onto keep_job_id without losing evidence."""
    if keep_job_id == duplicate_job_id:
        raise ValueError("keep_job_id and duplicate_job_id must be different.")
    keep = session.get(Job, keep_job_id)
    dup = session.get(Job, duplicate_job_id)
    if keep is None or dup is None:
        raise LookupError("Both keep_job_id and duplicate_job_id must exist.")

    session.flush()

    if len(dup.jd_text.strip()) > len(keep.jd_text.strip()):
        keep.jd_text = dup.jd_text
        keep.jd_hash = dup.jd_hash
    if not keep.direct_job_url and dup.direct_job_url:
        keep.direct_job_url = dup.direct_job_url
        if keep.queue_state == "needs_link" and len(keep.jd_text.strip()) >= 40:
            keep.queue_state = "ready"
    if not keep.canonical_url and dup.canonical_url:
        keep.canonical_url = dup.canonical_url
    if not keep.post_url and dup.post_url:
        keep.post_url = dup.post_url
    if not keep.location and dup.location:
        keep.location = dup.location
    if not keep.requisition_id and dup.requisition_id:
        keep.requisition_id = dup.requisition_id

    dup_sources = session.scalars(
        select(JobSource).where(JobSource.job_id == duplicate_job_id)
    ).all()
    for src in dup_sources:
        src.job_id = keep_job_id

    dup.active = False
    dup.queue_state = "archived"
    dup.possible_duplicate_of_id = keep_job_id
    session.flush()
    return keep


def split_possible_duplicate(session: Session, job_id: int) -> Job:
    """Clear possible_duplicate_of_id when two same-title postings are separate vacancies."""
    job = session.get(Job, job_id)
    if job is None:
        raise LookupError(f"Job #{job_id} not found.")
    job.possible_duplicate_of_id = None
    session.flush()
    return job
