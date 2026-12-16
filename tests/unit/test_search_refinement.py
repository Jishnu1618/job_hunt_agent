"""Unit tests for Phase 1D bounded search refinement and stop conditions."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
from alembic import command
from alembic.config import Config

from app.db import create_session_factory, create_sqlite_engine, sqlite_url_for_path
from app.discovery.planner import SanitizedSearchProfile
from app.discovery.relevance import ScreeningCoverageSummary
from app.discovery.search import RefinementBudget, run_bounded_discovery
from app.profile import CandidateProfile
from app.schemas import TargetConfig
from app.settings import AppSettings

REPO_ROOT = Path(__file__).resolve().parents[2]


class _FakePlanner:
    def __init__(self, target_ids: list[str]) -> None:
        self._target_ids = target_ids

    def propose_plan_json(
        self,
        *,
        sanitized_profile: SanitizedSearchProfile,
        approved_target_ids: list[str],
    ) -> str:
        _ = sanitized_profile, approved_target_ids
        return json.dumps(
            {
                "role_aliases": ["Technology Analyst"],
                "skill_queries": ["Python graduate"],
                "target_ids": self._target_ids,
                "reason": "Initial pass on primary board",
            }
        )


class _FakeRefinement:
    def __init__(self, proposal: dict[str, object]) -> None:
        self._proposal = proposal
        self.calls = 0

    def propose_refinement_json(
        self,
        *,
        sanitized_profile: SanitizedSearchProfile,
        coverage: ScreeningCoverageSummary,
        attempted_target_ids: list[str],
        available_target_ids: list[str],
    ) -> str:
        _ = sanitized_profile, coverage, attempted_target_ids, available_target_ids
        self.calls += 1
        return json.dumps(self._proposal)


def _setup_env(tmp_path: Path):
    settings = AppSettings(base_dir=tmp_path, enable_local_llm=True)
    settings.ensure_runtime_directories()
    assert settings.db_path is not None
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url_for_path(settings.db_path))
    command.upgrade(cfg, "head")
    engine = create_sqlite_engine(settings.db_path)
    profile = CandidateProfile.model_validate(
        json.loads((REPO_ROOT / "config" / "profile.example.json").read_text(encoding="utf-8"))
    )
    return settings, engine, create_session_factory(engine), profile


def test_refinement_discovers_additional_relevant_candidate_from_unused_board(
    tmp_path: Path,
) -> None:
    """Verify second pass polls an unused board, adds relevant candidate, and never refetches."""
    settings, engine, factory, profile = _setup_env(tmp_path)
    targets = [
        TargetConfig(provider="greenhouse", board="board1", company="Alpha", enabled=True),
        TargetConfig(provider="greenhouse", board="board2", company="Beta", enabled=True),
    ]
    fetched_boards: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/board1/" in url:
            fetched_boards.append("board1")
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 1,
                            "title": "Marketing Coordinator",
                            "absolute_url": "https://boards.greenhouse.io/board1/jobs/1",
                            "content": "<p>Manage brand campaigns.</p>",
                        }
                    ]
                },
            )
        if "/board2/" in url:
            fetched_boards.append("board2")
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 2,
                            "title": "Technology Analyst",
                            "absolute_url": "https://boards.greenhouse.io/board2/jobs/2",
                            "content": "<p>Build Python APIs for graduate cohort (0-1 years).</p>",
                        }
                    ]
                },
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        res = run_bounded_discovery(
            settings=settings,
            session_factory=factory,
            profile=profile,
            approved_targets=targets,
            budget=RefinementBudget(max_rounds=3, target_relevant_count=5),
            refine=True,
            planner_local_provider=_FakePlanner(["greenhouse:board1"]),
            refinement_provider=_FakeRefinement(
                {
                    "role_aliases": ["Technology Analyst"],
                    "skill_queries": ["Python"],
                    "target_ids": ["greenhouse:board2"],
                    "reason": "Try unused board2 after low initial coverage",
                }
            ),
            client=client,
            sleep_fn=lambda _s: None,
        )
        assert res.rounds_executed == 2
        assert res.coverage.relevant == 1
        assert fetched_boards == ["board1", "board2"]
        assert res.stop_reason == "no_untried_actions"
    finally:
        client.close()
        engine.dispose()


def test_refinement_stops_on_repeated_board_budget_and_cancellation(tmp_path: Path) -> None:
    """Verify board-only repeat protection, budget exhaustion, and kill-switch cancellation."""
    settings, engine, factory, profile = _setup_env(tmp_path)
    targets = [
        TargetConfig(provider="greenhouse", board="board1", company="Alpha", enabled=True),
        TargetConfig(provider="greenhouse", board="board2", company="Beta", enabled=True),
    ]
    fetched_boards: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        fetched_boards.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 10,
                        "title": "Account Executive",
                        "absolute_url": "https://boards.greenhouse.io/board1/jobs/10",
                        "content": "<p>Enterprise SaaS sales.</p>",
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        # Refinement proposing already-polled board1 must stop with no_untried_actions.
        repeat_res = run_bounded_discovery(
            settings=settings,
            session_factory=factory,
            profile=profile,
            approved_targets=targets,
            budget=RefinementBudget(max_rounds=3),
            refine=True,
            planner_local_provider=_FakePlanner(["greenhouse:board1"]),
            refinement_provider=_FakeRefinement(
                {
                    "role_aliases": ["Developer"],
                    "skill_queries": ["Python"],
                    "target_ids": ["greenhouse:board1"],
                    "reason": "Repeat board1",
                }
            ),
            client=client,
            sleep_fn=lambda _s: None,
        )
        assert repeat_res.rounds_executed == 1
        assert len(fetched_boards) == 1
        assert repeat_res.stop_reason == "no_untried_actions"

        # Kill switch cancels before round starts.
        assert settings.kill_switch_path is not None
        settings.kill_switch_path.write_text("STOP", encoding="utf-8")
        cancelled_res = run_bounded_discovery(
            settings=settings,
            session_factory=factory,
            profile=profile,
            approved_targets=targets,
            refine=True,
            client=client,
        )
        assert cancelled_res.rounds_executed == 0
        assert cancelled_res.stop_reason == "cancelled"
        settings.kill_switch_path.unlink()

        # Model budget=0 stops after round 1 without calling refinement provider.
        refiner = _FakeRefinement(
            {
                "role_aliases": ["Developer"],
                "skill_queries": ["Python"],
                "target_ids": ["greenhouse:board2"],
                "reason": "Should not run",
            }
        )
        budget_res = run_bounded_discovery(
            settings=settings,
            session_factory=factory,
            profile=profile,
            approved_targets=targets,
            budget=RefinementBudget(max_rounds=3, max_model_requests=0),
            refine=True,
            planner_local_provider=_FakePlanner(["greenhouse:board2"]),
            refinement_provider=refiner,
            client=client,
            sleep_fn=lambda _s: None,
        )
        assert budget_res.stop_reason == "budget_exhausted"
        assert refiner.calls == 0
    finally:
        client.close()
        engine.dispose()
