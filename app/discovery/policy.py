"""Browser URL/host policy, tracking-parameter stripping, and action proposal validation."""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from pydantic import BaseModel, ConfigDict, Field

from app.schemas import SourceConfig

_TRACKING_QUERY_PARAMS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
        "ref",
        "trk",
    }
)
_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".invalid", ".arpa")
_URL_IN_QUERY_RE = re.compile(r"https?://|://", re.I)

ActionKind = Literal[
    "observe",
    "search",
    "select_filter",
    "open_listing",
    "scroll",
    "next_page",
    "back",
    "expand_description",
    "extract_jobs",
    "finish",
    "needs_human",
]


class PolicyViolationError(ValueError):
    """Raised when a URL, host, or LLM browser action violates safety policy."""


class ObservedElement(BaseModel):
    """Sanitized interactive element descriptor bound to one ephemeral snapshot ID."""

    model_config = ConfigDict(extra="forbid")

    element_id: str
    role: str
    kind: Literal[
        "search_input",
        "filter_select",
        "listing_link",
        "next_page",
        "expand_button",
        "other",
    ]
    label: str
    href: str | None = None
    options: list[str] = Field(default_factory=list)


class PageObservation(BaseModel):
    """Compact, sanitized page snapshot passed to the LLM discovery planner."""

    model_config = ConfigDict(extra="forbid")

    observation_id: str
    safe_url: str
    title: str
    headings: list[str] = Field(default_factory=list)
    elements: list[ObservedElement] = Field(default_factory=list)
    visible_text: str = ""
    scroll_y: int = 0
    scroll_max: int = 0
    page_type_hint: Literal["listing_feed", "job_detail", "unknown"] = "unknown"


