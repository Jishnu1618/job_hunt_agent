"""Security and unit tests for manual URL import and pasted-JD fallback."""

from __future__ import annotations

import httpx
import pytest

from app.discovery.manual import (
    UnsafeUrlError,
    build_pasted_jd_job,
    import_job_from_url,
    validate_public_https_url,
)


def _public_dns(_host: str) -> list[str]:
    return ["93.184.216.34"]


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://boards.greenhouse.io/exampleco/jobs/1",
        "file:///C:/Windows/win.ini",
        "javascript:alert(1)",
        "https://user:pass@boards.greenhouse.io/exampleco/jobs/1",
        "https://127.0.0.1/admin",
        "https://[::1]/admin",
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.5/internal",
        "https://192.168.1.1/router",
        "https://boards.greenhouse.io:8443/exampleco/jobs/1",
        "https://localhost/jobs/1",
    ],
)
def test_rejects_unsafe_schemes_credentials_and_private_ips(bad_url: str) -> None:
    """Verify SSRF, credential-in-URL, non-HTTPS, and private address checks fail closed."""
    with pytest.raises(UnsafeUrlError):
        validate_public_https_url(bad_url, resolver=_public_dns, require_supported_host=False)


def test_rejects_dns_resolving_to_private_or_ipv4_mapped_address() -> None:
    """Verify DNS resolution to loopback, link-local, or IPv4-mapped private IP is blocked."""
    with pytest.raises(UnsafeUrlError, match="non-public"):
        validate_public_https_url(
            "https://boards.greenhouse.io/exampleco/jobs/1",
            resolver=lambda _host: ["127.0.0.1"],
        )

    with pytest.raises(UnsafeUrlError, match="non-public"):
        validate_public_https_url(
            "https://boards.greenhouse.io/exampleco/jobs/1",
            resolver=lambda _host: ["::ffff:10.0.0.1"],
        )


def test_rejects_unsupported_host_for_automated_fetch() -> None:
    """Verify unsupported hosts are rejected for fetching with pasted-JD guidance."""
    with pytest.raises(UnsafeUrlError, match="pasted-JD"):
        validate_public_https_url(
            "https://www.linkedin.com/jobs/view/12345",
            resolver=_public_dns,
            require_supported_host=True,
        )


def test_rejects_redirect_to_private_ip_or_unsupported_host() -> None:
    """Verify every HTTP redirect hop is validated before following."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "boards.greenhouse.io":
            return httpx.Response(
                302,
                headers={"Location": "https://169.254.169.254/latest/meta-data/"},
            )
        raise AssertionError("Should never follow unsafe redirect target")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(UnsafeUrlError):
            import_job_from_url(
                "https://boards.greenhouse.io/exampleco/jobs/1",
                company="Example Co",
                client=client,
                resolver=_public_dns,
            )
    finally:
        client.close()


def test_import_job_from_url_preserves_query_params_and_parses_html() -> None:
    """Verify supported HTTPS URL fetch preserves identity query params and extracts JD text."""
    captured_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_urls.append(str(request.url))
        html_body = (
            "<html><head><title>Backend Intern - Example Co</title></head>"
            "<body><h1>Backend Intern</h1><p>Location: Remote</p>"
            "<p>Use Python and SQLite.</p><script>alert('ignore')</script></body></html>"
        )
        return httpx.Response(200, text=html_body, headers={"Content-Type": "text/html"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        target_url = "https://boards.greenhouse.io/exampleco/jobs/1?gh_jid=999"
        job = import_job_from_url(
            target_url,
            company="Example Co",
            client=client,
            resolver=_public_dns,
        )
    finally:
        client.close()

    assert captured_urls == [target_url]
    assert job.provider == "manual"
    assert job.source_url == target_url
    assert job.canonical_url == target_url
    assert job.title == "Backend Intern"
    assert "Python and SQLite" in job.jd_text
    assert "alert" not in job.jd_text


def test_build_pasted_jd_job_accepts_public_reference_url_and_rejects_unsafe_url() -> None:
    """Verify pasted-JD mode works offline and still rejects unsafe reference URLs."""
    job = build_pasted_jd_job(
        company="Example Co",
        title="Software Engineer Intern",
        jd_text="Build Python services and SQL schemas.",
        location="Kolkata",
        source_url="https://www.linkedin.com/jobs/view/42?trk=foo",
        resolver=_public_dns,
    )
    assert job.provider == "manual"
    assert job.source_url == "https://www.linkedin.com/jobs/view/42?trk=foo"
    assert job.company == "Example Co"
    assert "Python services" in job.jd_text

    with pytest.raises(UnsafeUrlError):
        build_pasted_jd_job(
            company="Example Co",
            title="Software Engineer Intern",
            jd_text="Some JD",
            source_url="http://127.0.0.1/evil",
            resolver=_public_dns,
        )
