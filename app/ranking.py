"""Deterministic eligibility assessment, factor scoring, and resume comparison."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.profile import CandidateProfile, ResumeInventoryItem

EligibilityStatus = Literal["eligible", "needs_review", "ineligible"]

_REQUIRED_HEADERS = ("required", "requirements", "must have", "minimum qualifications")
_PREFERRED_HEADERS = ("preferred", "nice to have", "bonus", "good to have")
_EXPERIENCE_RANGE_RE = re.compile(r"\b(\d{1,2})\s*(?:-|to)\s*(\d{1,2})\s*\+?\s*years?\b", re.I)
_EXPERIENCE_MIN_RE = re.compile(
    r"\b(\d{1,2})\s*\+\s*years?\b|\bminimum\s+(\d{1,2})\s*years?\b", re.I
)
_FRESHER_HINT_RE = re.compile(
    r"\b(?:intern|internship|fresher|entry[- ]level|new grad|graduate|0[- ]1\s*years?)\b",
    re.I,
)
_WORK_AUTH_RE = re.compile(
    r"\b(?:work authorization|authorized to work|us citizen|citizenship|"
    r"visa sponsorship|sponsorship not available|no sponsorship|security clearance)\b",
    re.I,
)


class ScoringWeights(BaseModel):
    """Configurable factor weights that must sum to exactly 100."""

    model_config = ConfigDict(extra="forbid")

    required_skills: int = Field(ge=0, le=100)
    experience: int = Field(ge=0, le=100)
    projects_domain: int = Field(ge=0, le=100)
    role_preference: int = Field(ge=0, le=100)
    location_work: int = Field(ge=0, le=100)
    preferred_skills: int = Field(ge=0, le=100)
    freshness: int = Field(ge=0, le=100)

    @model_validator(mode="after")
    def _validate_sum(self) -> ScoringWeights:
        total = (
            self.required_skills
            + self.experience
            + self.projects_domain
            + self.role_preference
            + self.location_work
            + self.preferred_skills
            + self.freshness
        )
        if total != 100:
            raise ValueError(f"Scoring weights must sum to 100 (got {total})")
        return self


class ScoringConfig(BaseModel):
    """Validated ranking configuration loaded from scoring.yaml."""

    model_config = ConfigDict(extra="forbid")

    scoring_version: int = Field(ge=1)
    neutral_unknown_value: float = Field(default=0.5, ge=0.0, le=1.0)
    weights: ScoringWeights
    skill_aliases: dict[str, list[str]] = Field(default_factory=dict)


class RankingVerdict(BaseModel):
    """Structured, explainable ranking output for a job against a candidate profile."""

    model_config = ConfigDict(extra="forbid")

    eligibility: EligibilityStatus
    hard_blockers: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
    required_skills: list[str] = Field(default_factory=list)
    preferred_skills: list[str] = Field(default_factory=list)
    matched_skills: list[str] = Field(default_factory=list)
    missing_required_skills: list[str] = Field(default_factory=list)
    missing_preferred_skills: list[str] = Field(default_factory=list)
    factor_scores: dict[str, float] = Field(default_factory=dict)
    score: int = Field(ge=0, le=100)
    resume_scores: dict[str, int] = Field(default_factory=dict)
    recommended_resume_id: str | None = None
    rationale: str
    profile_version: int
    scoring_version: int


class JobInput(BaseModel):
    """Minimal job snapshot passed into pure ranking functions."""

    model_config = ConfigDict(extra="forbid")

    id: int | None = None
    title: str
    company: str
    location: str | None = None
    remote_type: str = "unknown"
    jd_text: str = ""
    posted_at: datetime | None = None
    sponsorship: bool | None = None


def load_scoring_config(path: Path) -> ScoringConfig:
    """Load and validate scoring.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return ScoringConfig.model_validate(raw)


