"""Typed search profile sanitization, search plan generation, validation, and caching."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.discovery.service import DiscoveryRunReport, get_adapter_capabilities, run_discovery
from app.profile import CandidateProfile
from app.schemas import TargetConfig
from app.settings import AppSettings

PLANNER_PROMPT_VERSION = "planner_v1"
MAX_ROLE_ALIASES = 15
MAX_SKILL_QUERIES = 15
MAX_QUERY_LENGTH = 100

_URL_LIKE_RE = re.compile(r"https?://|://", re.I)

_ROLE_FAMILY_ALIASES: dict[str, list[str]] = {
    "backend": [
        "Backend Engineer",
        "Associate Backend Developer",
        "Python API Developer",
        "Software Engineer I",
    ],
    "ai_data": [
        "AI Solutions Engineer",
        "Junior AI Engineer",
        "Junior Data Engineer",
        "Associate ML Engineer",
    ],
    "software": [
        "Software Engineer",
        "Graduate Engineer",
        "Associate Developer",
        "Technology Analyst",
    ],
    "fullstack": [
        "Full-Stack Developer",
        "Associate Full-Stack Engineer",
        "Software Developer",
    ],
}


class SanitizedSearchProfile(BaseModel):
    """Minimized technical search profile safe for local or opt-in previewed cloud planning."""

    model_config = ConfigDict(extra="forbid")

    role_families: list[str] = Field(default_factory=list)
    skill_names: list[str] = Field(default_factory=list)
    max_required_experience_years: int = 0
    graduation_year: int | None = None
    locations: list[str] = Field(default_factory=list)
    employment_types: list[str] = Field(default_factory=list)
    avoid_roles: list[str] = Field(default_factory=list)


class SearchPlanProposal(BaseModel):
    """Structured search plan returned by a manual template or LLM planner."""

    model_config = ConfigDict(extra="forbid")

    role_aliases: list[str] = Field(default_factory=list)
    skill_queries: list[str] = Field(default_factory=list)
    target_ids: list[str] = Field(default_factory=list)
    reason: str = Field(min_length=1, max_length=400)


class ValidatedSearchPlan(BaseModel):
    """Validated, deduplicated search plan bound strictly to approved target IDs."""

    model_config = ConfigDict(extra="forbid")

    role_aliases: list[str]
    skill_queries: list[str]
    target_ids: list[str]
    reason: str
    source: Literal["manual_template", "local_llm", "cloud_sanitized"]
    plan_hash: str
    prompt_version: str = PLANNER_PROMPT_VERSION
    from_cache: bool = False
    warnings: list[str] = Field(default_factory=list)


class SearchPlannerProvider(Protocol):
    """Minimal interface for local or opt-in sanitized cloud search planners."""

    def propose_plan_json(
        self,
        *,
        sanitized_profile: SanitizedSearchProfile,
        approved_target_ids: list[str],
    ) -> str:
        """Return a JSON string conforming to SearchPlanProposal without tool calls."""
        ...


def target_id_for(target: TargetConfig) -> str:
    """Return canonical approved target identifier string for a configured target."""
    return f"{target.provider}:{target.board}"


def build_sanitized_search_profile(
    profile: CandidateProfile,
    *,
    include_graduation_cohort: bool = False,
) -> SanitizedSearchProfile:
    """Extract only technical search preferences; strip identity, projects, and resumes."""
    skills = [s.name.strip() for s in profile.skills if s.level in {"ready", "learning"}]
    return SanitizedSearchProfile(
        role_families=list(profile.preferences.role_families),
        skill_names=skills,
        max_required_experience_years=profile.preferences.max_required_experience_years,
        graduation_year=profile.education.graduation_year if include_graduation_cohort else None,
        locations=list(profile.preferences.locations),
        employment_types=list(profile.preferences.employment_types),
        avoid_roles=list(profile.preferences.avoid_roles),
    )


def preview_search_profile_payload(
    profile: CandidateProfile,
    *,
    include_graduation_cohort: bool = False,
) -> str:
    """Render deterministic sanitized JSON for owner preview before optional cloud planning."""
    sanitized = build_sanitized_search_profile(
        profile, include_graduation_cohort=include_graduation_cohort
    )
    return json.dumps(sanitized.model_dump(mode="json"), indent=2)


def _normalize_terms(
    raw_terms: list[str],
    *,
    limit: int,
    avoid_roles: list[str],
    warnings: list[str],
    label: str,
) -> list[str]:
    avoid_tokens = [a.replace("_", " ").strip().lower() for a in avoid_roles if a.strip()]
    seen: set[str] = set()
    cleaned: list[str] = []

    for term in raw_terms:
        norm = re.sub(r"\s+", " ", term.strip())
        if not norm:
            continue
        if _URL_LIKE_RE.search(norm):
            warnings.append(f"Rejected URL-like {label}: {norm[:40]}")
            continue
        if len(norm) > MAX_QUERY_LENGTH:
            norm = norm[:MAX_QUERY_LENGTH].rstrip()
        lowered = norm.lower()
        if any(av in lowered for av in avoid_tokens):
            warnings.append(f"Filtered avoided term from {label}: {norm}")
            continue
        if lowered in seen:
            continue
        seen.add(lowered)
        cleaned.append(norm)
        if len(cleaned) >= limit:
            break
    return cleaned


def validate_search_plan(
    proposal: SearchPlanProposal,
    *,
    approved_targets: list[TargetConfig],
    avoid_roles: list[str],
    source: Literal["manual_template", "local_llm", "cloud_sanitized"],
    plan_hash: str,
) -> ValidatedSearchPlan:
    """Validate proposal terms and reject unknown target IDs or URLs."""
    approved_map = {target_id_for(t): t for t in approved_targets if t.enabled}
    board_only_map = {t.board: target_id_for(t) for t in approved_targets if t.enabled}
    warnings: list[str] = []

    valid_targets: list[str] = []
    seen_targets: set[str] = set()
    for raw_tid in proposal.target_ids:
        cleaned = raw_tid.strip()
        if _URL_LIKE_RE.search(cleaned):
            raise ValueError(f"Search plan cannot propose URLs as target_ids: {cleaned}")
        resolved_tid = cleaned if cleaned in approved_map else board_only_map.get(cleaned)
        if resolved_tid is None:
            raise ValueError(f"Unknown or disabled target_id in search plan: {cleaned}")
        if resolved_tid not in seen_targets:
            seen_targets.add(resolved_tid)
            valid_targets.append(resolved_tid)

    if not valid_targets and approved_map:
        valid_targets = list(approved_map.keys())

    aliases = _normalize_terms(
        proposal.role_aliases,
        limit=MAX_ROLE_ALIASES,
        avoid_roles=avoid_roles,
        warnings=warnings,
        label="role_alias",
    )
    queries = _normalize_terms(
        proposal.skill_queries,
        limit=MAX_SKILL_QUERIES,
        avoid_roles=avoid_roles,
        warnings=warnings,
        label="skill_query",
    )

    return ValidatedSearchPlan(
        role_aliases=aliases,
        skill_queries=queries,
        target_ids=valid_targets,
        reason=proposal.reason.strip(),
        source=source,
        plan_hash=plan_hash,
        warnings=warnings,
    )


def build_manual_search_plan(
    sanitized: SanitizedSearchProfile,
    approved_targets: list[TargetConfig],
    *,
    plan_hash: str,
) -> ValidatedSearchPlan:
    """Build a deterministic offline search plan from role families and ready skills."""
    aliases: list[str] = []
    for fam in sanitized.role_families:
        key = fam.strip().lower()
        aliases.extend(_ROLE_FAMILY_ALIASES.get(key, [fam.replace("_", " ").title()]))

    queries: list[str] = []
    cohort_suffix = " graduate" if sanitized.max_required_experience_years <= 2 else ""
    for skill in sanitized.skill_names[:6]:
        queries.append(f"{skill}{cohort_suffix}".strip())

    proposal = SearchPlanProposal(
        role_aliases=aliases,
        skill_queries=queries,
        target_ids=[target_id_for(t) for t in approved_targets if t.enabled],
        reason="Deterministic template plan from configured role families and skills.",
    )
    return validate_search_plan(
        proposal,
        approved_targets=approved_targets,
        avoid_roles=sanitized.avoid_roles,
        source="manual_template",
        plan_hash=plan_hash,
    )


def _compute_plan_hash(
    sanitized: SanitizedSearchProfile,
    approved_targets: list[TargetConfig],
    prompt_version: str = PLANNER_PROMPT_VERSION,
) -> str:
    payload = {
        "profile": sanitized.model_dump(mode="json"),
        "targets": sorted(target_id_for(t) for t in approved_targets if t.enabled),
        "prompt_version": prompt_version,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _plan_cache_path(settings: AppSettings) -> Path:
    return settings.data_dir / "search_plan_cache.json"


def _load_cached_plan(cache_path: Path, plan_hash: str) -> ValidatedSearchPlan | None:
    if not cache_path.is_file():
        return None
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        if raw.get("plan_hash") != plan_hash:
            return None
        cached = ValidatedSearchPlan.model_validate(raw)
        return cached.model_copy(update={"from_cache": True})
    except (OSError, json.JSONDecodeError, ValidationError):
        return None


def _save_cached_plan(cache_path: Path, plan: ValidatedSearchPlan) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(plan.model_dump(mode="json"), indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp, cache_path)


def get_or_build_search_plan(
    *,
    settings: AppSettings,
    profile: CandidateProfile,
    approved_targets: list[TargetConfig],
    local_provider: SearchPlannerProvider | None = None,
    cloud_provider: SearchPlannerProvider | None = None,
    refresh: bool = False,
    include_graduation_cohort: bool = False,
) -> ValidatedSearchPlan:
    """Return cached, LLM-proposed, or manual-fallback validated search plan."""
    sanitized = build_sanitized_search_profile(
        profile, include_graduation_cohort=include_graduation_cohort
    )
    plan_hash = _compute_plan_hash(sanitized, approved_targets)
    cache_path = _plan_cache_path(settings)

    if not refresh:
        cached = _load_cached_plan(cache_path, plan_hash)
        if cached is not None:
            return cached

    approved_ids = [target_id_for(t) for t in approved_targets if t.enabled]
    chosen_provider: SearchPlannerProvider | None = None
    source: Literal["manual_template", "local_llm", "cloud_sanitized"] = "manual_template"

    if settings.enable_local_llm and local_provider is not None:
        chosen_provider = local_provider
        source = "local_llm"
    elif (
        settings.enable_public_llm
        and settings.enable_sanitized_cloud_planning
        and cloud_provider is not None
    ):
        chosen_provider = cloud_provider
        source = "cloud_sanitized"

    plan: ValidatedSearchPlan | None = None
    fallback_warnings: list[str] = []
    if chosen_provider is not None:
        try:
            raw_json = chosen_provider.propose_plan_json(
                sanitized_profile=sanitized,
                approved_target_ids=approved_ids,
            )
            proposal = SearchPlanProposal.model_validate_json(raw_json)
            plan = validate_search_plan(
                proposal,
                approved_targets=approved_targets,
                avoid_roles=sanitized.avoid_roles,
                source=source,
                plan_hash=plan_hash,
            )
        except (ValidationError, ValueError, TimeoutError, OSError) as exc:
            fallback_warnings.append(
                f"LLM search planner failed safely ({type(exc).__name__}); used manual template."
            )

    if plan is None:
        plan = build_manual_search_plan(sanitized, approved_targets, plan_hash=plan_hash)
        if fallback_warnings:
            plan = plan.model_copy(update={"warnings": plan.warnings + fallback_warnings})

    _save_cached_plan(cache_path, plan)
    return plan


def translate_queries_for_provider(
    plan: ValidatedSearchPlan, provider: Literal["greenhouse", "lever", "ashby"]
) -> list[str]:
    """Translate plan terms per adapter capability (board-only adapters fetch full boards)."""
    caps = get_adapter_capabilities(provider)
    if not caps.search_query:
        return []
    return list(dict.fromkeys([*plan.role_aliases, *plan.skill_queries]))


def execute_search_plan(
    *,
    settings: AppSettings,
    session_factory,
    plan: ValidatedSearchPlan,
    approved_targets: list[TargetConfig],
    client=None,
    dry_run: bool = False,
    sleep_fn=None,
) -> DiscoveryRunReport:
    """Execute a validated search plan strictly through approved existing adapters."""
    target_lookup = {target_id_for(t): t for t in approved_targets if t.enabled}
    selected_targets: list[TargetConfig] = []
    for tid in plan.target_ids:
        target = target_lookup.get(tid)
        if target is None:
            raise ValueError(f"Unapproved target_id cannot execute: {tid}")
        selected_targets.append(target)

    # Write an isolated temporary target subset or invoke run_discovery directly when identical.
    if not selected_targets:
        return DiscoveryRunReport(targets_processed=0, dry_run=dry_run, board_only_coverage=True)

    temp_targets = settings.data_dir / "_active_plan_targets.yaml"
    temp_targets.parent.mkdir(parents=True, exist_ok=True)
    import yaml

    temp_targets.write_text(
        yaml.safe_dump({"targets": [t.model_dump(mode="json") for t in selected_targets]}),
        encoding="utf-8",
    )
    try:
        return run_discovery(
            settings,
            session_factory,
            targets_path=temp_targets,
            client=client,
            dry_run=dry_run,
            sleep_fn=sleep_fn,
        )
    finally:
        if temp_targets.exists():
            temp_targets.unlink()
