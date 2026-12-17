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
_GRAD_YEAR_RE = re.compile(
    r"(?:class of|batch of|graduat(?:ing|ion|es)?(?:\s+in)?)\s*(20\d{2})"
    r"|\b(20\d{2})\s*(?:grad|graduates|batch)\b",
    re.I,
)
_OR_SPLIT_RE = re.compile(r"\s+(?:or|/)\s+|\s*/\s*", re.I)


class EvidencePair(BaseModel):
    """Traceable link between a JD requirement and candidate evidence."""

    model_config = ConfigDict(extra="forbid")

    requirement_id: str
    requirement: str
    match_state: Literal["matched", "partial", "missing", "unknown", "not_applicable"]
    candidate_evidence_ids: list[str] = Field(default_factory=list)
    note: str = ""


class ResumeScoreDetail(BaseModel):
    """Independent per-resume suitability breakdown (§7.3)."""

    model_config = ConfigDict(extra="forbid")

    resume_id: str
    score: int = Field(ge=0, le=100)
    lower_score: int = Field(ge=0, le=100)
    upper_score: int = Field(ge=0, le=100)
    coverage: float = Field(ge=0.0, le=1.0)
    matched_skills: list[str] = Field(default_factory=list)
    missing_from_resume: list[str] = Field(default_factory=list)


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
    fit_lower: int = Field(default=0, ge=0, le=100)
    fit_upper: int = Field(default=100, ge=0, le=100)
    evidence_coverage: float = Field(default=1.0, ge=0.0, le=1.0)
    score_status: Literal["complete", "provisional"] = "complete"
    high_fit: bool = False
    evidence_pairs: list[EvidencePair] = Field(default_factory=list)
    synonym_matches: list[str] = Field(default_factory=list)
    resume_scores: dict[str, int] = Field(default_factory=dict)
    recommended_resume_id: str | None = None
    runner_up_resume_id: str | None = None
    resume_details: list[ResumeScoreDetail] = Field(default_factory=list)
    missing_from_recommended_resume: list[str] = Field(default_factory=list)
    queue_state: str = "ready"
    extraction_source: str = "deterministic_rules"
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
            "evidence_ids": sorted(e.strip() for e in r.evidence_ids),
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


def _extract_graduation_years(text: str) -> list[int]:
    return sorted(
        {
            int(m.group(1) or m.group(2))
            for m in _GRAD_YEAR_RE.finditer(text)
            if (m.group(1) or m.group(2))
        }
    )


def _assess_eligibility(
    job: JobInput,
    profile: CandidateProfile,
    *,
    extraction: object | None = None,
) -> tuple[EligibilityStatus, list[str], list[str], int | None]:
    hard_blockers: list[str] = []
    unknowns: list[str] = []

    combined_title = job.title.lower()
    for avoided in profile.preferences.avoid_roles:
        token = avoided.replace("_", " ").strip().lower()
        if token and token in combined_title:
            hard_blockers.append(f"avoid_role:{avoided}")

    combined_jd = f"{job.title}\n{job.jd_text}"
    ext_min_yrs = getattr(extraction, "min_years_experience", None)
    req_years = ext_min_yrs if ext_min_yrs is not None else _extract_required_years(combined_jd)
    if req_years is not None:
        if req_years > profile.preferences.max_required_experience_years:
            hard_blockers.append(f"experience_years:{req_years}+")
    elif not _FRESHER_HINT_RE.search(combined_jd):
        unknowns.append("experience_years")

    ext_grad = getattr(extraction, "graduation_years", None)
    grad_years = list(ext_grad) if ext_grad else _extract_graduation_years(combined_jd)
    if grad_years:
        cand_grad = profile.education.graduation_year
        if cand_grad is None:
            unknowns.append("graduation_year")
        elif cand_grad not in grad_years:
            expected = "/".join(str(y) for y in grad_years)
            hard_blockers.append(f"graduation_year:expected_{expected}_got_{cand_grad}")

    ext_auth = getattr(extraction, "work_authorization_constraints", None)
    if ext_auth or _WORK_AUTH_RE.search(job.jd_text) or job.sponsorship is False:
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


