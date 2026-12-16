"""Manual job import with strict public HTTPS URL validation and pasted-JD fallback."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from datetime import UTC, datetime
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from app.discovery.base import (
    DEFAULT_MAX_RESPONSE_BYTES,
    DEFAULT_TIMEOUT_SECONDS,
    USER_AGENT,
    clean_html_to_text,
    compute_jd_hash,
    infer_remote_type,
)
from app.schemas import AdapterCapabilities, NormalizedJob

MANUAL_CAPABILITIES = AdapterCapabilities(
    list_board=False,
    search_query=False,
    get_description=True,
)

SUPPORTED_EMPLOYER_HOSTS = frozenset(
    {
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
        "boards-api.greenhouse.io",
        "jobs.lever.co",
        "api.lever.co",
        "jobs.ashbyhq.com",
        "api.ashbyhq.com",
    }
)

_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".invalid", ".arpa")
_MAX_REDIRECTS = 3


class UnsafeUrlError(ValueError):
    """Raised when a URL fails HTTPS, public-network, redirect, or host-policy checks."""


def _default_dns_resolver(hostname: str) -> list[str]:
    """Resolve hostname to IP address strings using system DNS."""
    try:
        infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise UnsafeUrlError(f"Unable to resolve host {hostname!r}: {exc}") from exc

    ips: list[str] = []
    for info in infos:
        addr = info[4][0]
        if isinstance(addr, str):
            ips.append(addr.split("%", 1)[0])
    if not ips:
        raise UnsafeUrlError(f"No IP addresses resolved for host {hostname!r}")
    return ips


def _is_public_ip(raw_ip: str) -> bool:
    """Return True only if raw_ip (and any IPv4-mapped address) is globally routable."""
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


def validate_public_https_url(
    url: str,
    *,
    resolver: Callable[[str], list[str]] = _default_dns_resolver,
    require_supported_host: bool = True,
    allowed_hosts: frozenset[str] = SUPPORTED_EMPLOYER_HOSTS,
) -> str:
    """Validate that a URL is public HTTPS without credentials, private IPs, or blocked hosts."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)

    if parsed.scheme.lower() != "https":
        raise UnsafeUrlError("Only https:// URLs are permitted")
    if parsed.username is not None or parsed.password is not None:
        raise UnsafeUrlError("URLs containing credentials are not allowed")
    if not parsed.hostname:
        raise UnsafeUrlError("URL must include a hostname")

    try:
        port = parsed.port
    except ValueError as exc:
        raise UnsafeUrlError("URL contains an invalid port") from exc
    if port not in (None, 443):
        raise UnsafeUrlError("Only standard HTTPS port 443 is permitted")

    host = parsed.hostname.strip().lower().rstrip(".")
    if host == "localhost" or any(host.endswith(suffix) for suffix in _BLOCKED_HOST_SUFFIXES):
        raise UnsafeUrlError(f"Local or reserved hostname is not allowed: {host}")

    # Check IP literals directly before DNS or allow-list checks.
    try:
        ipaddress.ip_address(host)
        is_ip_literal = True
    except ValueError:
        is_ip_literal = False

    if is_ip_literal:
        if not _is_public_ip(host):
            raise UnsafeUrlError(f"Non-public IP address is not allowed: {host}")
        if require_supported_host:
            raise UnsafeUrlError(
                "Direct IP URLs are not supported for automated fetch; use pasted-JD mode instead"
            )
        return cleaned

    if require_supported_host and host not in allowed_hosts:
        raise UnsafeUrlError(
            f"Unsupported host {host!r} for automated URL fetch; use pasted-JD mode instead"
        )

    resolved_ips = resolver(host)
    for resolved_ip in resolved_ips:
        if not _is_public_ip(resolved_ip):
            raise UnsafeUrlError(f"Host {host!r} resolved to non-public address {resolved_ip}")

    return cleaned


