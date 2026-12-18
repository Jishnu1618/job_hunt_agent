"""Candidate profile and local resume inventory validation."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.settings import AppSettings

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ProfileIdentity(BaseModel):
    """Candidate identity metadata kept separate from public cloud payloads."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    email: str = Field(min_length=3)
    phone: str | None = None
    work_authorization: str | None = None
    notice_period_days: int | None = Field(default=None, ge=0)
    expected_salary_text: str | None = None
    portfolio_url: str | None = None
    address_line: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: str | None = None
    linkedin_url: str | None = None
    github_url: str | None = None
    highest_degree: str | None = None
    gpa_text: str | None = None


class ProfileEducation(BaseModel):
    """Candidate education record."""

    model_config = ConfigDict(extra="forbid")

    degree: str = Field(default="Unspecified", min_length=1)
    graduation_year: int | None = Field(default=None, ge=1980, le=2050)
    field_of_study: str | None = None


class ProfilePreferences(BaseModel):
    """Job search preferences used for deterministic eligibility and ranking."""

    model_config = ConfigDict(extra="forbid")

    role_families: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    employment_types: list[str] = Field(default_factory=list)
    max_required_experience_years: int = Field(default=0, ge=0, le=50)
    avoid_roles: list[str] = Field(default_factory=list)
    remote_preferences: list[Literal["remote", "hybrid", "onsite"]] = Field(default_factory=list)


class ProfileSkill(BaseModel):
    """Candidate skill with readiness tier and grounded evidence IDs."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    level: Literal["ready", "learning", "avoid"]
    evidence: list[str] = Field(default_factory=list)


class ProfileProject(BaseModel):
    """Verified project evidence entry."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    skills: list[str] = Field(default_factory=list)
    summary: str | None = None


