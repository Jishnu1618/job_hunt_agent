"""Phase 1D bounded search-refinement loop over validated search plans and adapters."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session, sessionmaker

from app.discovery.planner import (
    SanitizedSearchProfile,
    SearchPlannerProvider,
    SearchPlanProposal,
    ValidatedSearchPlan,
    build_sanitized_search_profile,
    execute_search_plan,
    get_or_build_search_plan,
    target_id_for,
    validate_search_plan,
)
from app.discovery.relevance import (
    RelevanceClassifierProvider,
    ScreeningCoverageSummary,
    screen_active_jobs,
)
from app.discovery.service import get_adapter_capabilities
from app.profile import CandidateProfile
from app.schemas import TargetConfig
from app.settings import AppSettings


class RefinementBudget(BaseModel):
    """Strict caps governing bounded multi-round discovery and screening."""

    model_config = ConfigDict(extra="forbid")

    max_rounds: int = Field(default=3, ge=1, le=5)
    max_query_requests: int = Field(default=8, ge=1, le=50)
    max_boards_per_run: int = Field(default=30, ge=1, le=100)
    max_model_requests: int = Field(default=50, ge=0, le=200)
    target_relevant_count: int = Field(default=15, ge=1, le=500)
    deadline_seconds: float = Field(default=600.0, gt=0.0, le=3600.0)


class SearchRefinementProvider(Protocol):
    """Minimal interface proposing a second-pass SearchPlanProposal from run coverage."""

    def propose_refinement_json(
        self,
        *,
        sanitized_profile: SanitizedSearchProfile,
        coverage: ScreeningCoverageSummary,
        attempted_target_ids: list[str],
        available_target_ids: list[str],
    ) -> str:
        """Return JSON conforming to SearchPlanProposal without arbitrary tool calls."""
        ...


@dataclass(slots=True)
class BoundedDiscoveryResult:
    """Summary returned at the end of single-pass or bounded-refinement discovery."""

    rounds_executed: int = 0
    boards_polled: int = 0
    model_requests_used: int = 0
    total_inserted_jobs: int = 0
    stop_reason: str = "single_pass_complete"
    coverage: ScreeningCoverageSummary = field(default_factory=ScreeningCoverageSummary)
    attempted_target_ids: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _is_cancelled(settings: AppSettings, cancel_check: Callable[[], bool] | None) -> bool:
    if settings.kill_switch_path is not None and settings.kill_switch_path.is_file():
        return True
    if cancel_check is not None and cancel_check():
        return True
    return False


def _filter_untried_plan(
    plan: ValidatedSearchPlan,
    *,
    approved_targets: list[TargetConfig],
    polled_board_targets: set[str],
    seen_queries: set[str],
    max_boards_left: int,
) -> ValidatedSearchPlan:
    target_map = {target_id_for(t): t for t in approved_targets if t.enabled}
    filtered_targets: list[str] = []

    for tid in plan.target_ids:
        target = target_map.get(tid)
        if target is None:
            continue
        caps = get_adapter_capabilities(target.provider)
        # Never refetch an already-polled board-only feed to simulate search.
        if not caps.search_query and tid in polled_board_targets:
            continue
        if len(filtered_targets) >= max_boards_left:
            break
        filtered_targets.append(tid)

    untried_queries = [q for q in plan.skill_queries if q.lower() not in seen_queries]
    return plan.model_copy(
        update={
            "target_ids": filtered_targets,
            "skill_queries": untried_queries,
        }
    )


def run_bounded_discovery(
    *,
    settings: AppSettings,
    session_factory: sessionmaker[Session],
    profile: CandidateProfile,
    approved_targets: list[TargetConfig],
    budget: RefinementBudget | None = None,
    refine: bool = False,
    planner_local_provider: SearchPlannerProvider | None = None,
    planner_cloud_provider: SearchPlannerProvider | None = None,
    classifier_local_provider: RelevanceClassifierProvider | None = None,
    classifier_cloud_provider: RelevanceClassifierProvider | None = None,
    refinement_provider: SearchRefinementProvider | None = None,
    client=None,
    sleep_fn=None,
    clock_fn: Callable[[], float] = time.monotonic,
    cancel_check: Callable[[], bool] | None = None,
) -> BoundedDiscoveryResult:
    """Run bounded single-pass or multi-round discovery + screening within strict limits."""
    active_budget = budget or RefinementBudget()
    effective_max_rounds = active_budget.max_rounds if refine else 1
    start_time = clock_fn()

    result = BoundedDiscoveryResult()
    polled_board_targets: set[str] = set()
    seen_queries: set[str] = set()
    seen_plan_keys: set[tuple[tuple[str, ...], tuple[str, ...]]] = set()
    sanitized = build_sanitized_search_profile(profile)
    enabled_ids = [target_id_for(t) for t in approved_targets if t.enabled]

    if _is_cancelled(settings, cancel_check):
        result.stop_reason = "cancelled"
        return result

    current_plan = get_or_build_search_plan(
        settings=settings,
        profile=profile,
        approved_targets=approved_targets,
        local_provider=planner_local_provider,
        cloud_provider=planner_cloud_provider,
    )

    for round_index in range(effective_max_rounds):
        if _is_cancelled(settings, cancel_check):
            result.stop_reason = "cancelled"
            break
        if clock_fn() - start_time >= active_budget.deadline_seconds:
            result.stop_reason = "deadline_reached"
            break

        boards_remaining = active_budget.max_boards_per_run - result.boards_polled
        if boards_remaining <= 0:
            result.stop_reason = "board_budget_exhausted"
            break

        filtered_plan = _filter_untried_plan(
            current_plan,
            approved_targets=approved_targets,
            polled_board_targets=polled_board_targets,
            seen_queries=seen_queries,
            max_boards_left=boards_remaining,
        )

        if not filtered_plan.target_ids:
            result.stop_reason = "no_untried_actions"
            break

        plan_key = (
            tuple(sorted(filtered_plan.target_ids)),
            tuple(sorted(q.lower() for q in filtered_plan.skill_queries)),
        )
        if plan_key in seen_plan_keys:
            result.stop_reason = "repeated_plan"
            break
        seen_plan_keys.add(plan_key)

        report = execute_search_plan(
            settings=settings,
            session_factory=session_factory,
            plan=filtered_plan,
            approved_targets=approved_targets,
            client=client,
            sleep_fn=sleep_fn,
        )
        result.rounds_executed += 1
        result.boards_polled += report.targets_processed
        result.errors.extend(report.errors)

        round_inserted = sum(o.inserted_jobs for o in report.outcomes)
        result.total_inserted_jobs += round_inserted
        for tid in filtered_plan.target_ids:
            polled_board_targets.add(tid)
            if tid not in result.attempted_target_ids:
                result.attempted_target_ids.append(tid)
        for q in filtered_plan.skill_queries:
            seen_queries.add(q.lower())

        model_budget_left = max(0, active_budget.max_model_requests - result.model_requests_used)
        coverage = screen_active_jobs(
            settings=settings,
            session_factory=session_factory,
            profile=profile,
            local_provider=classifier_local_provider,
            cloud_provider=classifier_cloud_provider,
            remaining_budget=model_budget_left,
        )
        result.model_requests_used += coverage.batches_used
        result.coverage = coverage

        if _is_cancelled(settings, cancel_check):
            result.stop_reason = "cancelled"
            break
        if coverage.relevant >= active_budget.target_relevant_count:
            result.stop_reason = "goal_reached"
            break
        if round_index > 0 and round_inserted == 0:
            result.stop_reason = "no_new_results"
            break
        if not refine:
            result.stop_reason = "single_pass_complete"
            break
        if round_index + 1 >= effective_max_rounds:
            result.stop_reason = "max_rounds_reached"
            break
        if result.model_requests_used >= active_budget.max_model_requests:
            result.stop_reason = "budget_exhausted"
            break

        untried_targets = [tid for tid in enabled_ids if tid not in polled_board_targets]
        if not untried_targets:
            result.stop_reason = "no_untried_actions"
            break

        if refinement_provider is None:
            result.stop_reason = "no_refinement_provider"
            break

        try:
            raw_refinement = refinement_provider.propose_refinement_json(
                sanitized_profile=sanitized,
                coverage=coverage,
                attempted_target_ids=list(result.attempted_target_ids),
                available_target_ids=untried_targets,
            )
            result.model_requests_used += 1
            proposal = SearchPlanProposal.model_validate_json(raw_refinement)
            # Ensure refinement does not silently fill empty targets with already-polled boards.
            if not proposal.target_ids:
                result.stop_reason = "no_untried_actions"
                break
            current_plan = validate_search_plan(
                proposal,
                approved_targets=approved_targets,
                avoid_roles=sanitized.avoid_roles,
                source="local_llm",
                plan_hash=f"refine-{round_index + 1}",
            )
        except (ValidationError, ValueError, TimeoutError, OSError):
            result.stop_reason = "invalid_refinement_proposal"
            break

    return result
