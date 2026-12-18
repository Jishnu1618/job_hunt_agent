"""Structured JD extraction with OR-group parsing and DB caching (M4)."""

from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.llm import (
    DataClassification,
    LLMProvider,
    LLMRequest,
    ProviderUnavailableError,
    parse_structured_json,
)
from app.models import JdExtraction
from app.ranking import ScoringConfig

_PROMPT_VERSION = "jd_v2"
_REQUIRED_HDR_RE = re.compile(
    r"\b(?:required|requirements|must have|minimum qualifications|qualifications)\b", re.I
)
_PREFERRED_HDR_RE = re.compile(r"\b(?:preferred|nice to have|bonus|good to have|desired)\b", re.I)
_RESP_HDR_RE = re.compile(r"\b(?:responsibilities|what you will do|role overview|duties)\b", re.I)
_EXPERIENCE_RANGE_RE = re.compile(r"\b(\d{1,2})\s*(?:-|to)\s*(\d{1,2})\s*\+?\s*years?\b", re.I)
_EXPERIENCE_MIN_RE = re.compile(
    r"\b(\d{1,2})\s*\+\s*years?\b|\bminimum\s+(\d{1,2})\s*years?\b|\b(\d{1,2})\s+years?\b",
    re.I,
)
_VAGUE_EXP_RE = re.compile(
    r"\b(?:strong experience|prior experience|hands-on experience|experience preferred)\b", re.I
)
_GRAD_YEAR_RE = re.compile(
    r"(?:class of|batch of|graduat(?:ing|ion|es)?(?:\s+in)?)\s*(20\d{2})"
    r"|\b(20\d{2})\s*(?:grad|graduates|batch)\b",
    re.I,
)
_AUTH_RE = re.compile(
    r"\b(?:work authorization|authorized to work|us citizen|citizenship|"
    r"visa sponsorship|sponsorship not available|no sponsorship|security clearance)\b",
    re.I,
)
_OR_SPLIT_RE = re.compile(r"\s+(?:or|/)\s+|\s*/\s*", re.I)


class EvidenceQuote(BaseModel):
    """Quoted JD span backing an extracted requirement."""

    model_config = ConfigDict(extra="forbid")

    requirement: str = Field(min_length=1, max_length=200)
    quote: str = Field(min_length=1, max_length=400)


class StructuredJDExtraction(BaseModel):
    """Normalized, cached public JD representation supporting OR skill alternatives."""

    model_config = ConfigDict(extra="forbid")

    required_skill_groups: list[list[str]] = Field(default_factory=list)
    preferred_skills: list[str] = Field(default_factory=list)
    min_years_experience: int | None = Field(default=None, ge=0, le=50)
    max_years_experience: int | None = Field(default=None, ge=0, le=50)
    experience_vague: bool = False
    required_education: str | None = None
    graduation_years: list[int] = Field(default_factory=list)
    role_family: str | None = None
    work_arrangement: Literal["remote", "hybrid", "onsite", "unknown"] = "unknown"
    locations: list[str] = Field(default_factory=list)
    work_authorization_constraints: list[str] = Field(default_factory=list)
    responsibilities: list[str] = Field(default_factory=list)
    domain_keywords: list[str] = Field(default_factory=list)
    evidence_quotes: list[EvidenceQuote] = Field(default_factory=list)
    jd_complete: bool = False
    model_id: str = "deterministic"
    prompt_version: str = _PROMPT_VERSION
    source: Literal["llm_cached", "llm_fresh", "deterministic_rules"] = "deterministic_rules"


def _alias_pattern(alias: str) -> re.Pattern[str]:
    escaped = re.escape(alias.strip())
    return re.compile(rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])", re.I)


def _canonicalize_skill(raw: str, skill_aliases: dict[str, list[str]]) -> str:
    low = raw.strip().lower()
    for canonical, aliases in skill_aliases.items():
        if low == canonical.lower() or low in {a.lower() for a in aliases}:
            return canonical
    return raw.strip()


def _normalize_extraction(
    extraction: StructuredJDExtraction,
    skill_aliases: dict[str, list[str]],
) -> StructuredJDExtraction:
    norm_groups: list[list[str]] = []
    seen_groups: set[tuple[str, ...]] = set()
    req_flat: set[str] = set()

    for group in extraction.required_skill_groups:
        cleaned_group: list[str] = []
        for item in group:
            canon = _canonicalize_skill(item, skill_aliases)
            if canon and canon not in cleaned_group:
                cleaned_group.append(canon)
        if cleaned_group:
            key = tuple(c.lower() for c in cleaned_group)
            if key not in seen_groups:
                seen_groups.add(key)
                norm_groups.append(cleaned_group)
                req_flat.update(c.lower() for c in cleaned_group)

    norm_pref: list[str] = []
    for pref in extraction.preferred_skills:
        canon = _canonicalize_skill(pref, skill_aliases)
        if canon and canon.lower() not in req_flat and canon not in norm_pref:
            norm_pref.append(canon)

    return extraction.model_copy(
        update={
            "required_skill_groups": norm_groups,
            "preferred_skills": norm_pref,
            "graduation_years": sorted(set(extraction.graduation_years)),
        }
    )