def _canonicalize_skill_name(
    skill: str, skill_aliases: dict[str, list[str]]
) -> tuple[str, str | None]:
    """Return canonical lowercase skill key and optional synonym note if mapped via alias."""
    raw = skill.strip()
    low = raw.lower()
    for canon, aliases in skill_aliases.items():
        if low == canon.lower():
            return canon.lower(), None
        if low in {a.lower() for a in aliases}:
            return canon.lower(), f"{raw} -> {canon}"
    return low, None


def compare_resumes_detailed(
    resumes: list[ResumeInventoryItem],
    *,
    required_groups: list[list[str]],
    preferred_skills: list[str],
    skill_aliases: dict[str, list[str]],
    jd_matched_evidence_ids: list[str],
    master_matched_skills: list[str],
    jd_complete: bool = True,
) -> tuple[dict[str, int], str | None, str | None, list[ResumeScoreDetail], list[str]]:
    """Score each active resume independently using 60% req / 30% evidence / 10% pref (§7.3)."""
    active_resumes = [r for r in resumes if r.active]
    if not active_resumes:
        return {}, None, None, [], []

    master_ev_set = {e.strip() for e in jd_matched_evidence_ids if e.strip()}
    has_any_resume_ev = any(bool(r.evidence_ids) for r in active_resumes)
    details: list[ResumeScoreDetail] = []
    scores: dict[str, int] = {}

    for resume in active_resumes:
        tag_map: dict[str, str] = {}
        for tag in resume.skill_tags:
            canon_key, _ = _canonicalize_skill_name(tag, skill_aliases)
            tag_map[canon_key] = tag.strip()

        matched_in_resume: list[str] = []
        missing_in_resume: list[str] = []

        weighted_lower = 0.0
        weighted_upper = 0.0
        known_weight = 0.0
        applicable_weight = 0.0

        # Required skill groups (60%)
        if required_groups:
            applicable_weight += 0.60
            known_weight += 0.60
            hits = 0
            for group in required_groups:
                matched_alt = next(
                    (
                        alt
                        for alt in group
                        if _canonicalize_skill_name(alt, skill_aliases)[0] in tag_map
                    ),
                    None,
                )
                if matched_alt is not None:
                    hits += 1
                    matched_in_resume.append(matched_alt)
                else:
                    missing_in_resume.append(" OR ".join(group))
            ratio = hits / len(required_groups)
            weighted_lower += 0.60 * ratio
            weighted_upper += 0.60 * ratio
        elif not jd_complete:
            applicable_weight += 0.60
            weighted_upper += 0.60

        # Relevant project/experience evidence present in this resume (30%)
        if master_ev_set and has_any_resume_ev:
            applicable_weight += 0.30
            known_weight += 0.30
            res_ev_set = {e.strip() for e in resume.evidence_ids if e.strip()}
            ev_ratio = min(1.0, len(res_ev_set & master_ev_set) / len(master_ev_set))
            weighted_lower += 0.30 * ev_ratio
            weighted_upper += 0.30 * ev_ratio
        elif not jd_complete:
            applicable_weight += 0.30
            weighted_upper += 0.30

        # Preferred skills (10%)
        if preferred_skills:
            applicable_weight += 0.10
            known_weight += 0.10
            pref_hits = 0
            for pref in preferred_skills:
                if _canonicalize_skill_name(pref, skill_aliases)[0] in tag_map:
                    pref_hits += 1
                    if pref not in matched_in_resume:
                        matched_in_resume.append(pref)
                else:
                    missing_in_resume.append(pref)
            pref_ratio = pref_hits / len(preferred_skills)
            weighted_lower += 0.10 * pref_ratio
            weighted_upper += 0.10 * pref_ratio
        elif not jd_complete:
            applicable_weight += 0.10
            weighted_upper += 0.10

        if applicable_weight <= 0:
            lower_s, upper_s, mid_s, cov = 0, 0, 0, 0.0
        else:
            lower_s = max(0, min(100, round((weighted_lower / applicable_weight) * 100)))
            upper_s = max(0, min(100, round((weighted_upper / applicable_weight) * 100)))
            mid_s = round((lower_s + upper_s) / 2)
            cov = round(known_weight / applicable_weight, 4)

        scores[resume.id] = mid_s
        details.append(
            ResumeScoreDetail(
                resume_id=resume.id,
                score=mid_s,
                lower_score=lower_s,
                upper_score=upper_s,
                coverage=cov,
                matched_skills=matched_in_resume,
                missing_from_resume=missing_in_resume,
            )
        )

    if all(
        d.lower_score == 0 and d.upper_score == 0 and not required_groups and not preferred_skills
        for d in details
    ):
        return {}, None, None, [], []

    ordered = sorted(
        details,
        key=lambda d: (-d.lower_score, -d.score, d.resume_id),
    )
    best = ordered[0]
    runner_up = ordered[1].resume_id if len(ordered) > 1 else None
    best_resume = next(r for r in active_resumes if r.id == best.resume_id)
    best_tags = {_canonicalize_skill_name(t, skill_aliases)[0] for t in best_resume.skill_tags}
    missing_master = [
        sk
        for sk in master_matched_skills
        if _canonicalize_skill_name(sk, skill_aliases)[0] not in best_tags
    ]
    return scores, best.resume_id, runner_up, ordered, missing_master


