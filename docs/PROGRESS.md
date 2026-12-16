# Development progress

Authoritative specification: `JOB_DISCOVERY_RANKING_SPEC.md` (sole authority for current build)
Current milestone: **M1 — Candidate profile ingestion and evidence verification** (M0 Complete)
Status: M0 gate passed; ready to start M1 Task 1

## Milestones
- [x] **M0 — Foundation and feasibility**
  - [x] Inspect repo, resolve conflicting older specs in favor of `JOB_DISCOVERY_RANKING_SPEC.md`
  - [x] Typed `sources.example.yaml` + `SourcesFileConfig` / `DiscoveryLimitsConfig` + `sources_path` setting
  - [x] `init` and `health` and `sources list` CLI commands
  - [x] Unified `app/llm/` provider contracts (`PUBLIC` / `SANITIZED` / `PRIVATE`), `FakeLLMProvider`, `OllamaProvider`, `GroqProvider`, `OpenRouterProvider`, `keyring` lookup, and `app/logging_utils.py` redaction
  - [x] Synthetic M0 candidate profile + resume/transcript/portfolio fixtures
  - [x] Locked `playwright` + `keyring` dependencies and local `127.0.0.1` Playwright fixture verification
- [ ] **M1 — Candidate profile ingestion and evidence verification**
  - [ ] M1.1: `profile_sources` & `profile_evidence` & `profile_versions` schema + Alembic migration + PDF/TXT/MD local ingestion (`pypdf`)
  - [ ] M1.2: Evidence review, conflict/unverified tracking, resume-specific vs master-profile index, `profile import` / `profile review` CLI
  - [ ] M1.3: Transcript, DOCX, public portfolio URL, and bounded GitHub public repo ingestion (skipping secrets/never executing repo code)
- [ ] **M2 — LLM-powered discovery from one aggregator**
  - [ ] Playwright bounded observation, ephemeral element IDs, typed action dispatcher, SSRF/host policy, cancellation & budgets
  - [ ] LLM observe/reason/act/extract loop on synthetic fixture + one owner-approved aggregator
- [ ] **M3 — Multi-source aggregation and manual intake**
- [ ] **M4 — JD intelligence, ranking and resume recommendation**
- [ ] **M5 — Local dashboard**
- [ ] **M6 — Reliability, testing and optimization**

## Existing Reusable Modules vs. Conflicts Resolved
- Preserved working foundation/discovery/ranking/API/UI modules from earlier v3.0/v3.1 iterations (`app/db.py`, `app/backup.py`, `app/discovery/*`, `app/ranking.py`, `app/tracking.py`, `app/api.py`, `frontend/`).
- Resolved conflicts per `JOB_DISCOVERY_RANKING_SPEC.md`:
  - Form-filling automation (`Phase 4A–4C` in older specs) and Gmail tracking (`inbox.py`) are out of scope for this standalone discovery/aggregation/ranking release (kept harmlessly intact in tests, not exposed as discovery features).
  - Primary discovery shifts to one bounded LLM-directed Playwright agent (`M2–M3`) with `sources.yaml` budgets, while preserving existing ATS feed adapters as optional optimizations.
  - Candidate profile expands in `M1` to multi-source evidence (`profile_sources`, `profile_evidence`, `profile_versions`) and M4 expands ranking to lower/upper score bounds (`fit_lower`, `fit_upper`, `evidence_coverage`).

## Architectural Decisions
- Kept `BaseSettings` `base_dir` override support for deterministic `tmp_path` testing while documenting `%LOCALAPPDATA%\JobIntelligence\data` in `.env.example` and `README.md`.
- Implemented `app/llm/contracts.py` (`PUBLIC` / `SANITIZED` / `PRIVATE`) with explicit `PrivacyPolicyError` and `ProviderUnavailableError` so private data cannot leak to cloud providers and missing/disabled providers fail clearly.
- Added `playwright` (`1.66.0`) and `keyring` (`25.7.0`) to `pyproject.toml` / `uv.lock`; verified Playwright against an isolated `tmp_path` profile on a local `127.0.0.1` HTML fixture using installed Edge/Chrome fallback when Playwright Chromium binaries are not separately downloaded.

## Test Results
- `uv lock` & `uv sync --locked` — passed (`47` packages, including `playwright==1.66.0` and `keyring==25.7.0`).
- `uv run pytest -q` — passed (`94 passed`, including local `127.0.0.1` Playwright fixture test).
- `uv run ruff check .` — passed (`All checks passed!`).
- `uv run ruff format --check .` — passed (`67 files already formatted`).

## Known Issues & External Blockers
- Live Ollama, Groq, and OpenRouter endpoints are unverified live until the owner enables them and configures local Ollama / `keyring` API keys.
- Live aggregator URLs and company career portals (`config/sources.yaml`) require owner-supplied URLs and explicit access approval.
- Dedicated Playwright Chromium binary (`uv run playwright install chromium`) is not pre-downloaded; local fixture verification succeeded via installed Windows browser channel (`msedge`/`chrome`).

## Exact Next Implementation Task
- **M1, Task 1:** Add `profile_sources`, `profile_evidence`, and `profile_versions` tables (Alembic migration `0007_profile_evidence.py`) and local PDF/TXT/Markdown ingestion (`pypdf`) with content hashing and source locators in `app/profile/` (preserving existing `app/profile.py` compatibility).