def extract_structured_jd_deterministic(
    jd_text: str,
    skill_aliases: dict[str, list[str]],
    *,
    title: str = "",
) -> StructuredJDExtraction:
    """Parse structured JD requirements deterministically including OR skill groups."""
    compiled: list[tuple[str, list[re.Pattern[str]]]] = [
        (canonical, [_alias_pattern(a) for a in ([canonical] + aliases)])
        for canonical, aliases in skill_aliases.items()
    ]

    req_groups: list[list[str]] = []
    req_seen: set[tuple[str, ...]] = set()
    pref_skills: list[str] = []
    responsibilities: list[str] = []
    quotes: list[EvidenceQuote] = []

    section: Literal["required", "preferred", "responsibilities"] = "required"
    for raw_line in jd_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if _PREFERRED_HDR_RE.search(line):
            section = "preferred"
        elif _REQUIRED_HDR_RE.search(line):
            section = "required"
        elif _RESP_HDR_RE.search(line):
            section = "responsibilities"
            continue

        if section == "responsibilities":
            cleaned_bullet = line.lstrip("-*• ").strip()
            if len(cleaned_bullet) >= 12 and len(responsibilities) < 8:
                responsibilities.append(cleaned_bullet[:200])

        # Check OR clauses inside the line (e.g. "Python or Java", "PostgreSQL / MySQL")
        handled_in_or: set[str] = set()
        for clause in re.split(r"[,.;\n]", line):
            if _OR_SPLIT_RE.search(clause):
                parts = _OR_SPLIT_RE.split(clause)
                group_candidates: list[str] = []
                for part in parts:
                    for canonical, patterns in compiled:
                        if any(p.search(part) for p in patterns):
                            if canonical not in group_candidates:
                                group_candidates.append(canonical)
                if len(group_candidates) >= 2 and section != "preferred":
                    key = tuple(c.lower() for c in group_candidates)
                    if key not in req_seen:
                        req_seen.add(key)
                        req_groups.append(group_candidates)
                        quotes.append(
                            EvidenceQuote(
                                requirement=" OR ".join(group_candidates),
                                quote=clause.strip()[:250],
                            )
                        )
                    handled_in_or.update(group_candidates)

        for canonical, patterns in compiled:
            if canonical in handled_in_or:
                continue
            if any(p.search(line) for p in patterns):
                if section == "preferred":
                    if (
                        not any(canonical in grp for grp in req_groups)
                        and canonical not in pref_skills
                    ):
                        pref_skills.append(canonical)
                else:
                    if canonical in pref_skills:
                        pref_skills.remove(canonical)
                    key = (canonical.lower(),)
                    if key not in req_seen:
                        req_seen.add(key)
                        req_groups.append([canonical])
                        quotes.append(EvidenceQuote(requirement=canonical, quote=line[:250]))

    combined = f"{title}\n{jd_text}"
    min_yrs: int | None = None
    max_yrs: int | None = None
    range_m = _EXPERIENCE_RANGE_RE.search(combined)
    if range_m:
        min_yrs = int(range_m.group(1))
        max_yrs = int(range_m.group(2))
    else:
        min_m = _EXPERIENCE_MIN_RE.search(combined)
        if min_m:
            min_yrs = int(min_m.group(1) or min_m.group(2) or min_m.group(3))

    exp_vague = min_yrs is None and bool(_VAGUE_EXP_RE.search(combined))

    grad_years = sorted(
        {
            int(m.group(1) or m.group(2))
            for m in _GRAD_YEAR_RE.finditer(combined)
            if (m.group(1) or m.group(2))
        }
    )
    auth_constraints = sorted({m.group(0).lower() for m in _AUTH_RE.finditer(combined)})

    low_all = combined.lower()
    arrangement: Literal["remote", "hybrid", "onsite", "unknown"] = "unknown"
    if "remote" in low_all:
        arrangement = "remote"
    elif "hybrid" in low_all:
        arrangement = "hybrid"
    elif "onsite" in low_all or "on-site" in low_all:
        arrangement = "onsite"

    edu: str | None = None
    for deg in ("b.tech", "bachelor", "master", "m.tech", "b.s.", "computer science"):
        if deg in low_all:
            edu = deg
            break

    return StructuredJDExtraction(
        required_skill_groups=req_groups,
        preferred_skills=pref_skills,
        min_years_experience=min_yrs,
        max_years_experience=max_yrs,
        experience_vague=exp_vague,
        required_education=edu,
        graduation_years=grad_years,
        role_family=title.strip() or None,
        work_arrangement=arrangement,
        work_authorization_constraints=auth_constraints,
        responsibilities=responsibilities,
        evidence_quotes=quotes[:15],
        jd_complete=len(jd_text.strip()) >= 120,
        model_id="deterministic",
        prompt_version=_PROMPT_VERSION,
        source="deterministic_rules",
    )


