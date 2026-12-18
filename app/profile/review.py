"""Profile source persistence, conflict detection, evidence review, snapshots, and deletion."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.llm import LLMProvider
from app.models import JobScore, ProfileEvidence, ProfileSource, ProfileVersion, Resume, utc_now
from app.profile.ingestion import (
    DocumentParseResult,
    SourceType,
    extract_claims_with_optional_llm,
    fetch_github_public_repo,
    fetch_public_portfolio_url,
    parse_local_source,
)
from app.profile.validator import (
    CandidateProfile,
    ProfileEducation,
    ProfileExperience,
    ProfileIdentity,
    ProfilePreferences,
    ProfileProject,
    ProfileSkill,
    ResumeInventoryItem,
)

VerificationStatus = Literal["proposed", "verified", "conflicting", "rejected", "stale"]


@dataclass(slots=True)
class ImportSourceReport:
    """Outcome of importing and extracting claims from one candidate source."""

    source_id: int
    source_type: str
    label: str
    version: int
    import_status: str
    reused_unchanged: bool
    proposed_count: int
    conflicting_count: int
    warning: str | None = None


@dataclass(slots=True)
class ProfileSnapshotSummary:
    """Master-profile verified snapshot plus independent per-resume coverage comparison."""

    version_number: int
    education: list[dict[str, object]] = field(default_factory=list)
    skills: list[dict[str, object]] = field(default_factory=list)
    projects: list[str] = field(default_factory=list)
    experience: list[dict[str, object]] = field(default_factory=list)
    coursework: list[str] = field(default_factory=list)
    master_verified_skills: list[str] = field(default_factory=list)
    resume_coverage: dict[str, list[str]] = field(default_factory=dict)
    missing_from_resumes: dict[str, list[str]] = field(default_factory=dict)


def _flag_education_conflicts(session: Session) -> int:
    """Mark conflicting graduation_year education claims across active sources."""
    active_edu = session.scalars(
        select(ProfileEvidence)
        .join(ProfileSource, ProfileEvidence.source_id == ProfileSource.id)
        .where(
            ProfileSource.import_status != "deleted",
            ProfileEvidence.fact_type == "education",
            ProfileEvidence.verification_status.in_(["proposed", "verified", "conflicting"]),
        )
    ).all()

    years_seen: dict[int, list[ProfileEvidence]] = {}
    for row in active_edu:
        try:
            meta = json.loads(row.metadata_json)
        except ValueError:
            meta = {}
        yr = meta.get("graduation_year")
        if isinstance(yr, int):
            years_seen.setdefault(yr, []).append(row)

    if len(years_seen) <= 1:
        return 0

    conflicts_marked = 0
    for rows in years_seen.values():
        for row in rows:
            if row.verification_status != "conflicting":
                row.verification_status = "conflicting"
                conflicts_marked += 1
    return conflicts_marked


def import_profile_source(
    session_factory: sessionmaker[Session],
    *,
    source_type: SourceType,
    label: str,
    local_path: Path | None = None,
    url: str | None = None,
    local_llm: LLMProvider | None = None,
    client=None,
    resolver=None,
) -> ImportSourceReport:
    """Ingest a candidate source, detect changes/conflicts, and persist proposed evidence."""
    cleaned_label = label.strip()
    if not cleaned_label:
        raise ValueError("label must not be empty")

    if local_path is not None:
        local_ref = str(local_path.resolve())
        parse_res: DocumentParseResult = parse_local_source(source_type, local_path)
    elif url is not None:
        local_ref = url.strip()
        if source_type == "github":
            parse_res = fetch_github_public_repo(local_ref, client=client, resolver=resolver)
        elif source_type == "portfolio":
            parse_res = fetch_public_portfolio_url(local_ref, client=client, resolver=resolver)
        else:
            raise ValueError(
                f"URL import is only supported for github/portfolio, not {source_type}"
            )
    else:
        raise ValueError("Provide either local_path or url to import a profile source")

    claims = extract_claims_with_optional_llm(
        source_type, cleaned_label, parse_res, local_llm=local_llm
    )

    with session_factory.begin() as session:
        existing_versions = session.scalars(
            select(ProfileSource)
            .where(
                ProfileSource.source_type == source_type,
                ProfileSource.label == cleaned_label,
                ProfileSource.import_status != "deleted",
            )
            .order_by(ProfileSource.version.desc())
        ).all()

        if existing_versions and existing_versions[0].content_hash == parse_res.content_hash:
            latest = existing_versions[0]
            ev_count = len(
                session.scalars(
                    select(ProfileEvidence.id).where(ProfileEvidence.source_id == latest.id)
                ).all()
            )
            return ImportSourceReport(
                source_id=latest.id,
                source_type=latest.source_type,
                label=latest.label,
                version=latest.version,
                import_status=latest.import_status,
                reused_unchanged=True,
                proposed_count=ev_count,
                conflicting_count=0,
                warning=parse_res.warning,
            )

        next_version = (existing_versions[0].version + 1) if existing_versions else 1
        for prior in existing_versions:
            for prior_ev in prior.evidence_items:
                if prior_ev.verification_status in {"proposed", "verified", "conflicting"}:
                    prior_ev.verification_status = "stale"

        source_row = ProfileSource(
            source_type=source_type,
            label=cleaned_label,
            local_reference=local_ref,
            content_hash=parse_res.content_hash,
            version=next_version,
            import_status=parse_res.import_status,
            created_at=utc_now(),
        )
        session.add(source_row)
        session.flush()

        for claim in claims:
            session.add(
                ProfileEvidence(
                    source_id=source_row.id,
                    fact_type=claim.fact_type,
                    fact_value=claim.fact_value,
                    context=claim.context,
                    locator=claim.locator,
                    excerpt=claim.excerpt,
                    metadata_json=json.dumps(claim.metadata, sort_keys=True),
                    verification_status="proposed",
                    created_at=utc_now(),
                )
            )
        session.flush()

        if source_type == "resume":
            existing_resume = session.scalar(
                select(Resume).where(
                    Resume.label == cleaned_label, Resume.version == f"v{next_version}"
                )
            )
            if existing_resume is None:
                session.add(
                    Resume(
                        label=cleaned_label,
                        version=f"v{next_version}",
                        sha256=parse_res.content_hash,
                        local_path=local_ref,
                        skill_tags_json="[]",
                        active=True,
                        source_id=source_row.id,
                        evidence_ids_json="[]",
                    )
                )

        conflicting_count = _flag_education_conflicts(session)
        return ImportSourceReport(
            source_id=source_row.id,
            source_type=source_row.source_type,
            label=source_row.label,
            version=source_row.version,
            import_status=source_row.import_status,
            reused_unchanged=False,
            proposed_count=len(claims),
            conflicting_count=conflicting_count,
            warning=parse_res.warning,
        )


def list_profile_evidence(
    session_factory: sessionmaker[Session],
    *,
    verification_status: str | None = None,
    source_id: int | None = None,
) -> list[ProfileEvidence]:
    """List extracted profile evidence items ordered by source and ID."""
    with session_factory() as session:
        stmt = select(ProfileEvidence).order_by(ProfileEvidence.source_id, ProfileEvidence.id)
        if verification_status is not None:
            stmt = stmt.where(ProfileEvidence.verification_status == verification_status)
        if source_id is not None:
            stmt = stmt.where(ProfileEvidence.source_id == source_id)
        rows = session.scalars(stmt).all()
        for row in rows:
            session.expunge(row)
        return list(rows)


def _sync_resume_verified_coverage(session: Session, source_id: int) -> None:
    resume_row = session.scalar(select(Resume).where(Resume.source_id == source_id))
    if resume_row is None:
        return
    verified = session.scalars(
        select(ProfileEvidence).where(
            ProfileEvidence.source_id == source_id,
            ProfileEvidence.verification_status == "verified",
        )
    ).all()
    skills = sorted({ev.fact_value for ev in verified if ev.fact_type == "skill"})
    ev_ids = [ev.id for ev in verified]
    resume_row.skill_tags_json = json.dumps(skills)
    resume_row.evidence_ids_json = json.dumps(ev_ids)


def review_evidence(
    session_factory: sessionmaker[Session],
    *,
    approve_ids: list[int] | None = None,
    reject_ids: list[int] | None = None,
    resolve_conflict_keep_id: int | None = None,
) -> dict[str, int]:
    """Approve/reject proposed claims or explicitly resolve a conflicting claim."""
    approved = 0
    rejected = 0
    touched_sources: set[int] = set()

    with session_factory.begin() as session:
        if resolve_conflict_keep_id is not None:
            keep = session.get(ProfileEvidence, resolve_conflict_keep_id)
            if keep is None:
                raise LookupError(f"Evidence #{resolve_conflict_keep_id} not found")
            siblings = session.scalars(
                select(ProfileEvidence).where(
                    ProfileEvidence.fact_type == keep.fact_type,
                    ProfileEvidence.verification_status == "conflicting",
                )
            ).all()
            for sib in siblings:
                touched_sources.add(sib.source_id)
                if sib.id == keep.id:
                    sib.verification_status = "verified"
                    approved += 1
                else:
                    sib.verification_status = "rejected"
                    rejected += 1

        for eid in approve_ids or []:
            row = session.get(ProfileEvidence, eid)
            if row is None:
                raise LookupError(f"Evidence #{eid} not found")
            if row.verification_status == "conflicting":
                raise ValueError(
                    f"Evidence #{eid} is conflicting; resolve conflict explicitly before approving."
                )
            row.verification_status = "verified"
            touched_sources.add(row.source_id)
            approved += 1

        for eid in reject_ids or []:
            row = session.get(ProfileEvidence, eid)
            if row is None:
                raise LookupError(f"Evidence #{eid} not found")
            row.verification_status = "rejected"
            touched_sources.add(row.source_id)
            rejected += 1

        session.flush()
        for src_id in touched_sources:
            _sync_resume_verified_coverage(session, src_id)

    return {"approved": approved, "rejected": rejected}


def build_verified_profile_snapshot(
    session_factory: sessionmaker[Session],
    *,
    preferences: dict[str, object] | None = None,
) -> ProfileSnapshotSummary:
    """Build and persist an immutable ProfileVersion snapshot strictly from verified claims."""
    with session_factory.begin() as session:
        verified = session.scalars(
            select(ProfileEvidence)
            .join(ProfileSource, ProfileEvidence.source_id == ProfileSource.id)
            .where(
                ProfileSource.import_status != "deleted",
                ProfileEvidence.verification_status == "verified",
            )
            .order_by(ProfileEvidence.id)
        ).all()

        skill_contexts: dict[str, set[str]] = {}
        skill_ev_ids: dict[str, list[int]] = {}
        education: list[dict[str, object]] = []
        projects: list[str] = []
        experience: list[dict[str, object]] = []
        coursework: list[str] = []

        for ev in verified:
            if ev.fact_type == "skill":
                skill_contexts.setdefault(ev.fact_value, set()).add(ev.context)
                skill_ev_ids.setdefault(ev.fact_value, []).append(ev.id)
            elif ev.fact_type == "education":
                education.append(
                    {"value": ev.fact_value, "evidence_id": ev.id, "locator": ev.locator}
                )
            elif ev.fact_type == "project" and ev.fact_value not in projects:
                projects.append(ev.fact_value)
            elif ev.fact_type == "experience":
                experience.append(
                    {
                        "value": ev.fact_value,
                        "context": ev.context,
                        "evidence_id": ev.id,
                    }
                )
            elif ev.fact_type == "coursework" and ev.fact_value not in coursework:
                coursework.append(ev.fact_value)

        skills_list = [
            {
                "name": name,
                "contexts": sorted(skill_contexts[name]),
                "evidence_ids": skill_ev_ids[name],
                "status": "verified",
            }
            for name in sorted(skill_contexts)
        ]

        # Independent per-resume coverage comparison vs master profile.
        master_skills = sorted(skill_contexts)
        master_set = set(master_skills)
        resume_coverage: dict[str, list[str]] = {}
        missing_from_resumes: dict[str, list[str]] = {}

        resumes = session.scalars(
            select(Resume).where(Resume.active.is_(True)).order_by(Resume.label, Resume.version)
        ).all()
        for res in resumes:
            key = f"{res.label}:{res.version}"
            tags = sorted(set(json.loads(res.skill_tags_json)))
            resume_coverage[key] = tags
            missing_from_resumes[key] = sorted(master_set - set(tags))

        latest_ver = session.scalar(
            select(ProfileVersion.version_number).order_by(ProfileVersion.version_number.desc())
        )
        next_ver = (latest_ver or 0) + 1

        snapshot_payload = {
            "version_number": next_ver,
            "education": education,
            "skills": skills_list,
            "projects": projects,
            "experience": experience,
            "coursework": coursework,
            "resume_coverage": resume_coverage,
        }
        session.add(
            ProfileVersion(
                version_number=next_ver,
                snapshot_json=json.dumps(snapshot_payload),
                preferences_json=json.dumps(preferences or {}),
                created_at=utc_now(),
            )
        )

        return ProfileSnapshotSummary(
            version_number=next_ver,
            education=education,
            skills=skills_list,
            projects=projects,
            experience=experience,
            coursework=coursework,
            master_verified_skills=master_skills,
            resume_coverage=resume_coverage,
            missing_from_resumes=missing_from_resumes,
        )


def delete_profile_source(session_factory: sessionmaker[Session], source_id: int) -> dict[str, int]:
    """Delete source derivatives, mark linked resume inactive, and invalidate scores."""
    with session_factory.begin() as session:
        src = session.get(ProfileSource, source_id)
        if src is None:
            raise LookupError(f"ProfileSource #{source_id} not found")

        stale_claims = 0
        for ev in src.evidence_items:
            ev.verification_status = "stale"
            stale_claims += 1

        linked_resumes = session.scalars(select(Resume).where(Resume.source_id == source_id)).all()
        for res in linked_resumes:
            res.active = False

        src.import_status = "deleted"
        # Invalidate cached job scores so stale scores are recomputed against updated evidence.
        invalidated_scores = 0
        for score_row in session.scalars(select(JobScore)).all():
            session.delete(score_row)
            invalidated_scores += 1

        return {
            "source_id": source_id,
            "stale_claims": stale_claims,
            "invalidated_scores": invalidated_scores,
        }


def load_candidate_profile_from_snapshot(session: Session) -> CandidateProfile | None:
    """Construct a CandidateProfile from the latest M1 verified ProfileVersion and Resumes."""
    latest = session.scalar(
        select(ProfileVersion).order_by(
            ProfileVersion.version_number.desc(), ProfileVersion.id.desc()
        )
    )
    if latest is None:
        return None

    snap = json.loads(latest.snapshot_json)
    prefs_raw = json.loads(latest.preferences_json or "{}")
    prefs = (
        ProfilePreferences.model_validate(prefs_raw)
        if isinstance(prefs_raw, dict)
        else ProfilePreferences()
    )

    grad_year: int | None = None
    degree = "Unspecified"
    for edu in snap.get("education", []):
        val = str(edu.get("value") or "")
        if val and degree == "Unspecified":
            degree = val
        m = re.search(r"\b(20\d{2}|19\d{2})\b", val)
        if m and grad_year is None:
            yr = int(m.group(1))
            if 1980 <= yr <= 2050:
                grad_year = yr

    skills = [
        ProfileSkill(
            name=str(sk["name"]),
            level="ready",
            evidence=[f"e{eid}" for eid in sk.get("evidence_ids", [])],
        )
        for sk in snap.get("skills", [])
        if isinstance(sk, dict) and sk.get("name")
    ]
    all_verified_skill_names = [sk.name for sk in skills]

    projects = [
        ProfileProject(
            id=f"proj_{idx}",
            title=str(title),
            skills=all_verified_skill_names,
            summary=str(title),
        )
        for idx, title in enumerate(snap.get("projects", []), start=1)
    ]

    # Only verified employment/internship claims populate ProfileExperience (never coursework).
    experiences: list[ProfileExperience] = []
    for idx, exp in enumerate(snap.get("experience", []), start=1):
        if not isinstance(exp, dict):
            continue
        if exp.get("context") not in {"employment", "internship"}:
            continue
        experiences.append(
            ProfileExperience(
                id=f"exp_{idx}",
                company="Verified Experience",
                title=str(exp.get("value") or "Experience"),
                months=6,
                skills=all_verified_skill_names,
            )
        )

    coursework = [str(c) for c in snap.get("coursework", []) if str(c).strip()]

    resumes_rows = session.scalars(
        select(Resume).where(Resume.active.is_(True)).order_by(Resume.label, Resume.version)
    ).all()
    resume_items = [
        ResumeInventoryItem(
            id=f"{res.label}_{res.version}",
            label=res.label,
            version=res.version,
            local_path=res.local_path,
            sha256=res.sha256 if len(res.sha256) == 64 else None,
            skill_tags=json.loads(res.skill_tags_json or "[]"),
            evidence_ids=[
                f"e{eid}" if isinstance(eid, int) else str(eid)
                for eid in json.loads(res.evidence_ids_json or "[]")
            ],
            active=res.active,
        )
        for res in resumes_rows
    ]

    return CandidateProfile(
        schema_version=1,
        profile_version=latest.version_number,
        identity=ProfileIdentity(name="Local Candidate", email="local@verified.invalid"),
        education=ProfileEducation(degree=degree, graduation_year=grad_year),
        preferences=prefs,
        skills=skills,
        projects=projects,
        experience=experiences,
        coursework=coursework,
        resumes=resume_items,
    )
