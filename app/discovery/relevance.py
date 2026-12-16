"""Phase 1C batched semantic relevance screening, evidence verification, and backlog tracking."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.discovery.planner import SanitizedSearchProfile, build_sanitized_search_profile
from app.models import Job, RelevanceResult, utc_now
from app.profile import CandidateProfile
from app.settings import AppSettings

CLASSIFIER_VERSION = "relevance_v1"
DEFAULT_BATCH_SIZE = 5
MAX_EXCERPT_CHARS = 1500

RelevanceLabel = Literal["relevant", "uncertain", "unlikely", "not_screened"]

_EXPERIENCE_YEARS_RE = re.compile(
    r"\b(\d{1,2})\s*(?:\+|to|-)\s*(?:\d{1,2}\s*)?years?\b|\bminimum\s+(\d{1,2})\s*years?\b",
    re.I,
)
_ENTRY_LEVEL_HINT_RE = re.compile(
    r"\b(?:intern|internship|fresher|entry[- ]level|new grad|graduate|junior|"
    r"0[- ]1\s*years?|0[- ]2\s*years?)\b",
    re.I,
)


class ScreeningBatchJobInput(BaseModel):
    """Public-only job summary passed into a relevance screening batch."""

    model_config = ConfigDict(extra="forbid")

    job_id: int
    title: str
    company: str
    location: str | None = None
    jd_excerpt: str = ""


class RelevanceItemOutput(BaseModel):
    """Single job classification proposed by an LLM relevance classifier."""

    model_config = ConfigDict(extra="forbid")

    job_id: int
    relevance: Literal["relevant", "uncertain", "unlikely"]
    role_family: str | None = None
    evidence_snippets: list[str] = Field(default_factory=list, max_length=10)
    required_skills: list[str] = Field(default_factory=list, max_length=30)
    preferred_skills: list[str] = Field(default_factory=list, max_length=30)
    explanation: str = Field(min_length=1, max_length=400)


class RelevanceBatchResponse(BaseModel):
    """Batch JSON envelope returned by a relevance classifier provider."""

    model_config = ConfigDict(extra="forbid")

    items: list[RelevanceItemOutput] = Field(default_factory=list)


class StoredRelevanceEvidence(BaseModel):
    """Persisted public screening facts and evidence for Phase 1C and Phase 2 reuse."""

    model_config = ConfigDict(extra="forbid")

    evidence_snippets: list[str] = Field(default_factory=list)
    required_skills: list[str] = Field(default_factory=list)
    preferred_skills: list[str] = Field(default_factory=list)
    confirmed_blockers: list[str] = Field(default_factory=list)
    explanation: str = ""
    source: Literal["llm_verified", "rules_fallback", "missing_jd", "budget_exhausted"]


class RelevanceClassifierProvider(Protocol):
    """Minimal interface for local or opt-in sanitized cloud batched relevance classifiers."""

    def classify_batch_json(
        self,
        *,
        sanitized_profile: SanitizedSearchProfile,
        jobs: list[ScreeningBatchJobInput],
    ) -> str:
        """Return JSON conforming to RelevanceBatchResponse without tool calls."""
        ...


@dataclass(slots=True)
class ScreeningCoverageSummary:
    """Coverage and backlog counts after a screening pass."""

    total_active_jobs: int = 0
    screened_from_cache: int = 0
    newly_screened: int = 0
    relevant: int = 0
    uncertain: int = 0
    unlikely: int = 0
    not_screened: int = 0
    batches_used: int = 0
    degraded_mode: bool = False
    stop_reason: str | None = None


def _confirm_hard_blockers(
    title: str, jd_text: str, sanitized: SanitizedSearchProfile
) -> list[str]:
    blockers: list[str] = []
    combined = f"{title}\n{jd_text}".lower()
    for avoided in sanitized.avoid_roles:
        token = avoided.replace("_", " ").strip().lower()
        if token and token in title.lower():
            blockers.append(f"avoid_role:{avoided}")

    # Only treat required years as a confirmed blocker if JD has no entry-level contradiction.
    if jd_text.strip() and not _ENTRY_LEVEL_HINT_RE.search(combined):
        match = _EXPERIENCE_YEARS_RE.search(jd_text)
        if match:
            years = int(match.group(1) or match.group(2))
            if years > sanitized.max_required_experience_years:
                blockers.append(f"experience_years:{years}+")
    return blockers


def classify_job_rules(
    job: Job, sanitized: SanitizedSearchProfile
) -> tuple[RelevanceLabel, str | None, StoredRelevanceEvidence]:
    """Conservative offline/fallback classifier using title and JD evidence together."""
    jd_text = (job.jd_text or "").strip()
    if len(jd_text) < 20:
        return (
            "uncertain",
            None,
            StoredRelevanceEvidence(
                explanation="JD text is missing or too short for reliable screening.",
                source="missing_jd",
            ),
        )

    blockers = _confirm_hard_blockers(job.title, jd_text, sanitized)
    if blockers:
        return (
            "unlikely",
            None,
            StoredRelevanceEvidence(
                confirmed_blockers=blockers,
                explanation=f"Confirmed hard blocker(s): {', '.join(blockers)}.",
                source="rules_fallback",
            ),
        )

    combined_low = f"{job.title}\n{jd_text}".lower()
    matched_skills = [
        sk
        for sk in sanitized.skill_names
        if re.search(rf"(?<![A-Za-z0-9_]){re.escape(sk.lower())}(?![A-Za-z0-9_])", combined_low)
    ]
    matched_family = next(
        (
            fam
            for fam in sanitized.role_families
            if any(
                re.search(
                    rf"(?<![A-Za-z0-9_]){re.escape(part)}(?![A-Za-z0-9_])",
                    combined_low,
                )
                for part in fam.lower().split("_")
                if part
            )
        ),
        None,
    )

    if matched_skills or matched_family:
        return (
            "relevant",
            matched_family,
            StoredRelevanceEvidence(
                evidence_snippets=[jd_text[:160]],
                required_skills=matched_skills,
                explanation=(
                    f"JD matches {len(matched_skills)} target skill(s)"
                    f"{f' and role family {matched_family}' if matched_family else ''}."
                ),
                source="rules_fallback",
            ),
        )

    return (
        "uncertain",
        None,
        StoredRelevanceEvidence(
            explanation="No clear hard blocker or direct skill keyword overlap; keep for review.",
            source="rules_fallback",
        ),
    )


def _verify_item_evidence(item: RelevanceItemOutput, job: Job) -> tuple[bool, list[str]]:
    source_text = f"{job.title}\n{job.jd_text}".lower()
    verified: list[str] = []
    for snippet in item.evidence_snippets:
        cleaned = snippet.strip()
        if not cleaned:
            continue
        if cleaned.lower() not in source_text:
            return False, []
        verified.append(cleaned)
    if item.relevance == "relevant" and not verified:
        return False, []
    return True, verified


def _upsert_relevance_row(
    session: Session,
    *,
    job: Job,
    profile_version: int,
    classifier_version: str,
    relevance: RelevanceLabel,
    role_family: str | None,
    evidence: StoredRelevanceEvidence,
) -> None:
    existing = session.scalar(
        select(RelevanceResult).where(
            RelevanceResult.job_id == job.id,
            RelevanceResult.jd_hash == job.jd_hash,
            RelevanceResult.search_profile_version == profile_version,
            RelevanceResult.classifier_version == classifier_version,
        )
    )
    ev_json = evidence.model_dump_json()
    if existing is not None:
        existing.relevance = relevance
        existing.role_family = role_family
        existing.evidence_json = ev_json
    else:
        session.add(
            RelevanceResult(
                job_id=job.id,
                jd_hash=job.jd_hash,
                search_profile_version=profile_version,
                classifier_version=classifier_version,
                relevance=relevance,
                role_family=role_family,
                evidence_json=ev_json,
                created_at=utc_now(),
            )
        )


def screen_active_jobs(
    *,
    settings: AppSettings,
    session_factory: sessionmaker[Session],
    profile: CandidateProfile,
    local_provider: RelevanceClassifierProvider | None = None,
    cloud_provider: RelevanceClassifierProvider | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    remaining_budget: int = 10,
    classifier_version: str = CLASSIFIER_VERSION,
) -> ScreeningCoverageSummary:
    """Screen active uncached jobs in batches with evidence checks and backlog preservation."""
    sanitized = build_sanitized_search_profile(profile)
    summary = ScreeningCoverageSummary()

    chosen_provider: RelevanceClassifierProvider | None = None
    if settings.enable_local_llm and local_provider is not None:
        chosen_provider = local_provider
    elif (
        settings.enable_public_llm
        and settings.enable_sanitized_cloud_planning
        and cloud_provider is not None
    ):
        chosen_provider = cloud_provider

    with session_factory.begin() as session:
        active_jobs = session.scalars(
            select(Job).where(Job.active.is_(True)).order_by(Job.id)
        ).all()
        summary.total_active_jobs = len(active_jobs)

        to_screen: list[Job] = []
        for job in active_jobs:
            cached = session.scalar(
                select(RelevanceResult).where(
                    RelevanceResult.job_id == job.id,
                    RelevanceResult.jd_hash == job.jd_hash,
                    RelevanceResult.search_profile_version == profile.profile_version,
                    RelevanceResult.classifier_version == classifier_version,
                )
            )
            if cached is not None and cached.relevance != "not_screened":
                summary.screened_from_cache += 1
                continue
            to_screen.append(job)

        if chosen_provider is None:
            summary.degraded_mode = True
            for job in to_screen:
                rel, fam, ev = classify_job_rules(job, sanitized)
                _upsert_relevance_row(
                    session,
                    job=job,
                    profile_version=profile.profile_version,
                    classifier_version=classifier_version,
                    relevance=rel,
                    role_family=fam,
                    evidence=ev,
                )
                summary.newly_screened += 1
        else:
            budget_left = remaining_budget
            for idx in range(0, len(to_screen), batch_size):
                batch_jobs = to_screen[idx : idx + batch_size]

                # Missing JDs stay uncertain locally without spending model calls.
                model_candidates: list[Job] = []
                for job in batch_jobs:
                    if len((job.jd_text or "").strip()) < 20:
                        rel, fam, ev = classify_job_rules(job, sanitized)
                        _upsert_relevance_row(
                            session,
                            job=job,
                            profile_version=profile.profile_version,
                            classifier_version=classifier_version,
                            relevance=rel,
                            role_family=fam,
                            evidence=ev,
                        )
                        summary.newly_screened += 1
                    else:
                        model_candidates.append(job)

                if not model_candidates:
                    continue

                if budget_left <= 0:
                    summary.stop_reason = "budget_exhausted"
                    for unscreened in model_candidates:
                        _upsert_relevance_row(
                            session,
                            job=unscreened,
                            profile_version=profile.profile_version,
                            classifier_version=classifier_version,
                            relevance="not_screened",
                            role_family=None,
                            evidence=StoredRelevanceEvidence(
                                explanation="Model request budget exhausted; preserved in backlog.",
                                source="budget_exhausted",
                            ),
                        )
                    continue

                budget_left -= 1
                summary.batches_used += 1
                batch_inputs = [
                    ScreeningBatchJobInput(
                        job_id=j.id,
                        title=j.title,
                        company=j.company,
                        location=j.location,
                        jd_excerpt=j.jd_text[:MAX_EXCERPT_CHARS],
                    )
                    for j in model_candidates
                ]

                parsed_by_id: dict[int, RelevanceItemOutput] = {}
                try:
                    raw_json = chosen_provider.classify_batch_json(
                        sanitized_profile=sanitized,
                        jobs=batch_inputs,
                    )
                    batch_resp = RelevanceBatchResponse.model_validate_json(raw_json)
                    candidate_ids = {j.id for j in model_candidates}
                    for item in batch_resp.items:
                        if item.job_id in candidate_ids and item.job_id not in parsed_by_id:
                            parsed_by_id[item.job_id] = item
                except (ValidationError, ValueError, TimeoutError, OSError):
                    parsed_by_id = {}
                    summary.degraded_mode = True

                for job in model_candidates:
                    item = parsed_by_id.get(job.id)
                    if item is None:
                        _upsert_relevance_row(
                            session,
                            job=job,
                            profile_version=profile.profile_version,
                            classifier_version=classifier_version,
                            relevance="uncertain",
                            role_family=None,
                            evidence=StoredRelevanceEvidence(
                                explanation=(
                                    "Partial or invalid model response; preserved as uncertain."
                                ),
                                source="rules_fallback",
                            ),
                        )
                        summary.newly_screened += 1
                        continue

                    ok_evidence, verified_snippets = _verify_item_evidence(item, job)
                    if not ok_evidence:
                        _upsert_relevance_row(
                            session,
                            job=job,
                            profile_version=profile.profile_version,
                            classifier_version=classifier_version,
                            relevance="uncertain",
                            role_family=item.role_family,
                            evidence=StoredRelevanceEvidence(
                                explanation=(
                                    "Model evidence could not be verified in JD; marked uncertain."
                                ),
                                source="rules_fallback",
                            ),
                        )
                        summary.newly_screened += 1
                        continue

                    blockers = _confirm_hard_blockers(job.title, job.jd_text, sanitized)
                    final_rel: RelevanceLabel = "unlikely" if blockers else item.relevance
                    _upsert_relevance_row(
                        session,
                        job=job,
                        profile_version=profile.profile_version,
                        classifier_version=classifier_version,
                        relevance=final_rel,
                        role_family=item.role_family,
                        evidence=StoredRelevanceEvidence(
                            evidence_snippets=verified_snippets,
                            required_skills=item.required_skills,
                            preferred_skills=item.preferred_skills,
                            confirmed_blockers=blockers,
                            explanation=item.explanation,
                            source="llm_verified",
                        ),
                    )
                    summary.newly_screened += 1

        session.flush()
        for job in active_jobs:
            latest = session.scalar(
                select(RelevanceResult).where(
                    RelevanceResult.job_id == job.id,
                    RelevanceResult.jd_hash == job.jd_hash,
                    RelevanceResult.search_profile_version == profile.profile_version,
                    RelevanceResult.classifier_version == classifier_version,
                )
            )
            state = latest.relevance if latest is not None else "not_screened"
            if state == "relevant":
                summary.relevant += 1
            elif state == "uncertain":
                summary.uncertain += 1
            elif state == "unlikely":
                summary.unlikely += 1
            else:
                summary.not_screened += 1

    return summary


def get_latest_relevance_facts(
    session: Session,
    job_id: int,
    jd_hash: str,
) -> tuple[str, StoredRelevanceEvidence] | None:
    """Return latest cached Phase 1C screening state and verified public facts for a job."""
    row = session.scalar(
        select(RelevanceResult)
        .where(RelevanceResult.job_id == job_id, RelevanceResult.jd_hash == jd_hash)
        .order_by(RelevanceResult.created_at.desc(), RelevanceResult.id.desc())
    )
    if row is None or row.relevance == "not_screened":
        return None
    try:
        evidence = StoredRelevanceEvidence.model_validate_json(row.evidence_json)
    except ValidationError:
        return None
    return row.relevance, evidence