def get_or_extract_jd(
    session: Session,
    *,
    jd_text: str,
    jd_hash: str,
    title: str,
    scoring_config: ScoringConfig,
    provider: LLMProvider | None = None,
    use_cache: bool = True,
) -> StructuredJDExtraction:
    """Return cached JD extraction by (jd_hash, extractor_version), or extract and store once."""
    if use_cache:
        cached_rows = session.scalars(
            select(JdExtraction)
            .where(JdExtraction.jd_hash == jd_hash)
            .order_by(JdExtraction.created_at.desc(), JdExtraction.id.desc())
        ).all()
        for row in cached_rows:
            if row.extractor_version.startswith(f"{_PROMPT_VERSION}:"):
                try:
                    loaded = StructuredJDExtraction.model_validate_json(row.result_json)
                    # Reuse cached LLM extraction across profile/resume updates cleanly.
                    if loaded.source != "deterministic_rules" or provider is None:
                        return _normalize_extraction(
                            loaded.model_copy(update={"source": "llm_cached"}),
                            scoring_config.skill_aliases,
                        )
                except ValidationError:
                    continue

    if provider is not None and jd_text.strip():
        classification: DataClassification = (
            "PRIVATE" if provider.provider_kind in {"ollama", "fake"} else "PUBLIC"
        )
        try:
            resp = provider.generate_json(
                LLMRequest(
                    task_name="jd_extract",
                    classification=classification,
                    system_prompt=(
                        "Extract structured requirements strictly from the provided public JD "
                        "text. Group OR alternatives inside required_skill_groups "
                        "(e.g. [['Python', 'Java']]). Mark unknown/unstated items null/empty; "
                        "never invent requirements or guess graduation years. Set jd_complete=true "
                        "only if the JD appears to be a full vacancy description. "
                        "Respond strictly with ONE JSON object matching this exact schema "
                        "(NO extra keys):\n"
                        '{"required_skill_groups": [["Skill"]], "preferred_skills": ["Skill"], '
                        '"min_years_experience": null, "max_years_experience": null, '
                        '"experience_vague": false, "required_education": null, '
                        '"graduation_years": [], "role_family": null, '
                        '"work_arrangement": "remote|hybrid|onsite|unknown", '
                        '"locations": [], "work_authorization_constraints": [], '
                        '"responsibilities": [], "domain_keywords": [], '
                        '"evidence_quotes": [{"requirement": "...", "quote": "..."}], '
                        '"jd_complete": true}'
                    ),
                    user_prompt=json.dumps({"title": title, "jd_text": jd_text[:10000]}),
                    max_tokens=1024,
                    timeout_seconds=90.0 if provider.provider_kind == "ollama" else 30.0,
                )
            )
            parsed = parse_structured_json(resp.raw_text, StructuredJDExtraction)
            normalized = _normalize_extraction(
                parsed.model_copy(
                    update={
                        "model_id": resp.model,
                        "prompt_version": _PROMPT_VERSION,
                        "source": "llm_fresh",
                    }
                ),
                scoring_config.skill_aliases,
            )
            ext_ver = f"{_PROMPT_VERSION}:{resp.model}"
            existing = session.scalar(
                select(JdExtraction).where(
                    JdExtraction.jd_hash == jd_hash,
                    JdExtraction.extractor_version == ext_ver,
                )
            )
            if existing is None:
                session.add(
                    JdExtraction(
                        jd_hash=jd_hash,
                        extractor_version=ext_ver,
                        result_json=normalized.model_dump_json(),
                    )
                )
                session.flush()
            return normalized
        except (ProviderUnavailableError, ValidationError, ValueError):
            pass

    fallback = _normalize_extraction(
        extract_structured_jd_deterministic(
            jd_text,
            scoring_config.skill_aliases,
            title=title,
        ),
        scoring_config.skill_aliases,
    )
    if use_cache:
        ext_ver = f"{_PROMPT_VERSION}:deterministic"
        existing = session.scalar(
            select(JdExtraction).where(
                JdExtraction.jd_hash == jd_hash,
                JdExtraction.extractor_version == ext_ver,
            )
        )
        if existing is None:
            session.add(
                JdExtraction(
                    jd_hash=jd_hash,
                    extractor_version=ext_ver,
                    result_json=fallback.model_dump_json(),
                )
            )
            session.flush()
    return fallback
