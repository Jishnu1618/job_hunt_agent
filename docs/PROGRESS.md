# Development progress

Authoritative baseline: v3.1 (`AGENTS (1).md` + `MASTER_SPEC_V3 (1).md`)
Current phase: 2 — Detailed JD analysis, ranking and usable MVP (finalizing v3.1 runtime LLM/Ollama provider connector)
Status: Phases 0, 1A, 1B, 1C, and 1D complete (fixture-verified); Phase 2 core & screening reuse complete; Phase 3 backend & core React views complete.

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

## Phase 1B — Search planner (Complete)
- [x] Typed search profile and proposal schema, manual/template fallback, and validation
- [x] Local or opt-in sanitized LLM planner behind fake provider first + caching
- [x] Source-aware execution via existing adapters

## Phase 1C — Semantic relevance screening (Complete)
- [x] Batched structured relevance classification, evidence verification, and conservative blockers
- [x] Persist `relevance_results` states, uncertain/unscreened backlog, and cache
- [x] Coverage summary and CLI filters; reuse public facts in Phase 2

## Phase 1D — Bounded refinement (Complete — optional loop)
- [x] Per-run history, budgets, and stop conditions (max 3 rounds)
- [x] Validated second-pass proposal and stop tests

## Phase 2 — Detailed JD analysis, ranking and usable MVP
- [x] Skill aliases, eligibility blockers, and deterministic rubric
- [x] Resume comparison and ranking explanation
- [x] Score cache, triage, and manual application tracking CLI
- [x] Optional public-only JD extractor with privacy routing
- [x] Reuse Phase 1C verified screening facts in `rank_active_jobs`
- [ ] Wire optional runtime Ollama/Groq/OpenRouter provider adapter into `rank` / `discover` / `screen` with degraded-mode status banner

## Phase 3 — Tracking, Gmail and minimal dashboard
- [x] Extended events, tasks, follow-up flags, and manual status transitions
- [x] Mocked Gmail read-only parser, matcher, and inbox review queue
- [x] Local FastAPI endpoints with auth, Host/Origin, and CSRF protection
- [x] React core views (Today, Jobs, Applications, Inbox review)
- [ ] Optional local Ollama email extraction, live Gmail OAuth consent, and v3.1 relevance/coverage filters in API/UI

## Phases 4A–4C, 5, 6 — Pending
- [ ] Phase 4A: Safe deterministic HITL assistance
- [ ] Phase 4B: Dynamic LLM field mapping
- [ ] Phase 4C: Grounded screening drafts
- [ ] Phase 5: Profile, outreach and analytics
- [ ] Phase 6: Scheduling and release hardening

## Last completed task
- Change: Implemented Phase 1B (`app/discovery/planner.py`), Phase 1C (`app/discovery/relevance.py`, `RelevanceResult` in `app/models.py`, migration `0006_relevance_results`, Phase 2 screening-fact reuse in `app/tracking.py`, `screen` and `jobs list --relevance` in `app/cli.py`), and Phase 1D (`app/discovery/search.py`, `discover --refine` in `app/cli.py`), plus unit tests (`tests/unit/test_planner.py`, `tests/unit/test_relevance.py`, `tests/unit/test_search_refinement.py`). Fixed word-boundary matching for `role_families` in `classify_job_rules`.
- Tests actually run:
  - `uv run pytest -q`
  - `uv run ruff check .`
  - `uv run ruff format --check .`
- Results:
  - `uv run pytest -q`: `85 passed`.
  - `uv run ruff check .`: all checks passed.
  - `uv run ruff format --check .`: 58 files formatted cleanly.
- Decisions/assumptions:
  - Search plan cache is stored atomically in `data_dir/search_plan_cache.json` keyed by sanitized profile + enabled target IDs + prompt version.
  - Relevance screening enforces word-boundary matching on both skill names and role-family tokens, verifies LLM evidence snippets verbatim against source JD text, degrades invalid/partial items to `uncertain`, and preserves unscreened jobs as `not_screened` on budget exhaustion.
  - Bounded refinement checks kill switch before rounds/actions, caps rounds at 3, and never refetches already-polled board-only feeds (`search_query=False`).
- Known issues / blocked integrations:
  - Live runtime LLM providers (Ollama loopback `127.0.0.1:11434`, opt-in Groq/OpenRouter via `keyring`), live `config/targets.yaml` boards, and live Gmail OAuth consent require owner configuration/credentials.
- Next task: Phase 2 runtime LLM provider connector (`Ollama` + opt-in `Groq`/`OpenRouter` HTTP clients using `keyring`, transparent degraded rules-only indicator) and Phase 3 v3.1 `relevance`/coverage UI filters.