def compute_resume_inventory_hash(resumes: list[ResumeInventoryItem]) -> str:
    """Compute stable hash over active resumes and their verified skill tags for score caching."""
    payload = [
        {
            "id": r.id,
            "version": r.version,
            "sha256": r.sha256,
            "skill_tags": sorted(t.strip().lower() for t in r.skill_tags),
            "active": r.active,
        }
        for r in sorted(resumes, key=lambda item: item.id)
        if r.active
    ]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _alias_pattern(alias: str) -> re.Pattern[str]:
    escaped = re.escape(alias.strip())
    return re.compile(rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])", re.IGNORECASE)


def extract_jd_skills(
    jd_text: str,
    skill_aliases: dict[str, list[str]],
    *,
    explicit_required: list[str] | None = None,
    explicit_preferred: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Extract canonical required and preferred skill lists from JD text and optional hints."""
    compiled: list[tuple[str, list[re.Pattern[str]]]] = [
        (canonical, [_alias_pattern(a) for a in ([canonical] + aliases)])
        for canonical, aliases in skill_aliases.items()
    ]

    required: list[str] = []
    preferred: list[str] = []
    section: Literal["required", "preferred"] = "required"

    def _canonicalize(raw_name: str) -> str:
        low = raw_name.strip().lower()
        for canonical, aliases in skill_aliases.items():
            if low == canonical.lower() or low in {a.lower() for a in aliases}:
                return canonical
        return raw_name.strip()

    if explicit_required is not None or explicit_preferred is not None:
        for name in explicit_required or []:
            canon = _canonicalize(name)
            if canon and canon not in required:
                required.append(canon)
        for name in explicit_preferred or []:
            canon = _canonicalize(name)
            if canon and canon not in required and canon not in preferred:
                preferred.append(canon)
        return required, preferred

    for raw_line in jd_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        lowered = line.lower()
        if any(hdr in lowered for hdr in _PREFERRED_HEADERS):
            section = "preferred"
        elif any(hdr in lowered for hdr in _REQUIRED_HEADERS):
            section = "required"

        for canonical, patterns in compiled:
            if any(pat.search(line) for pat in patterns):
                if section == "preferred":
                    if canonical not in required and canonical not in preferred:
                        preferred.append(canonical)
                else:
                    if canonical in preferred:
                        preferred.remove(canonical)
                    if canonical not in required:
                        required.append(canonical)

    return required, preferred


def _extract_required_years(text: str) -> int | None:
    range_match = _EXPERIENCE_RANGE_RE.search(text)
    if range_match:
        return int(range_match.group(1))
    min_match = _EXPERIENCE_MIN_RE.search(text)
    if min_match:
        return int(min_match.group(1) or min_match.group(2))
    return None


def _assess_eligibility(
    job: JobInput, profile: CandidateProfile
) -> tuple[EligibilityStatus, list[str], list[str], int | None]:
    hard_blockers: list[str] = []
    unknowns: list[str] = []

    combined_title = job.title.lower()
    for avoided in profile.preferences.avoid_roles:
        token = avoided.replace("_", " ").strip().lower()
        if token and token in combined_title:
            hard_blockers.append(f"avoid_role:{avoided}")

    req_years = _extract_required_years(f"{job.title}\n{job.jd_text}")
    if req_years is not None:
        if req_years > profile.preferences.max_required_experience_years:
            hard_blockers.append(f"experience_years:{req_years}+")
    elif not _FRESHER_HINT_RE.search(f"{job.title}\n{job.jd_text}"):
        unknowns.append("experience_years")

    if _WORK_AUTH_RE.search(job.jd_text) or job.sponsorship is False:
        if profile.identity.work_authorization is None:
            unknowns.append("work_authorization")

    if hard_blockers:
        status: EligibilityStatus = "ineligible"
    elif unknowns:
        status = "needs_review"
    else:
        status = "eligible"
    return status, hard_blockers, unknowns, req_years


def compute_freshness_factor(
    posted_at: datetime | None,
    now: datetime,
    neutral_value: float = 0.5,
) -> float:
    """Compute documented freshness factor in [0.0, 1.0]."""
    if posted_at is None:
        return neutral_value
    aware_posted = posted_at if posted_at.tzinfo is not None else posted_at.replace(tzinfo=UTC)
    age_days = max(0.0, (now - aware_posted).total_seconds() / 86400.0)
    if age_days <= 2.0:
        return 1.0
    if age_days <= 7.0:
        return 0.7
    if age_days <= 30.0:
        return 0.4
    return 0.2


def compare_resumes(
    resumes: list[ResumeInventoryItem],
    required_skills: list[str],
    preferred_skills: list[str],
    skill_aliases: dict[str, list[str]],
) -> tuple[dict[str, int], str | None]:
    """Score each active resume using 80% required + 20% preferred overlap (renormalized)."""
    active_resumes = [r for r in resumes if r.active]
    if not active_resumes:
        return {}, None

    def _norm(skill: str) -> str:
        low = skill.strip().lower()
        for canon, aliases in skill_aliases.items():
            if low == canon.lower() or low in {a.lower() for a in aliases}:
                return canon.lower()
        return low

    req_set = {_norm(s) for s in required_skills}
    pref_set = {_norm(s) for s in preferred_skills}
    if not req_set and not pref_set:
        return {}, None

    scores: dict[str, int] = {}
    for resume in active_resumes:
        tags = {_norm(t) for t in resume.skill_tags}
        weighted_sum = 0.0
        weight_total = 0.0
        if req_set:
            weighted_sum += 0.8 * (len(req_set & tags) / len(req_set))
            weight_total += 0.8
        if pref_set:
            weighted_sum += 0.2 * (len(pref_set & tags) / len(pref_set))
            weight_total += 0.2
        scores[resume.id] = round((weighted_sum / weight_total) * 100) if weight_total > 0 else 0

    best_id = max(sorted(scores), key=lambda rid: (scores[rid], rid))
    return scores, best_id


def score_job(
    job: JobInput,
    profile: CandidateProfile,
    scoring_config: ScoringConfig,
    *,
    now: datetime | None = None,
    explicit_required_skills: list[str] | None = None,
    explicit_preferred_skills: list[str] | None = None,
) -> RankingVerdict:
    """Evaluate eligibility, factor scores, and resume recommendation deterministically."""
    eval_now = now or datetime.now(UTC)
    neutral = scoring_config.neutral_unknown_value

    eligibility, hard_blockers, unknowns, req_years = _assess_eligibility(job, profile)
    required_skills, preferred_skills = extract_jd_skills(
        job.jd_text,
        scoring_config.skill_aliases,
        explicit_required=explicit_required_skills,
        explicit_preferred=explicit_preferred_skills,
    )

    skill_levels = {s.name.strip().lower(): s.level for s in profile.skills}
    skill_evidence = {s.name.strip().lower(): s.evidence for s in profile.skills}
    project_skills = {sk.strip().lower() for proj in profile.projects for sk in proj.skills} | {
        sk.strip().lower() for exp in profile.experience for sk in exp.skills
    }

    matched_skills: list[str] = []
    missing_required: list[str] = []
    req_points = 0.0
    for req in required_skills:
        lvl = skill_levels.get(req.lower())
        if lvl == "ready":
            req_points += 1.0
            matched_skills.append(req)
        elif lvl == "learning":
            req_points += 0.5
            matched_skills.append(req)
        else:
            missing_required.append(req)

    missing_preferred: list[str] = []
    pref_points = 0.0
    for pref in preferred_skills:
        lvl = skill_levels.get(pref.lower())
        if lvl == "ready":
            pref_points += 1.0
            if pref not in matched_skills:
                matched_skills.append(pref)
        elif lvl == "learning":
            pref_points += 0.5
            if pref not in matched_skills:
                matched_skills.append(pref)
        else:
            missing_preferred.append(pref)

    f_required = req_points / len(required_skills) if required_skills else neutral
    f_preferred = pref_points / len(preferred_skills) if preferred_skills else neutral

    if any(b.startswith("experience_years:") for b in hard_blockers):
        f_experience = 0.0
    elif req_years is not None or _FRESHER_HINT_RE.search(f"{job.title}\n{job.jd_text}"):
        f_experience = 1.0
    else:
        f_experience = neutral

    all_jd_skills = required_skills + [s for s in preferred_skills if s not in required_skills]
    if all_jd_skills:
        evidenced = sum(
            1
            for sk in all_jd_skills
            if sk.lower() in project_skills or bool(skill_evidence.get(sk.lower()))
        )
        f_projects = evidenced / len(all_jd_skills)
    else:
        f_projects = neutral

    role_text = f"{job.title} {job.jd_text[:500]}".lower()
    if any(b.startswith("avoid_role:") for b in hard_blockers):
        f_role = 0.0
    elif any(
        fam.replace("_", " ").lower() in role_text
        or any(part in role_text for part in fam.lower().split("_"))
        for fam in profile.preferences.role_families
    ):
        f_role = 1.0
    else:
        f_role = neutral

    pref_locations = [loc.strip().lower() for loc in profile.preferences.locations]
    job_loc = (job.location or "").strip().lower()
    if job.remote_type == "remote" and (
        "remote" in pref_locations or "remote" in profile.preferences.remote_preferences
    ):
        f_location = 1.0
    elif job_loc and any(loc in job_loc for loc in pref_locations if loc != "remote"):
        f_location = 1.0
    elif not job_loc and job.remote_type == "unknown":
        f_location = neutral
        if "location" not in unknowns:
            unknowns.append("location")
    else:
        f_location = 0.2

    f_freshness = compute_freshness_factor(job.posted_at, eval_now, neutral_value=neutral)

    factors = {
        "required_skills": round(f_required, 4),
        "experience": round(f_experience, 4),
        "projects_domain": round(f_projects, 4),
        "role_preference": round(f_role, 4),
        "location_work": round(f_location, 4),
        "preferred_skills": round(f_preferred, 4),
        "freshness": round(f_freshness, 4),
    }
    w = scoring_config.weights
    weighted = (
        f_required * w.required_skills
        + f_experience * w.experience
        + f_projects * w.projects_domain
        + f_role * w.role_preference
        + f_location * w.location_work
        + f_preferred * w.preferred_skills
        + f_freshness * w.freshness
    )
    score = max(0, min(100, round(weighted)))

    resume_scores, recommended_resume_id = compare_resumes(
        profile.resumes,
        required_skills,
        preferred_skills,
        scoring_config.skill_aliases,
    )

    rationale_parts: list[str] = []
    if hard_blockers:
        rationale_parts.append(f"Blocked by: {', '.join(hard_blockers)}.")
    else:
        rationale_parts.append(
            f"Matched {len(matched_skills)}/{len(all_jd_skills)} recognized skills."
        )
    if missing_required:
        rationale_parts.append(f"Missing required: {', '.join(missing_required)}.")
    if unknowns:
        rationale_parts.append(f"Review unknowns: {', '.join(unknowns)}.")
    if recommended_resume_id is None and profile.resumes:
        rationale_parts.append("Select resume manually (no JD skill overlap).")

    return RankingVerdict(
        eligibility=eligibility,
        hard_blockers=hard_blockers,
        unknowns=unknowns,
        required_skills=required_skills,
        preferred_skills=preferred_skills,
        matched_skills=matched_skills,
        missing_required_skills=missing_required,
        missing_preferred_skills=missing_preferred,
        factor_scores=factors,
        score=score,
        resume_scores=resume_scores,
        recommended_resume_id=recommended_resume_id,
        rationale=" ".join(rationale_parts),
        profile_version=profile.profile_version,
        scoring_version=scoring_config.scoring_version,
    )