def _freshness_interval(posted_at: datetime | None, now: datetime) -> tuple[float, float, bool]:
    """Return (lower_ratio, upper_ratio, is_known) using §7.2 freshness bins (5/4/2/1)."""
    if posted_at is None:
        return 0.0, 1.0, False
    aware_posted = posted_at if posted_at.tzinfo is not None else posted_at.replace(tzinfo=UTC)
    age_days = max(0.0, (now - aware_posted).total_seconds() / 86400.0)
    if age_days <= 2.0:
        return 1.0, 1.0, True
    if age_days <= 7.0:
        return 0.8, 0.8, True
    if age_days <= 14.0:
        return 0.4, 0.4, True
    return 0.2, 0.2, True


def score_job(
    job: JobInput,
    profile: CandidateProfile,
    scoring_config: ScoringConfig,
    *,
    now: datetime | None = None,
    explicit_required_skills: list[str] | None = None,
    explicit_preferred_skills: list[str] | None = None,
    extraction: object | None = None,
    queue_state: str = "ready",
) -> RankingVerdict:
    """Evaluate eligibility, interval factor scores, evidence pairs, and resume recommendation."""
    eval_now = now or datetime.now(UTC)
    eligibility, hard_blockers, unknowns, req_years = _assess_eligibility(
        job, profile, extraction=extraction
    )

    ext_groups = getattr(extraction, "required_skill_groups", None)
    ext_pref = getattr(extraction, "preferred_skills", None)
    if ext_groups is not None or ext_pref is not None:
        required_groups: list[list[str]] = [list(g) for g in (ext_groups or []) if g]
        preferred_skills: list[str] = list(ext_pref or [])
    else:
        req_flat, preferred_skills = extract_jd_skills(
            job.jd_text,
            scoring_config.skill_aliases,
            explicit_required=explicit_required_skills,
            explicit_preferred=explicit_preferred_skills,
        )
        required_groups = [[r] for r in req_flat]

    required_skills = [item for grp in required_groups for item in grp]

    # Build contextual candidate evidence lookup across skills, projects, experience & coursework.
    skill_levels: dict[str, str] = {}
    skill_evidence: dict[str, list[str]] = {}
    synonym_matches: list[str] = []

    for s in profile.skills:
        canon, syn_note = _canonicalize_skill_name(s.name, scoring_config.skill_aliases)
        if canon not in skill_levels or s.level == "ready":
            skill_levels[canon] = s.level
        evs = skill_evidence.setdefault(canon, [])
        for e in s.evidence:
            if e not in evs:
                evs.append(e)
        if syn_note and syn_note not in synonym_matches:
            synonym_matches.append(syn_note)

    project_skills: set[str] = set()
    for proj in profile.projects:
        for sk in proj.skills:
            canon, syn_note = _canonicalize_skill_name(sk, scoring_config.skill_aliases)
            project_skills.add(canon)
            evs = skill_evidence.setdefault(canon, [])
            if proj.id not in evs:
                evs.append(proj.id)
            if syn_note and syn_note not in synonym_matches:
                synonym_matches.append(syn_note)

    for exp in profile.experience:
        for sk in exp.skills:
            canon, syn_note = _canonicalize_skill_name(sk, scoring_config.skill_aliases)
            project_skills.add(canon)
            evs = skill_evidence.setdefault(canon, [])
            if exp.id not in evs:
                evs.append(exp.id)
            if syn_note and syn_note not in synonym_matches:
                synonym_matches.append(syn_note)

    coursework_text = " ".join(profile.coursework).lower()
    jd_complete = bool(getattr(extraction, "jd_complete", False) or len(job.jd_text.strip()) >= 120)
    ext_source = str(getattr(extraction, "source", "deterministic_rules"))

    evidence_pairs: list[EvidencePair] = []
    matched_skills: list[str] = []
    missing_required: list[str] = []
    jd_matched_evidence_ids: list[str] = []
    req_points = 0.0

    for idx, group in enumerate(required_groups, start=1):
        best_alt: str | None = None
        best_pts = -1.0
        best_evs: list[str] = []
        for alt in group:
            canon, _ = _canonicalize_skill_name(alt, scoring_config.skill_aliases)
            lvl = skill_levels.get(canon)
            evs = list(skill_evidence.get(canon, []))
            if coursework_text and canon in coursework_text:
                cw_id = f"coursework:{canon}"
                if cw_id not in evs:
                    evs.append(cw_id)
            pts = 1.0 if lvl == "ready" else (0.5 if lvl == "learning" else 0.0)
            if lvl is None and evs:
                pts = 0.5
            if pts > best_pts:
                best_pts = pts
                best_alt = alt
                best_evs = evs

        req_label = " OR ".join(group)
        if best_pts >= 1.0 and best_alt is not None:
            req_points += 1.0
            matched_skills.append(best_alt)
            for eid in best_evs:
                if eid not in jd_matched_evidence_ids:
                    jd_matched_evidence_ids.append(eid)
            evidence_pairs.append(
                EvidencePair(
                    requirement_id=f"r{idx}",
                    requirement=req_label,
                    match_state="matched",
                    candidate_evidence_ids=best_evs,
                )
            )
        elif best_pts >= 0.5 and best_alt is not None:
            req_points += 0.5
            matched_skills.append(best_alt)
            for eid in best_evs:
                if eid not in jd_matched_evidence_ids:
                    jd_matched_evidence_ids.append(eid)
            evidence_pairs.append(
                EvidencePair(
                    requirement_id=f"r{idx}",
                    requirement=req_label,
                    match_state="partial",
                    candidate_evidence_ids=best_evs,
                )
            )
        else:
            missing_required.append(req_label)
            evidence_pairs.append(
                EvidencePair(
                    requirement_id=f"r{idx}",
                    requirement=req_label,
                    match_state="missing",
                )
            )

    missing_preferred: list[str] = []
    pref_points = 0.0
    for idx, pref in enumerate(preferred_skills, start=1):
        canon, _ = _canonicalize_skill_name(pref, scoring_config.skill_aliases)
        lvl = skill_levels.get(canon)
        evs = list(skill_evidence.get(canon, []))
        if lvl == "ready":
            pref_points += 1.0
            if pref not in matched_skills:
                matched_skills.append(pref)
            for eid in evs:
                if eid not in jd_matched_evidence_ids:
                    jd_matched_evidence_ids.append(eid)
            evidence_pairs.append(
                EvidencePair(
                    requirement_id=f"p{idx}",
                    requirement=pref,
                    match_state="matched",
                    candidate_evidence_ids=evs,
                )
            )
        elif lvl == "learning":
            pref_points += 0.5
            if pref not in matched_skills:
                matched_skills.append(pref)
            evidence_pairs.append(
                EvidencePair(
                    requirement_id=f"p{idx}",
                    requirement=pref,
                    match_state="partial",
                    candidate_evidence_ids=evs,
                )
            )
        else:
            missing_preferred.append(pref)
            evidence_pairs.append(
                EvidencePair(
                    requirement_id=f"p{idx}",
                    requirement=pref,
                    match_state="missing",
                )
            )

    # Track per-factor (lower, upper, applicable, known) per §7.2
    w = scoring_config.weights
    factor_intervals: dict[str, tuple[float, float, bool, bool]] = {}

    if required_groups:
        r_ratio = req_points / len(required_groups)
        factor_intervals["required_skills"] = (r_ratio, r_ratio, True, True)
    elif jd_complete:
        factor_intervals["required_skills"] = (0.0, 0.0, False, True)
    else:
        factor_intervals["required_skills"] = (0.0, 1.0, True, False)

    if any(
        b.startswith("experience_years:") or b.startswith("graduation_year:") for b in hard_blockers
    ):
        factor_intervals["experience"] = (0.0, 0.0, True, True)
    elif req_years is not None or _FRESHER_HINT_RE.search(f"{job.title}\n{job.jd_text}"):
        factor_intervals["experience"] = (1.0, 1.0, True, True)
    else:
        factor_intervals["experience"] = (0.0, 1.0, True, False)

    all_jd_skills = required_skills + [s for s in preferred_skills if s not in required_skills]
    responsibilities = list(getattr(extraction, "responsibilities", []) or [])
    if all_jd_skills:
        evidenced = sum(
            1
            for sk in all_jd_skills
            if (
                _canonicalize_skill_name(sk, scoring_config.skill_aliases)[0] in project_skills
                or bool(
                    skill_evidence.get(
                        _canonicalize_skill_name(sk, scoring_config.skill_aliases)[0]
                    )
                )
                or (
                    coursework_text
                    and _canonicalize_skill_name(sk, scoring_config.skill_aliases)[0]
                    in coursework_text
                )
            )
        )
        p_ratio = evidenced / len(all_jd_skills)
        factor_intervals["projects_domain"] = (p_ratio, p_ratio, True, True)
    elif responsibilities or jd_complete:
        proj_blob = " ".join(
            f"{p.title} {p.summary or ''} {' '.join(p.skills)}" for p in profile.projects
        ).lower()
        cw_blob = f"{proj_blob} {coursework_text}"
        hits = sum(
            1
            for resp in responsibilities
            if any(tok in cw_blob for tok in re.findall(r"[a-z]{4,}", resp.lower()))
        )
        if responsibilities:
            p_ratio = hits / len(responsibilities)
            factor_intervals["projects_domain"] = (p_ratio, p_ratio, True, True)
        else:
            factor_intervals["projects_domain"] = (0.0, 0.0, False, True)
    else:
        factor_intervals["projects_domain"] = (0.0, 1.0, True, False)

    role_text = f"{job.title} {job.jd_text[:500]}".lower()
    if any(b.startswith("avoid_role:") for b in hard_blockers):
        factor_intervals["role_preference"] = (0.0, 0.0, True, True)
    elif any(
        fam.replace("_", " ").lower() in role_text
        or any(part in role_text for part in fam.lower().split("_"))
        for fam in profile.preferences.role_families
    ):
        factor_intervals["role_preference"] = (1.0, 1.0, True, True)
    elif profile.preferences.role_families and job.title.strip():
        factor_intervals["role_preference"] = (0.3, 0.3, True, True)
    else:
        factor_intervals["role_preference"] = (0.0, 1.0, True, False)

    pref_locations = [loc.strip().lower() for loc in profile.preferences.locations]
    job_loc = (job.location or "").strip().lower()
    if job.remote_type == "remote" and (
        "remote" in pref_locations or "remote" in profile.preferences.remote_preferences
    ):
        factor_intervals["location_work"] = (1.0, 1.0, True, True)
    elif job_loc and any(loc in job_loc for loc in pref_locations if loc != "remote"):
        factor_intervals["location_work"] = (1.0, 1.0, True, True)
    elif not job_loc and job.remote_type == "unknown":
        factor_intervals["location_work"] = (0.0, 1.0, True, False)
        if "location" not in unknowns:
            unknowns.append("location")
    else:
        factor_intervals["location_work"] = (0.2, 0.2, True, True)

    if preferred_skills:
        pr_ratio = pref_points / len(preferred_skills)
        factor_intervals["preferred_skills"] = (pr_ratio, pr_ratio, True, True)
    elif jd_complete:
        factor_intervals["preferred_skills"] = (0.0, 0.0, False, True)
    else:
        factor_intervals["preferred_skills"] = (0.0, 1.0, True, False)

    f_low, f_high, f_known = _freshness_interval(job.posted_at, eval_now)
    factor_intervals["freshness"] = (f_low, f_high, True, f_known)

    weight_map = {
        "required_skills": w.required_skills,
        "experience": w.experience,
        "projects_domain": w.projects_domain,
        "role_preference": w.role_preference,
        "location_work": w.location_work,
        "preferred_skills": w.preferred_skills,
        "freshness": w.freshness,
    }
    applicable_weight = sum(
        weight_map[k] for k, (_l, _u, app, _k) in factor_intervals.items() if app
    )
    known_weight = sum(
        weight_map[k] for k, (_l, _u, app, known) in factor_intervals.items() if app and known
    )
    if applicable_weight <= 0:
        fit_lower = 0
        fit_upper = 0
        evidence_coverage = 0.0
    else:
        lower_sum = sum(
            low * weight_map[k] for k, (low, _u, app, _k) in factor_intervals.items() if app
        )
        upper_sum = sum(
            high * weight_map[k] for k, (_l, high, app, _k) in factor_intervals.items() if app
        )
        fit_lower = max(0, min(100, round((lower_sum / applicable_weight) * 100)))
        fit_upper = max(0, min(100, round((upper_sum / applicable_weight) * 100)))
        evidence_coverage = round(known_weight / applicable_weight, 4)

    score = round((fit_lower + fit_upper) / 2)
    score_status: Literal["complete", "provisional"] = (
        "complete" if fit_lower == fit_upper and evidence_coverage == 1.0 else "provisional"
    )
    high_fit = (eligibility != "ineligible") and fit_lower >= 75 and evidence_coverage >= 0.8

    factors = {
        k: round((low + high) / 2, 4) if app else -1.0
        for k, (low, high, app, _k) in factor_intervals.items()
    }

    (
        resume_scores,
        recommended_resume_id,
        runner_up_resume_id,
        resume_details,
        missing_master,
    ) = compare_resumes_detailed(
        profile.resumes,
        required_groups=required_groups,
        preferred_skills=preferred_skills,
        skill_aliases=scoring_config.skill_aliases,
        jd_matched_evidence_ids=jd_matched_evidence_ids,
        master_matched_skills=matched_skills,
        jd_complete=jd_complete,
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
    elif recommended_resume_id is None:
        rationale_parts.append("Resume recommendation unavailable (no reviewed resume exists).")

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
        fit_lower=fit_lower,
        fit_upper=fit_upper,
        evidence_coverage=evidence_coverage,
        score_status=score_status,
        high_fit=high_fit,
        evidence_pairs=evidence_pairs,
        synonym_matches=synonym_matches,
        resume_scores=resume_scores,
        recommended_resume_id=recommended_resume_id,
        runner_up_resume_id=runner_up_resume_id,
        resume_details=resume_details,
        missing_from_recommended_resume=missing_master,
        queue_state=queue_state,
        extraction_source=ext_source,
        rationale=" ".join(rationale_parts),
        profile_version=profile.profile_version,
        scoring_version=scoring_config.scoring_version,
    )
