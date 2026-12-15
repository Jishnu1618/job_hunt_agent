# Development progress

Current phase: 3 — Tracking, Gmail and minimal dashboard
Status: In progress (backend complete; React UI & live OAuth pending)

## Phase 0 — Foundation (Complete)
- [x] Initialize project and lockfile
- [x] Add safe settings and sample config
- [x] Add database and initial migration
- [x] Add profile validation
- [x] Verify backup/restore

## Phase 1 — Discovery and manual import (Complete — fixture-verified)
- [x] Normalized job schema and Greenhouse fixtures/adapter
- [x] Discovery DB schema, dedup, and upsert
- [x] Lever and Ashby adapters
- [x] Manual URL and pasted-JD import
- [x] Discovery and job list CLI

## Phase 2 — Ranking and immediately usable MVP (Complete)
- [x] Skill aliases, eligibility blockers, and deterministic rubric
- [x] Resume comparison and ranking explanation
- [x] Score cache, triage, and manual application tracking CLI
- [x] Optional public-only JD extractor with privacy routing

## Phase 3 — Tracking, Gmail and minimal dashboard
- [x] Extended events, tasks, follow-up flags, and manual status transitions
- [x] Mocked Gmail read-only parser, matcher, and inbox review queue
- [x] Local FastAPI endpoints with auth, Host/Origin, and CSRF protection
- [ ] React core views (Today, Jobs, Applications, Inbox review)
- [ ] Optional local Ollama email extraction (and live Gmail OAuth consent)

## Last completed task
- Change: Implemented loopback-only FastAPI backend (`app/api.py`) with `Host`, `Origin`/`Referer`, Bearer token, and CSRF protections covering health, jobs/import/triage, applications/events, inbox review, and tasks (`tests/integration/test_api.py`). Added `fastapi` and `uvicorn` to `pyproject.toml` and updated `uv.lock`.
- Tests actually run:
  - `uv lock`
  - `uv sync --locked`
  - `uv run pytest -q`
  - `uv run ruff check .`
  - `uv run ruff format --check .`
- Results:
  - `uv run pytest -q`: `73 passed`.
  - `uv run ruff check .`: all checks passed.
  - `uv run ruff format --check .`: 50 files formatted cleanly.
- Decisions/assumptions:
  - API mutations require loopback `Host`, loopback `Origin`/`Referer` (when present), `Authorization: Bearer <token>`, and `X-CSRF-Token`. No wildcard CORS, `/submit`, or browser execution endpoints exist.
  - Stopped cleanly before installing frontend Node/React packages (`frontend/`) and before configuring live Gmail OAuth / live ATS board slugs / Playwright binaries (which require owner approval, credentials, or interactive consent).
- Known issues / blocked integrations (require user input/auth):
  - Live ATS board pilot requires real `config/targets.yaml` board slugs from the owner.
  - Live Gmail OAuth (`gmail.readonly`) requires owner Google Cloud OAuth credentials and browser consent.
  - Optional local Ollama (`qwen2.5:3b` / `gemma3:4b`) and optional public Groq/OpenRouter extraction require local model / keyring setup.
  - Phase 3 React UI (`frontend/`), Phase 4 Playwright form assistant, Phase 5 analytics/outreach UI, and Phase 6 Task Scheduler scripts remain pending.
- Next task: Phase 3, Task 4 — React core views (`frontend/` Vite + React + TypeScript + Tailwind SPA) or configure real `config/targets.yaml` / Gmail OAuth for live pilot.
