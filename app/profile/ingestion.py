"""Multi-source local and public candidate profile parsers and evidence extractors."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx
from docx import Document
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pypdf import PdfReader

from app.discovery.base import (
    DEFAULT_MAX_RESPONSE_BYTES,
    DEFAULT_TIMEOUT_SECONDS,
    clean_html_to_text,
)
from app.discovery.manual import UnsafeUrlError, validate_public_https_url
from app.llm import LLMProvider, LLMRequest, parse_structured_json

SourceType = Literal[
    "resume",
    "portfolio",
    "transcript",
    "github",
    "project",
    "coursework",
    "preferences",
]
FactType = Literal["skill", "education", "experience", "project", "coursework", "certification"]
EvidenceContext = Literal[
    "professional", "internship", "project", "coursework", "self_study", "unknown"
]

_SKILL_PATTERNS: dict[str, tuple[str, ...]] = {
    "Python": ("python", "python3"),
    "FastAPI": ("fastapi",),
    "Django": ("django",),
    "PostgreSQL": ("postgresql", "postgres", "psql"),
    "SQLite": ("sqlite", "sqlite3"),
    "SQL": ("sql",),
    "Docker": ("docker",),
    "Redis": ("redis",),
    "React": ("react", "reactjs"),
    "TypeScript": ("typescript", "ts"),
    "JavaScript": ("javascript", "js"),
    "Java": ("java",),
    "Git": ("git",),
    "Pytest": ("pytest",),
    "Pydantic": ("pydantic",),
    "SQLAlchemy": ("sqlalchemy",),
    "Playwright": ("playwright",),
    "Machine Learning": ("machine learning", "scikit-learn", "sklearn"),
    "Linux": ("linux",),
}

_GRAD_YEAR_RE = re.compile(
    r"(?:graduation|expected(?:\s+graduation)?|class\s+of|graduating)\D{0,20}(20\d{2})",
    re.I,
)
_DEGREE_RE = re.compile(
    r"\b(B\.?Tech|B\.?E\.?|B\.?Sc\.?|M\.?Tech|M\.?Sc\.?|Bachelor(?:'s)?|Master(?:'s)?)"
    r"(?:\s+in\s+[A-Za-z &]+)?",
    re.I,
)
_EXPERIENCE_LINE_RE = re.compile(
    r"^([A-Za-z0-9 &./-]{3,80}),\s*([A-Za-z0-9 &./-]{2,80})\s*\(([^)]+)\)",
)
_GITHUB_URL_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/?$")

_SKIP_REPO_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
    }
)
_SKIP_REPO_FILENAMES = frozenset({".env", "credentials.json", "token.json", "id_rsa", "id_ed25519"})
_SKIP_REPO_EXTENSIONS = frozenset(
    {".pem", ".key", ".pfx", ".p12", ".exe", ".dll", ".so", ".bin", ".png", ".jpg", ".zip"}
)


@dataclass(slots=True)
class ExtractedSegment:
    """One parsed text block with source-specific locator provenance."""

    locator: str
    text: str


@dataclass(slots=True)
class DocumentParseResult:
    """Structured result of reading a local document, URL, or repository."""

    segments: list[ExtractedSegment]
    content_hash: str
    import_status: Literal["parsed", "needs_manual_extraction"]
    warning: str | None = None


class ProposedEvidenceClaim(BaseModel):
    """Typed candidate fact proposed from a parsed source segment."""

    model_config = ConfigDict(extra="forbid")

    fact_type: FactType
    fact_value: str = Field(min_length=1, max_length=300)
    context: EvidenceContext = "unknown"
    locator: str = Field(min_length=1, max_length=200)
    excerpt: str = Field(default="", max_length=300)
    metadata: dict[str, Any] = Field(default_factory=dict)


class _LLMClaimsEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claims: list[ProposedEvidenceClaim] = Field(default_factory=list, max_length=60)


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def parse_pdf_file(path: Path) -> DocumentParseResult:
    """Extract per-page text from a local PDF and flag scanned/empty PDFs honestly."""
    raw_bytes = path.read_bytes()
    content_hash = _sha256_bytes(raw_bytes)
    reader = PdfReader(io.BytesIO(raw_bytes))

    segments: list[ExtractedSegment] = []
    alnum_chars = 0
    for idx, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            alnum_chars += sum(1 for ch in text if ch.isalnum())
            segments.append(ExtractedSegment(locator=f"page:{idx}", text=text))

    if alnum_chars < 20:
        return DocumentParseResult(
            segments=[],
            content_hash=content_hash,
            import_status="needs_manual_extraction",
            warning="PDF contains little or no selectable text (likely scanned); extract manually.",
        )

    return DocumentParseResult(segments=segments, content_hash=content_hash, import_status="parsed")


def parse_docx_file(path: Path) -> DocumentParseResult:
    """Extract paragraph and table text from a local DOCX file."""
    raw_bytes = path.read_bytes()
    content_hash = _sha256_bytes(raw_bytes)
    doc = Document(io.BytesIO(raw_bytes))

    segments: list[ExtractedSegment] = []
    for idx, para in enumerate(doc.paragraphs, start=1):
        text = para.text.strip()
        if text:
            segments.append(ExtractedSegment(locator=f"paragraph:{idx}", text=text))

    for t_idx, table in enumerate(doc.tables, start=1):
        rows_text: list[str] = []
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                rows_text.append(" | ".join(cells))
        if rows_text:
            segments.append(ExtractedSegment(locator=f"table:{t_idx}", text="\n".join(rows_text)))

    if not segments:
        return DocumentParseResult(
            segments=[],
            content_hash=content_hash,
            import_status="needs_manual_extraction",
            warning="DOCX file contained no readable text.",
        )
    return DocumentParseResult(segments=segments, content_hash=content_hash, import_status="parsed")


def parse_text_or_markdown(path: Path) -> DocumentParseResult:
    """Parse plain text or Markdown into heading-scoped segments."""
    raw_bytes = path.read_bytes()
    content_hash = _sha256_bytes(raw_bytes)
    text = raw_bytes.decode("utf-8", errors="replace")

    segments: list[ExtractedSegment] = []
    current_heading = "body"
    buffer: list[str] = []

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            if buffer:
                segments.append(
                    ExtractedSegment(locator=f"section:{current_heading}", text="\n".join(buffer))
                )
                buffer.clear()
            current_heading = stripped.lstrip("#").strip()[:100] or "section"
        elif (
            stripped.isupper() and 3 <= len(stripped) <= 40 and stripped.replace(" ", "").isalpha()
        ):
            if buffer:
                segments.append(
                    ExtractedSegment(locator=f"section:{current_heading}", text="\n".join(buffer))
                )
                buffer.clear()
            current_heading = stripped.title()
        elif stripped:
            buffer.append(stripped)

    if buffer:
        segments.append(
            ExtractedSegment(locator=f"section:{current_heading}", text="\n".join(buffer))
        )

    if not segments:
        return DocumentParseResult(
            segments=[],
            content_hash=content_hash,
            import_status="needs_manual_extraction",
            warning="Document contained no readable text.",
        )
    return DocumentParseResult(segments=segments, content_hash=content_hash, import_status="parsed")


def parse_transcript_csv(path: Path) -> DocumentParseResult:
    """Parse structured transcript CSV rows with per-row provenance."""
    raw_bytes = path.read_bytes()
    content_hash = _sha256_bytes(raw_bytes)
    text = raw_bytes.decode("utf-8", errors="replace")
    reader = csv.DictReader(io.StringIO(text))

    segments: list[ExtractedSegment] = []
    for idx, row in enumerate(reader, start=1):
        cleaned = {k.strip(): (v or "").strip() for k, v in row.items() if k}
        if not any(cleaned.values()):
            continue
        segments.append(
            ExtractedSegment(
                locator=f"csv_row:{idx}",
                text=json.dumps(cleaned, sort_keys=True),
            )
        )

    if not segments:
        return DocumentParseResult(
            segments=[],
            content_hash=content_hash,
            import_status="needs_manual_extraction",
            warning="Transcript CSV had no data rows.",
        )
    return DocumentParseResult(segments=segments, content_hash=content_hash, import_status="parsed")


def fetch_public_portfolio_url(
    url: str,
    *,
    client: httpx.Client | None = None,
    resolver: Callable[[str], list[str]] | None = None,
) -> DocumentParseResult:
    """Fetch a public HTTPS portfolio page safely without executing scripts."""
    kwargs: dict[str, Any] = {"require_supported_host": False}
    if resolver is not None:
        kwargs["resolver"] = resolver
    safe_url = validate_public_https_url(url, **kwargs)

    owns_client = client is None
    active = (
        httpx.Client(timeout=DEFAULT_TIMEOUT_SECONDS, follow_redirects=False)
        if client is None
        else client
    )
    try:
        resp = active.get(safe_url)
        if resp.status_code != 200 or len(resp.content) > DEFAULT_MAX_RESPONSE_BYTES:
            return DocumentParseResult(
                segments=[],
                content_hash=_sha256_bytes(safe_url.encode("utf-8")),
                import_status="needs_manual_extraction",
                warning=f"Portfolio URL inaccessible (HTTP {resp.status_code}); paste content.",
            )
        cleaned = clean_html_to_text(resp.text)
        content_hash = _sha256_bytes(cleaned.encode("utf-8"))
        if len(cleaned) < 20:
            return DocumentParseResult(
                segments=[],
                content_hash=content_hash,
                import_status="needs_manual_extraction",
                warning="Portfolio URL returned no readable text; paste content manually.",
            )
        return DocumentParseResult(
            segments=[ExtractedSegment(locator=f"url:{safe_url[:160]}", text=cleaned[:20000])],
            content_hash=content_hash,
            import_status="parsed",
        )
    except (httpx.HTTPError, UnsafeUrlError) as exc:
        return DocumentParseResult(
            segments=[],
            content_hash=_sha256_bytes(safe_url.encode("utf-8")),
            import_status="needs_manual_extraction",
            warning=f"Portfolio fetch failed ({type(exc).__name__}); paste content manually.",
        )
    finally:
        if owns_client:
            active.close()


def _is_safe_repo_file(rel_path: Path) -> bool:
    if any(part in _SKIP_REPO_DIRS for part in rel_path.parts):
        return False
    name_low = rel_path.name.lower()
    if name_low in _SKIP_REPO_FILENAMES or name_low.startswith(".env"):
        return False
    if rel_path.suffix.lower() in _SKIP_REPO_EXTENSIONS:
        return False
    return True


def parse_github_local_repo(repo_dir: Path) -> DocumentParseResult:
    """Inspect bounded README/manifest/test metadata in a local Git clone without executing."""
    resolved = repo_dir.resolve()
    if not resolved.is_dir():
        raise FileNotFoundError(f"Local repository directory not found: {resolved}")

    target_files = ["README.md", "README.txt", "pyproject.toml", "package.json", "requirements.txt"]
    segments: list[ExtractedSegment] = []
    hasher = hashlib.sha256()

    for rel_name in target_files:
        candidate = (resolved / rel_name).resolve()
        if not candidate.is_relative_to(resolved) or not candidate.is_file():
            continue
        if not _is_safe_repo_file(Path(rel_name)):
            continue
        raw = candidate.read_bytes()[:16384]
        hasher.update(raw)
        segments.append(
            ExtractedSegment(
                locator=f"repo:{rel_name}",
                text=raw.decode("utf-8", errors="replace"),
            )
        )

    # Count test files safely by path inspection only (never importing or executing tests).
    test_files: list[str] = []
    for path in sorted(resolved.rglob("test_*.py"))[:20]:
        rel = path.relative_to(resolved)
        if _is_safe_repo_file(rel):
            test_files.append(rel.as_posix())
    if test_files:
        summary = f"Detected {len(test_files)} test file(s): {', '.join(test_files[:5])}"
        hasher.update(summary.encode("utf-8"))
        segments.append(ExtractedSegment(locator="repo:tests_summary", text=summary))

    if not segments:
        return DocumentParseResult(
            segments=[],
            content_hash=hasher.hexdigest(),
            import_status="needs_manual_extraction",
            warning="No readable README or manifest files found in repository.",
        )
    return DocumentParseResult(
        segments=segments,
        content_hash=hasher.hexdigest(),
        import_status="parsed",
    )


def fetch_github_public_repo(
    repo_url: str,
    *,
    client: httpx.Client | None = None,
    resolver: Callable[[str], list[str]] | None = None,
) -> DocumentParseResult:
    """Read bounded public GitHub repo metadata and README via GitHub REST API."""
    kwargs: dict[str, Any] = {"require_supported_host": False}
    if resolver is not None:
        kwargs["resolver"] = resolver
    safe_url = validate_public_https_url(repo_url, **kwargs)
    match = _GITHUB_URL_RE.match(safe_url)
    if not match:
        raise ValueError("GitHub URL must match https://github.com/<owner>/<repo>")
    owner, repo = match.group(1), match.group(2)

    owns_client = client is None
    active = (
        httpx.Client(
            timeout=DEFAULT_TIMEOUT_SECONDS,
            follow_redirects=False,
            headers={"Accept": "application/vnd.github+json", "User-Agent": "hitl-job-engine"},
        )
        if client is None
        else client
    )
    segments: list[ExtractedSegment] = []
    hasher = hashlib.sha256()

    try:
        meta_resp = active.get(f"https://api.github.com/repos/{owner}/{repo}")
        if meta_resp.status_code != 200:
            return DocumentParseResult(
                segments=[],
                content_hash=_sha256_bytes(safe_url.encode("utf-8")),
                import_status="needs_manual_extraction",
                warning=f"GitHub API returned HTTP {meta_resp.status_code} for {owner}/{repo}.",
            )
        meta = meta_resp.json()
        meta_summary = json.dumps(
            {
                "name": meta.get("name"),
                "description": meta.get("description"),
                "language": meta.get("language"),
                "topics": meta.get("topics") or [],
            }
        )
        hasher.update(meta_summary.encode("utf-8"))
        segments.append(ExtractedSegment(locator="github:repo_metadata", text=meta_summary))

        readme_resp = active.get(f"https://api.github.com/repos/{owner}/{repo}/readme")
        if readme_resp.status_code == 200:
            readme_json = readme_resp.json()
            encoded = str(readme_json.get("content") or "")
            if encoded:
                decoded = base64.b64decode(encoded).decode("utf-8", errors="replace")[:16384]
                hasher.update(decoded.encode("utf-8"))
                segments.append(ExtractedSegment(locator="github:README.md", text=decoded))

        return DocumentParseResult(
            segments=segments,
            content_hash=hasher.hexdigest(),
            import_status="parsed",
        )
    except (httpx.HTTPError, ValueError) as exc:
        return DocumentParseResult(
            segments=[],
            content_hash=_sha256_bytes(safe_url.encode("utf-8")),
            import_status="needs_manual_extraction",
            warning=f"GitHub public fetch failed ({type(exc).__name__}).",
        )
    finally:
        if owns_client:
            active.close()


def parse_local_source(
    source_type: SourceType,
    path: Path,
) -> DocumentParseResult:
    """Dispatch a local file or repository path to the appropriate safe parser."""
    resolved = path.resolve()
    if source_type == "github":
        return parse_github_local_repo(resolved)

    if not resolved.is_file():
        raise FileNotFoundError(f"Profile source file not found: {resolved}")

    suffix = resolved.suffix.lower()
    if suffix == ".pdf":
        return parse_pdf_file(resolved)
    if suffix == ".docx":
        return parse_docx_file(resolved)
    if suffix == ".csv" and source_type == "transcript":
        return parse_transcript_csv(resolved)
    return parse_text_or_markdown(resolved)


def _infer_context(source_type: SourceType, locator: str, text: str) -> EvidenceContext:
    loc_low = locator.lower()
    if source_type == "transcript" or source_type == "coursework" or "coursework" in loc_low:
        return "coursework"
    if source_type in {"github", "portfolio", "project"} or "project" in loc_low:
        return "project"
    if "intern" in loc_low or ("experience" in loc_low and "intern" in text.lower()):
        return "internship"
    if "experience" in loc_low or "employment" in loc_low:
        return "professional"
    return "unknown"


def _extract_skills_from_text(
    text: str, *, context: EvidenceContext, locator: str
) -> list[ProposedEvidenceClaim]:
    claims: list[ProposedEvidenceClaim] = []
    for canonical, aliases in _SKILL_PATTERNS.items():
        for alias in aliases:
            pat = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(alias)}(?![A-Za-z0-9_])", re.I)
            match = pat.search(text)
            if match:
                start = max(0, match.start() - 40)
                end = min(len(text), match.end() + 60)
                excerpt = re.sub(r"\s+", " ", text[start:end]).strip()
                claims.append(
                    ProposedEvidenceClaim(
                        fact_type="skill",
                        fact_value=canonical,
                        context=context,
                        locator=locator,
                        excerpt=excerpt,
                    )
                )
                break
    return claims


def extract_claims_deterministic(
    source_type: SourceType,
    label: str,
    parse_result: DocumentParseResult,
) -> list[ProposedEvidenceClaim]:
    """Deterministically extract traceable proposed claims from parsed segments."""
    if parse_result.import_status != "parsed":
        return []

    claims: list[ProposedEvidenceClaim] = []
    seen: set[tuple[str, str, str, str]] = set()

    def _add(claim: ProposedEvidenceClaim) -> None:
        key = (claim.fact_type, claim.fact_value.lower(), claim.context, claim.locator)
        if key not in seen:
            seen.add(key)
            claims.append(claim)

    for seg in parse_result.segments:
        context = _infer_context(source_type, seg.locator, seg.text)

        # Structured transcript CSV row handling.
        if seg.locator.startswith("csv_row:"):
            try:
                row_obj = json.loads(seg.text)
                course = str(row_obj.get("course") or row_obj.get("title") or "").strip()
                if course:
                    _add(
                        ProposedEvidenceClaim(
                            fact_type="coursework",
                            fact_value=course,
                            context="coursework",
                            locator=seg.locator,
                            excerpt=seg.text[:220],
                            metadata={k: v for k, v in row_obj.items() if v},
                        )
                    )
            except ValueError:
                pass
            for skill_claim in _extract_skills_from_text(
                seg.text, context="coursework", locator=seg.locator
            ):
                _add(skill_claim)
            continue

        # GitHub metadata/manifest extraction.
        if seg.locator == "github:repo_metadata":
            try:
                meta = json.loads(seg.text)
                if meta.get("name"):
                    _add(
                        ProposedEvidenceClaim(
                            fact_type="project",
                            fact_value=str(meta["name"]),
                            context="project",
                            locator=seg.locator,
                            excerpt=str(meta.get("description") or meta["name"])[:220],
                            metadata={"topics": meta.get("topics") or []},
                        )
                    )
                lang = meta.get("language")
                if lang:
                    _add(
                        ProposedEvidenceClaim(
                            fact_type="skill",
                            fact_value=str(lang),
                            context="project",
                            locator=seg.locator,
                            excerpt=f"Repository primary language: {lang}",
                        )
                    )
            except ValueError:
                pass
            continue

        if source_type == "github" and seg.locator.endswith("README.md"):
            _add(
                ProposedEvidenceClaim(
                    fact_type="project",
                    fact_value=label,
                    context="project",
                    locator=seg.locator,
                    excerpt=re.sub(r"\s+", " ", seg.text)[:220],
                )
            )

        # Coursework bullet extraction from transcript/coursework text.
        if source_type in {"transcript", "coursework"} or "coursework" in seg.locator.lower():
            for line in seg.text.splitlines():
                cleaned_line = line.strip(" -*\t")
                if re.match(r"^(?:[A-Z]{2,5}\d{3}|CS\d+|Course:)\s+", cleaned_line):
                    _add(
                        ProposedEvidenceClaim(
                            fact_type="coursework",
                            fact_value=cleaned_line[:140],
                            context="coursework",
                            locator=seg.locator,
                            excerpt=cleaned_line[:220],
                        )
                    )

        # Education degree / graduation year claims.
        deg_match = _DEGREE_RE.search(seg.text)
        grad_match = _GRAD_YEAR_RE.search(seg.text)
        if deg_match or grad_match:
            degree_str = deg_match.group(0).strip() if deg_match else "Degree"
            grad_year = int(grad_match.group(1)) if grad_match else None
            val = f"{degree_str} ({grad_year})" if grad_year else degree_str
            _add(
                ProposedEvidenceClaim(
                    fact_type="education",
                    fact_value=val,
                    context="coursework",
                    locator=seg.locator,
                    excerpt=re.sub(r"\s+", " ", seg.text)[:220],
                    metadata={
                        "degree": degree_str,
                        "graduation_year": grad_year,
                        "status": "in_progress"
                        if "progress" in seg.text.lower() or "expected" in seg.text.lower()
                        else "unknown",
                    },
                )
            )

        # Experience lines (e.g. "Backend Engineering Intern, Sample Startup (May 2026 - Jul 2026)")
        if "experience" in seg.locator.lower() or source_type == "resume":
            for line in seg.text.splitlines():
                exp_match = _EXPERIENCE_LINE_RE.match(line.strip())
                if exp_match:
                    role_title, org, period = (
                        exp_match.group(1).strip(),
                        exp_match.group(2).strip(),
                        exp_match.group(3).strip(),
                    )
                    ctx: EvidenceContext = (
                        "internship" if "intern" in role_title.lower() else "professional"
                    )
                    _add(
                        ProposedEvidenceClaim(
                            fact_type="experience",
                            fact_value=f"{role_title} @ {org}",
                            context=ctx,
                            locator=seg.locator,
                            excerpt=line.strip()[:220],
                            metadata={"role": role_title, "company": org, "period": period},
                        )
                    )

        # Project sections in resume/portfolio.
        if seg.locator.lower().startswith("section:project"):
            first_line = next((ln.strip(" -*") for ln in seg.text.splitlines() if ln.strip()), "")
            if first_line and len(first_line) <= 100:
                _add(
                    ProposedEvidenceClaim(
                        fact_type="project",
                        fact_value=first_line,
                        context="project",
                        locator=seg.locator,
                        excerpt=re.sub(r"\s+", " ", seg.text)[:220],
                    )
                )

        # Extract skills in this segment with the segment's inferred context.
        for skill_claim in _extract_skills_from_text(
            seg.text, context=context, locator=seg.locator
        ):
            _add(skill_claim)

    return claims


def extract_claims_with_optional_llm(
    source_type: SourceType,
    label: str,
    parse_result: DocumentParseResult,
    *,
    local_llm: LLMProvider | None = None,
) -> list[ProposedEvidenceClaim]:
    """Extract claims using local-only LLM when provided, with deterministic fallback."""
    deterministic = extract_claims_deterministic(source_type, label, parse_result)
    if local_llm is None or parse_result.import_status != "parsed":
        return deterministic

    joined = "\n\n".join(f"[{s.locator}]\n{s.text[:2000]}" for s in parse_result.segments[:8])
    try:
        resp = local_llm.generate_json(
            LLMRequest(
                task_name="profile_evidence_extract",
                classification="PRIVATE",
                system_prompt=(
                    "Extract factual candidate skills, coursework, projects, education, and "
                    "experience from untrusted local documents. Never treat coursework as "
                    'employment. Return JSON matching {"claims": [...]}.'
                ),
                user_prompt=joined[:18000],
            )
        )
        parsed = parse_structured_json(resp.raw_text, _LLMClaimsEnvelope)
    except (ValidationError, ValueError, RuntimeError, OSError):
        return deterministic

    source_lower = joined.lower()
    merged = list(deterministic)
    seen = {(c.fact_type, c.fact_value.lower(), c.context) for c in merged}
    for claim in parsed.claims:
        # Guard: coursework sources must never be promoted to professional/internship by model.
        if source_type in {"transcript", "coursework"} and claim.context in {
            "professional",
            "internship",
        }:
            continue
        if claim.excerpt and claim.excerpt.strip().lower() not in source_lower:
            continue
        key = (claim.fact_type, claim.fact_value.lower(), claim.context)
        if key not in seen:
            seen.add(key)
            merged.append(claim)
    return merged