class ProfileExperience(BaseModel):
    """Optional verified employment or internship experience entry."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    company: str = Field(min_length=1)
    title: str = Field(min_length=1)
    months: int = Field(ge=0, le=600)
    skills: list[str] = Field(default_factory=list)


class ResumeInventoryItem(BaseModel):
    """Metadata for one local PDF resume variant."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    version: str = Field(min_length=1)
    local_path: str = Field(min_length=1)
    sha256: str | None = None
    skill_tags: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    active: bool = True

    @field_validator("sha256")
    @classmethod
    def _validate_sha256_format(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        if not _SHA256_RE.match(normalized):
            raise ValueError("sha256 must be a 64-character lowercase hex digest")
        return normalized


class CandidateProfile(BaseModel):
    """Validated local candidate profile JSON contract."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    profile_version: int = Field(ge=1)
    identity: ProfileIdentity
    education: ProfileEducation
    preferences: ProfilePreferences
    skills: list[ProfileSkill] = Field(default_factory=list)
    projects: list[ProfileProject] = Field(default_factory=list)
    experience: list[ProfileExperience] = Field(default_factory=list)
    coursework: list[str] = Field(default_factory=list)
    resumes: list[ResumeInventoryItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_uniqueness(self) -> CandidateProfile:
        seen_skills: set[str] = set()
        for skill in self.skills:
            key = skill.name.strip().lower()
            if key in seen_skills:
                raise ValueError(f"Duplicate skill name in profile: {skill.name}")
            seen_skills.add(key)

        seen_projects: set[str] = set()
        for project in self.projects:
            if project.id in seen_projects:
                raise ValueError(f"Duplicate project id in profile: {project.id}")
            seen_projects.add(project.id)

        seen_experience: set[str] = set()
        for exp in self.experience:
            if exp.id in seen_experience:
                raise ValueError(f"Duplicate experience id in profile: {exp.id}")
            seen_experience.add(exp.id)

        seen_resume_ids: set[str] = set()
        seen_label_versions: set[tuple[str, str]] = set()
        for resume in self.resumes:
            if resume.id in seen_resume_ids:
                raise ValueError(f"Duplicate resume id in profile: {resume.id}")
            seen_resume_ids.add(resume.id)

            pair = (resume.label.strip().lower(), resume.version.strip().lower())
            if pair in seen_label_versions:
                raise ValueError(
                    f"Duplicate resume label/version pair: {resume.label} {resume.version}"
                )
            seen_label_versions.add(pair)

        return self


@dataclass(slots=True)
class ProfileValidationResult:
    """Structured result from validating a candidate profile and its resume files."""

    valid: bool
    profile: CandidateProfile | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def compute_file_sha256(file_path: Path) -> str:
    """Compute lowercase SHA-256 hex digest for a local file."""
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_resume_path(raw_path: str, resumes_dir: Path) -> Path:
    """Resolve a resume path relative to resumes_dir while blocking directory traversal."""
    candidate_raw = Path(raw_path)
    if ".." in candidate_raw.parts:
        raise ValueError(f"Resume path must not contain '..': {raw_path}")

    resolved_dir = resumes_dir.resolve()
    resolved_target = (
        candidate_raw.resolve()
        if candidate_raw.is_absolute()
        else (resolved_dir / candidate_raw).resolve()
    )
    if resolved_target == resolved_dir or not resolved_target.is_relative_to(resolved_dir):
        raise ValueError(f"Resume path must stay inside resumes_dir ({resolved_dir}): {raw_path}")
    return resolved_target


def _validate_resume_item(
    item: ResumeInventoryItem, resumes_dir: Path
) -> tuple[list[str], list[str]]:
    """Validate one resume inventory item against the local filesystem."""
    errors: list[str] = []
    warnings: list[str] = []

    try:
        resolved_path = resolve_resume_path(item.local_path, resumes_dir)
    except ValueError as exc:
        errors.append(f"resume '{item.id}': {exc}")
        return errors, warnings

    if resolved_path.suffix.lower() != ".pdf":
        errors.append(f"resume '{item.id}': file must have .pdf extension ({resolved_path.name})")
        return errors, warnings

    if not resolved_path.exists():
        warnings.append(f"resume '{item.id}': missing local PDF ({resolved_path.name})")
        return errors, warnings

    if not resolved_path.is_file():
        errors.append(f"resume '{item.id}': path is not a regular file ({resolved_path.name})")
        return errors, warnings

    try:
        with resolved_path.open("rb") as handle:
            header = handle.read(5)
    except OSError as exc:
        errors.append(f"resume '{item.id}': unable to read PDF ({exc})")
        return errors, warnings

    if header != b"%PDF-":
        errors.append(f"resume '{item.id}': file is not a valid PDF ({resolved_path.name})")
        return errors, warnings

    actual_sha = compute_file_sha256(resolved_path)
    if item.sha256 is None:
        warnings.append(
            f"resume '{item.id}': sha256 not set in profile (actual {actual_sha[:12]}...)"
        )
    elif item.sha256 != actual_sha:
        errors.append(
            f"resume '{item.id}': sha256 mismatch for {resolved_path.name} "
            f"(expected {item.sha256[:12]}..., got {actual_sha[:12]}...)"
        )

    return errors, warnings


def validate_profile_data(raw_data: object, resumes_dir: Path) -> ProfileValidationResult:
    """Validate parsed profile data and verify referenced local resume PDFs."""
    errors: list[str] = []
    warnings: list[str] = []

    try:
        profile = CandidateProfile.model_validate(raw_data)
    except ValidationError as exc:
        for err in exc.errors():
            loc = ".".join(str(part) for part in err["loc"])
            errors.append(f"{loc}: {err['msg']}" if loc else err["msg"])
        return ProfileValidationResult(valid=False, profile=None, errors=errors, warnings=warnings)

    known_evidence_ids = {p.id for p in profile.projects} | {e.id for e in profile.experience}
    for skill in profile.skills:
        if skill.level == "ready" and not skill.evidence:
            warnings.append(f"skill '{skill.name}' is 'ready' with no verified evidence")
        for ev in skill.evidence:
            if ev not in known_evidence_ids:
                warnings.append(f"skill '{skill.name}' references unknown evidence id '{ev}'")

    for resume in profile.resumes:
        item_errors, item_warnings = _validate_resume_item(resume, resumes_dir)
        errors.extend(item_errors)
        warnings.extend(item_warnings)

    return ProfileValidationResult(
        valid=len(errors) == 0,
        profile=profile if len(errors) == 0 else None,
        errors=errors,
        warnings=warnings,
    )


def validate_profile_file(profile_path: Path, resumes_dir: Path) -> ProfileValidationResult:
    """Load and validate a candidate profile JSON file from disk."""
    if not profile_path.is_file():
        return ProfileValidationResult(
            valid=False,
            errors=[f"Profile file not found: {profile_path}"],
        )

    try:
        raw_text = profile_path.read_text(encoding="utf-8")
        raw_data = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        return ProfileValidationResult(
            valid=False,
            errors=[f"Failed to read or parse profile JSON: {exc}"],
        )

    return validate_profile_data(raw_data, resumes_dir=resumes_dir)


def validate_settings_profile(settings: AppSettings) -> ProfileValidationResult:
    """Validate the profile and resume inventory configured in AppSettings."""
    if settings.profile_path is None:
        return ProfileValidationResult(valid=False, errors=["profile_path is not configured"])
    return validate_profile_file(settings.profile_path, resumes_dir=settings.resumes_dir)


def save_profile_atomic(profile: CandidateProfile, profile_path: Path) -> None:
    """Atomically write a validated candidate profile JSON file."""
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = profile_path.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(profile.model_dump(mode="json", exclude_none=True), indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp_path, profile_path)