def _extract_html_title_and_text(html_body: str) -> tuple[str | None, str]:
    soup = BeautifulSoup(html_body, "html.parser")
    h1 = soup.find("h1")
    h1_text = h1.get_text(" ", strip=True) if h1 is not None else ""
    doc_title = soup.title.get_text(" ", strip=True) if soup.title is not None else ""
    title = h1_text or doc_title or None
    jd_text = clean_html_to_text(html_body)
    return title, jd_text


def import_job_from_url(
    url: str,
    *,
    company: str,
    title: str | None = None,
    location: str | None = None,
    client: httpx.Client | None = None,
    resolver: Callable[[str], list[str]] = _default_dns_resolver,
    allowed_hosts: frozenset[str] = SUPPORTED_EMPLOYER_HOSTS,
    max_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> NormalizedJob:
    """Fetch a validated supported HTTPS job URL safely, validating every redirect hop."""
    current_url = validate_public_https_url(
        url,
        resolver=resolver,
        require_supported_host=True,
        allowed_hosts=allowed_hosts,
    )

    owns_client = client is None
    active_client = (
        httpx.Client(
            timeout=timeout_seconds,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT},
        )
        if client is None
        else client
    )

    try:
        response: httpx.Response | None = None
        for _hop in range(_MAX_REDIRECTS + 1):
            resp = active_client.get(current_url, follow_redirects=False)
            if resp.status_code in {301, 302, 303, 307, 308}:
                raw_location = resp.headers.get("Location")
                if not raw_location:
                    raise UnsafeUrlError("Redirect response missing Location header")
                next_url = urljoin(current_url, raw_location)
                current_url = validate_public_https_url(
                    next_url,
                    resolver=resolver,
                    require_supported_host=True,
                    allowed_hosts=allowed_hosts,
                )
                continue
            response = resp
            break

        if response is None:
            raise UnsafeUrlError(f"Exceeded maximum redirects ({_MAX_REDIRECTS})")
        if response.status_code != 200:
            raise RuntimeError(f"Manual URL fetch failed with HTTP {response.status_code}")

        raw_bytes = response.content
        if len(raw_bytes) > max_bytes:
            raise RuntimeError(f"Response exceeded maximum allowed bytes ({max_bytes})")

        extracted_title, jd_text = _extract_html_title_and_text(response.text)
        final_title = (title or extracted_title or "Untitled Role").strip()
        final_company = company.strip()
        if not final_company:
            raise ValueError("company must not be empty")

        return NormalizedJob(
            provider="manual",
            board_id="manual",
            external_id=None,
            source_url=current_url,
            canonical_url=current_url,
            company=final_company,
            title=final_title,
            location=location.strip() if location else None,
            jd_text=jd_text,
            jd_hash=compute_jd_hash(jd_text or final_title),
            observed_at=datetime.now(UTC),
            remote_type=infer_remote_type(location, jd_text),
        )
    finally:
        if owns_client:
            active_client.close()


def build_pasted_jd_job(
    *,
    company: str,
    title: str,
    jd_text: str,
    location: str | None = None,
    source_url: str | None = None,
    resolver: Callable[[str], list[str]] = _default_dns_resolver,
) -> NormalizedJob:
    """Create a NormalizedJob from manually pasted JD text without making network requests."""
    cleaned_company = company.strip()
    cleaned_title = title.strip()
    cleaned_jd = jd_text.strip()
    if not cleaned_company or not cleaned_title or not cleaned_jd:
        raise ValueError("company, title, and jd_text are required for pasted-JD import")

    if source_url:
        validated_url = validate_public_https_url(
            source_url,
            resolver=resolver,
            require_supported_host=False,
        )
    else:
        validated_url = f"manual://pasted/{compute_jd_hash(cleaned_company + cleaned_title)[:16]}"

    return NormalizedJob(
        provider="manual",
        board_id="manual",
        external_id=None,
        source_url=validated_url,
        canonical_url=validated_url if source_url else None,
        company=cleaned_company,
        title=cleaned_title,
        location=location.strip() if location else None,
        jd_text=cleaned_jd,
        jd_hash=compute_jd_hash(cleaned_jd),
        observed_at=datetime.now(UTC),
        remote_type=infer_remote_type(location, cleaned_jd),
    )