class ExtractedJobObservation(BaseModel):
    """Structured vacancy proposed by the discovery LLM from the current observation."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=300)
    company: str = Field(min_length=1, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    source_url: str | None = None
    external_id: str | None = Field(default=None, max_length=128)
    jd_excerpt: str = Field(default="", max_length=4000)
    evidence_snippets: list[str] = Field(default_factory=list, max_length=10)
    relevance: Literal["promising", "uncertain", "ineligible", "deferred"] = "uncertain"


class BrowserActionProposal(BaseModel):
    """Strict schema returned by the LLM to direct the next bounded Playwright step."""

    model_config = ConfigDict(extra="forbid")

    kind: ActionKind
    observation_id: str = Field(min_length=1, max_length=64)
    element_id: str | None = Field(default=None, max_length=64)
    query: str | None = Field(default=None, max_length=120)
    option_value: str | None = Field(default=None, max_length=120)
    direction: Literal["down", "up"] = "down"
    records: list[ExtractedJobObservation] = Field(default_factory=list, max_length=30)
    reason: str = Field(min_length=1, max_length=300)


class BrowserBudgetTracker(BaseModel):
    """Per-source execution counters enforcing bounded discovery runs."""

    model_config = ConfigDict(extra="forbid")

    max_actions: int = 40
    max_pages: int = 10
    max_detail_reads: int = 25
    max_llm_calls: int = 20
    actions_used: int = 0
    pages_visited: int = 0
    detail_reads: int = 0
    llm_calls_used: int = 0


def strip_tracking_params(url: str) -> str:
    """Remove known marketing/tracking parameters while preserving identity query params."""
    parsed = urlparse(url.strip())
    kept = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_QUERY_PARAMS
    ]
    return urlunparse(parsed._replace(query=urlencode(kept, doseq=True), fragment=""))


def _default_dns_resolver(hostname: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise PolicyViolationError(f"DNS resolution failed for {hostname!r}: {exc}") from exc
    ips = [str(info[4][0]).split("%", 1)[0] for info in infos if info[4]]
    if not ips:
        raise PolicyViolationError(f"No IP addresses resolved for {hostname!r}")
    return ips


def _is_public_ip(raw_ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(raw_ip)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return _is_public_ip(str(addr.ipv4_mapped))
    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def validate_browser_url(
    url: str,
    *,
    allowed_hosts: list[str],
    allow_loopback_for_tests: bool = False,
    resolver: Callable[[str], list[str]] = _default_dns_resolver,
) -> str:
    """Validate URL scheme, credentials, allowed host membership, and non-private IP."""
    cleaned = strip_tracking_params(url)
    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    allowed_schemes = {"https", "http"} if allow_loopback_for_tests else {"https"}
    if scheme not in allowed_schemes:
        raise PolicyViolationError(f"Disallowed URL scheme: {scheme!r}")
    if parsed.username is not None or parsed.password is not None:
        raise PolicyViolationError("URLs containing credentials are forbidden")
    if not parsed.hostname:
        raise PolicyViolationError("URL must include a hostname")

    host = parsed.hostname.strip().lower().rstrip(".")
    normalized_allowed = {h.strip().lower().rstrip(".") for h in allowed_hosts if h.strip()}
    if normalized_allowed and host not in normalized_allowed:
        raise PolicyViolationError(f"Host {host!r} is not in source allowed_hosts")

    is_loopback = host in {"127.0.0.1", "localhost", "::1"}
    if allow_loopback_for_tests and is_loopback:
        return cleaned

    if host == "localhost" or any(host.endswith(suffix) for suffix in _BLOCKED_HOST_SUFFIXES):
        raise PolicyViolationError(f"Blocked internal/reserved hostname: {host!r}")

    try:
        ipaddress.ip_address(host)
        is_literal = True
    except ValueError:
        is_literal = False

    if is_literal:
        if not _is_public_ip(host):
            raise PolicyViolationError(f"Non-public IP forbidden: {host!r}")
        return cleaned

    for ip_str in resolver(host):
        if not _is_public_ip(ip_str):
            raise PolicyViolationError(f"Host {host!r} resolved to non-public IP {ip_str}")
    return cleaned


def validate_action_proposal(
    proposal: BrowserActionProposal,
    *,
    observation: PageObservation,
    source: SourceConfig,
    budget: BrowserBudgetTracker,
    allow_loopback_for_tests: bool = False,
    resolver: Callable[[str], list[str]] = _default_dns_resolver,
) -> BrowserActionProposal:
    """Verify proposal matches current observation snapshot, element roles, hosts, and budget."""
    if proposal.observation_id != observation.observation_id:
        raise PolicyViolationError(
            f"Stale or mismatched observation_id {proposal.observation_id!r} "
            f"(expected {observation.observation_id!r})"
        )

    if proposal.kind in {"finish", "needs_human", "observe", "back"}:
        return proposal

    if budget.actions_used >= budget.max_actions:
        raise PolicyViolationError("Per-source action budget exhausted")

    elements_by_id = {el.element_id: el for el in observation.elements}

    if proposal.kind == "search":
        if not proposal.element_id or proposal.element_id not in elements_by_id:
            raise PolicyViolationError("search requires a valid current element_id")
        el = elements_by_id[proposal.element_id]
        if el.kind != "search_input":
            raise PolicyViolationError(f"Element {el.element_id} is not a search_input")
        q = (proposal.query or "").strip()
        if not q or _URL_IN_QUERY_RE.search(q):
            raise PolicyViolationError("search requires a non-empty, non-URL query string")
        return proposal

    if proposal.kind == "select_filter":
        if not proposal.element_id or proposal.element_id not in elements_by_id:
            raise PolicyViolationError("select_filter requires a valid current element_id")
        el = elements_by_id[proposal.element_id]
        if el.kind != "filter_select":
            raise PolicyViolationError(f"Element {el.element_id} is not a filter_select")
        if not proposal.option_value or (el.options and proposal.option_value not in el.options):
            raise PolicyViolationError("select_filter option_value must match an observed option")
        return proposal

    if proposal.kind == "open_listing":
        if budget.detail_reads >= budget.max_detail_reads:
            raise PolicyViolationError("Per-source detail read budget exhausted")
        if not proposal.element_id or proposal.element_id not in elements_by_id:
            raise PolicyViolationError("open_listing requires a valid current element_id")
        el = elements_by_id[proposal.element_id]
        if not el.href:
            raise PolicyViolationError(f"Element {el.element_id} has no href target")
        resolved = urljoin(observation.safe_url, el.href)
        validate_browser_url(
            resolved,
            allowed_hosts=source.allowed_hosts,
            allow_loopback_for_tests=allow_loopback_for_tests,
            resolver=resolver,
        )
        return proposal

    if proposal.kind == "next_page":
        if budget.pages_visited >= budget.max_pages:
            raise PolicyViolationError("Per-source page budget exhausted")
        if not proposal.element_id or proposal.element_id not in elements_by_id:
            raise PolicyViolationError("next_page requires a valid current element_id")
        el = elements_by_id[proposal.element_id]
        if el.kind != "next_page":
            raise PolicyViolationError(f"Element {el.element_id} is not a next_page control")
        if el.href:
            resolved = urljoin(observation.safe_url, el.href)
            validate_browser_url(
                resolved,
                allowed_hosts=source.allowed_hosts,
                allow_loopback_for_tests=allow_loopback_for_tests,
                resolver=resolver,
            )
        return proposal

    if proposal.kind == "expand_description":
        if not proposal.element_id or proposal.element_id not in elements_by_id:
            raise PolicyViolationError("expand_description requires a valid current element_id")
        el = elements_by_id[proposal.element_id]
        if el.kind != "expand_button":
            raise PolicyViolationError(f"Element {el.element_id} is not an expand_button")
        return proposal

    if proposal.kind == "extract_jobs":
        obs_text_low = observation.visible_text.lower()
        for rec in proposal.records:
            if rec.source_url:
                resolved = urljoin(observation.safe_url, rec.source_url)
                validate_browser_url(
                    resolved,
                    allowed_hosts=source.allowed_hosts,
                    allow_loopback_for_tests=allow_loopback_for_tests,
                    resolver=resolver,
                )
            for snippet in rec.evidence_snippets:
                if snippet.strip() and snippet.strip().lower() not in obs_text_low:
                    raise PolicyViolationError(
                        "Extracted job evidence snippet is not present in current observation"
                    )
        return proposal

    return proposal
