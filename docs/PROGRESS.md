# Development progress

Authoritative baseline: v3.1 (`AGENTS (1).md` + `MASTER_SPEC_V3 (1).md`)
Current phase: 1B — Search planner (next up after completing Phase 0 and Phase 1A v3.1 gate)
Status: Phase 0 and Phase 1A complete; Phases 2 and 3 (Tasks 1–4) preserved from v3.0 build; v3.1 Phases 1B–1D and remaining tasks queued sequentially.

## Phase 0 — Foundation (Complete)
- [x] Initialize project and lockfile
- [x] Add safe settings and sample config
- [x] Add database and initial migration
- [x] Add profile validation
- [x] Verify backup/restore

## Phase 1A — Source integration and manual import (Complete — fixture-verified)
- [x] Normalized job schema, explicit `AdapterCapabilities`, and Greenhouse fixtures/adapter
- [x] Discovery DB schema, dedup, and upsert
- [x] Lever and Ashby adapters
- [x] Manual URL and pasted-JD import
- [x] Discovery and job list CLI with board-only coverage reporting

## Phase 1B — Search planner (v3.1)
- [ ] Typed search profile and proposal schema, manual/template fallback, and validation
- [ ] Local or opt-in sanitized LLM planner behind fake provider first + caching
- [ ] Source-aware execution via existing adapters

## Phase 1C — Semantic relevance screening (v3.1)
- [ ] Batched structured relevance classification, evidence verification, and conservative blockers
- [ ] Persist `relevance_results` states, uncertain/unscreened backlog, and cache
- [ ] Coverage summary and CLI filters; reuse public facts in Phase 2

## Phase 1D — Bounded refinement (v3.1, optional)
- [ ] Per-run history, budgets, and stop conditions (max 3 rounds)
- [ ] Validated second-pass proposal and stop tests

## Phase 2 — Detailed JD analysis, ranking and usable MVP (v3.0 baseline complete; v3.1 screening reuse pending 1C)
- [x] Skill aliases, eligibility blockers, and deterministic rubric
- [x] Resume comparison and ranking explanation
- [x] Score cache, triage, and manual application tracking CLI
- [x] Optional public-only JD extractor with privacy routing
- [ ] Reuse Phase 1C screening facts and wire optional runtime extraction into `rank` (after 1C)

## Phase 3 — Tracking, Gmail and minimal dashboard
- [x] Extended events, tasks, follow-up flags, and manual status transitions
- [x] Mocked Gmail read-only parser, matcher, and inbox review queue
- [x] Local FastAPI endpoints with auth, Host/Origin, and CSRF protection
- [x] React core views (Today, Jobs, Applications, Inbox review)
- [ ] Optional local Ollama email extraction, live Gmail OAuth consent, and v3.1 relevance/search UI filters

## Phases 4A–4C, 5, 6 — Pending
- [ ] Phase 4A: Safe deterministic HITL assistance
- [ ] Phase 4B: Dynamic LLM field mapping
- [ ] Phase 4C: Grounded screening drafts
- [ ] Phase 5: Profile, outreach and analytics
- [ ] Phase 6: Scheduling and release hardening

## Last completed task
- Change: Closed the Phase 1A v3.1 gap by adding `AdapterCapabilities` (`list_board`, `search_query`, `get_description`) across `app/schemas.py`, `app/discovery/base.py`, `greenhouse.py`, `lever.py`, `ashby.py`, and `manual.py`, surfacing `board_only_coverage` in `app/discovery/service.py` and `app/cli.py`, adding `tests/unit/test_adapter_capabilities.py`, and aligning `docs/PROGRESS.md` to the v3.1 roadmap.
- Tests actually run:
  - `uv run pytest -q`
  - `uv run ruff check .`
  - `uv run ruff format --check .`
  - `npm run lint` and `npm run build` (in `frontend/`)
- Results:
  - `uv run pytest -q`: `77 passed`.
  - `uv run ruff check .`: all checks passed.
  - `uv run ruff format --check .`: 51 files formatted cleanly.
  - Frontend `npm run lint` and `npm run build`: passed (unchanged since Phase 3 Task 4).
- Decisions/assumptions:
  - Preserved all existing passing Phase 0, Phase 1A, Phase 2, and Phase 3 (Tasks 1–4) implementations per `AGENTS (1).md` §5 ("preserve it and fill the gap; do not rewrite from scratch").
  - Authoritative v3.1 spec files currently reside at `AGENTS (1).md` and `MASTER_SPEC_V3 (1).md` alongside historical v1/v2 references.
- Known issues / blocked integrations:
  - Live ATS board pilot requires owner-supplied `config/targets.yaml` board slugs.
  - Live Gmail OAuth (`gmail.readonly`), local Ollama models, and cloud Groq/OpenRouter API keys require owner setup/consent.
- Next task: Phase 1B, Task 1 — Implement typed search profile and proposal schemas, manual/template fallback plan, and plan validation (`app/discovery/planner.py`).
