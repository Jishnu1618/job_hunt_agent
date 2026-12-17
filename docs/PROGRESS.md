# Development progress

Authoritative specification: `JOB_DISCOVERY_RANKING_SPEC.md` (sole authority for current build)
Current milestone: **M5 — Local dashboard** (M0, M1, M2, M3 & M4 Complete)
Status: M4 gate passed (`111 passed` across unit + integration + M1–M4 fixture tests); ready to start M5.

## Milestones
- [x] **M0 — Foundation and feasibility**
  - [x] Inspect repo, resolve conflicting older specs in favor of `JOB_DISCOVERY_RANKING_SPEC.md`
  - [x] Typed `sources.example.yaml` + `SourcesFileConfig` / `DiscoveryLimitsConfig` + `sources_path` setting
  - [x] `init`, `health`, and `sources list` CLI commands
  - [x] Unified `app/llm/` provider contracts (`PUBLIC` / `SANITIZED` / `PRIVATE`), `FakeLLMProvider`, `OllamaProvider`, `GroqProvider`, `OpenRouterProvider`, `keyring` lookup, and `app/logging_utils.py` redaction
  - [x] Synthetic M0 candidate profile + resume/transcript/portfolio fixtures
  - [x] Locked `playwright` + `keyring` dependencies and local `127.0.0.1` Playwright fixture verification
- [x] **M1 — Candidate profile ingestion and evidence verification**
  - [x] M1.1: `profile_sources`, `profile_evidence`, `profile_versions` schema + migration `0007_profile_evidence` + `app/profile/` package
  - [x] M1.2: PDF (`pypdf` + scanned-PDF flagging), DOCX (`python-docx`), TXT/Markdown, transcript CSV, public portfolio HTTPS URL, and bounded GitHub local/public repo ingestion (`app/profile/ingestion.py`)
  - [x] M1.3: Conflict flagging, coursework vs employment isolation, review/approval, immutable `ProfileVersion` snapshots, independent per-resume coverage vs master profile, source deletion + score invalidation, and `profile import|review|snapshot|delete` CLI (`app/profile/review.py`, `app/cli.py`, `tests/unit/test_profile_ingestion.py`)
- [x] **M2 — Browser discovery vertical slice (one aggregator)**
  - [x] M2.1: Playwright bounded DOM observation (`observe_bounded`), ephemeral `data-hitl-obs-id` mapping, typed `BrowserActionProposal` contract (`observe`, `search`, `select_filter`, `open_listing`, `scroll`, `next_page`, `back`, `expand_description`, `extract_jobs`, `finish`, `needs_human`), tracking-parameter stripping, SSRF/allowed-hosts route blocking, `kill_switch.flag` cancellation & per-source budgets (`app/discovery/policy.py`, `app/discovery/browser.py`)
  - [x] M2.2: Reusable LLM-directed observe/reason/act/extract discovery loop (`app/discovery/agent.py`), `DiscoveryRun` ORM + migration `0008_discovery_runs`, `discover --source <id>` CLI (`app/cli.py`), and synthetic multi-page `127.0.0.1` Playwright + adversarial safety tests (`tests/unit/test_browser_agent.py`)
- [x] **M3 — Multi-source aggregation and manual intake**
  - [x] M3.1: `0009_discovery_queues_and_intake` migration adding queue & link-verification columns on `jobs` plus `manual_intake_items`, cross-source richer-JD preservation & separate-requisition isolation (`app/discovery/dedup.py`), and priority/rotated multi-source scheduler with `60/30/10` category budgeting & failure isolation (`app/discovery/scheduler.py`)
  - [x] M3.2: Single/bulk manual URL intake, listing homepage detection (`saved_source_review` without auto-enrolling), restricted-URL preservation, copied hiring-post parser, pasted-JD intake, and `needs_link` / `needs_review` / `ready` / `archived` queue + `attach_job_link` / `merge_duplicate_jobs` / `split_possible_duplicate` helpers (`app/discovery/intake.py`, `app/cli.py`)
  - [x] M3.3: M3 gate integration & CLI tests (`tests/unit/test_m3_aggregation_and_intake.py`) across two differently structured `127.0.0.1` aggregators, an official company portal, simulated outage isolation, bulk URLs, and missing-link hiring posts
- [x] **M4 — JD intelligence, ranking and resume recommendation**
  - [x] M4.1: Structured JD extractor & `(jd_hash, extractor_version)` cache in `jd_extractions` supporting `OR` skill alternatives, graduation years, vague vs numeric experience, responsibilities & completeness (`app/jd_intelligence.py`), reused across profile/resume updates
  - [x] M4.2: Verified M1 snapshot loader (`load_candidate_profile_from_snapshot` including coursework & projects without inventing employment experience), contextual evidence pairing & synonym labeling, range bounds `[fit_lower, fit_upper]`, `evidence_coverage`, `not_applicable` weight renormalization, queue-safe ordering, and independent `60/30/10` per-resume recommendation with runner-up & master-gap disclosure (`app/ranking.py`, `app/tracking.py`, `app/profile/review.py`, `app/profile/validator.py`)
  - [x] M4.3: Traceable CLI filtering & export (`rank --eligibility|--queue|--min-score|--high-fit|--explain|--export json|csv` in `app/cli.py`) and M4 gate verification suite (`tests/unit/test_m4_ranking_and_jd.py`)
- [ ] **M5 — Local dashboard**
- [ ] **M6 — Reliability, testing and optimization**

## Existing Reusable Modules vs. Conflicts Resolved
- Preserved working foundation/discovery/ranking/API/UI modules from earlier iterations (`app/db.py`, `app/backup.py`, `app/discovery/*`, `app/ranking.py`, `app/tracking.py`, `app/api.py`, `frontend/`).
- Resolved conflicts per `JOB_DISCOVERY_RANKING_SPEC.md`:
  - Form-filling automation and Gmail inbox tracking from older drafts remain excluded from M0–M6 scope.
  - Refactored `app/profile.py` into `app/profile/` (`validator.py`, `ingestion.py`, `review.py`, `__init__.py`) preserving 100% backward compatibility with existing imports.

## Architectural Decisions
- `pypdf` (`5.9.0`) and `python-docx` (`1.2.0`) selected for pure-Python local parsing; scanned PDFs with `<20` selectable alphanumeric characters are flagged `needs_manual_extraction` instead of returning silent empty success.
- GitHub local repo inspection reads only bounded `README` / manifest / `test_*.py` filenames, skips `.env`/credentials/binaries/`node_modules`/`.venv`, and never executes repository code.
- Conflicting graduation years across sources mark both claims `conflicting` and require explicit `resolve_conflict_keep_id` before promotion to `verified`.
- Resume variants track verified `skill_tags_json` and `evidence_ids_json` strictly from claims observed in that resume source, distinct from `master_verified_skills`.
- M2 browser discovery launches an isolated persistent Chromium/Edge/Chrome context (`accept_downloads=False`, popups auto-closed, route handler enforcing HTTPS + approved hosts + public-IP DNS check) and binds every interactive element to an ephemeral `observation_id` so stale, hallucinated, mismatched-role, or prompt-injected navigation actions fail closed in Python.
- M2 extracts and persists structured `Job` records (`provider="browser"`) and `DiscoveryRun` metrics (`actions_used`, `pages_visited`, `detail_reads`, `llm_calls_used`, `jobs_inserted`, `stop_reason`), keeping unapproved/disabled sources blocked until explicit `access_status="approved"`.
- Implemented 4-tier hybrid LLM routing (`app/llm/providers.py`, `app/settings.py`, `app/llm/contracts.py`): `PRIVATE` tasks route strictly to local Ollama (`qwen3.5:4b`), `SANITIZED` browser/planning routes to `public_llm_provider` (`GroqProvider` `qwen/qwen3.8-27b`), and `PUBLIC` bulk tasks route to `bulk_public_llm_provider` (`GeminiProvider` `gemini-3.5-flash-lite` via `x-goog-api-key`). User-provided Groq and Gemini keys were migrated to Windows Credential Manager (`keyring`), verified live, and the plaintext `keys` file was removed and added to `.gitignore`.
- M3 `run_multi_source_discovery` processes pending manual intake first, schedules approved sources by `(priority, last_run_at)` rotation, redistributes unused `60/30/10` category shares cleanly, isolates source failures (preserving prior jobs and logging failed `DiscoveryRun` rows), and keeps distinct requisitions separate while preferring the richer JD across cross-source merges.
- M4 separates JD extraction (`app/jd_intelligence.py`, cached once per `(jd_hash, prompt_version:model_id)` on `jd_extractions`) from deterministic ranking (`app/ranking.py`) so changing resumes, preferences, or verified claims reuses cached extractions without re-calling LLMs. Unknown JD factors stay provisional (`[0, weight]`) instead of becoming false blockers, explicit `not_applicable` factors on complete JDs renormalize remaining weights cleanly, and resume scoring compares only each resume's own verified `skill_tags` and `evidence_ids`.

## Test Results
- `uv lock` & `uv sync --locked` — passed (`50` packages, including `pypdf==5.9.0`, `python-docx==1.2.0`, `playwright==1.66.0`, `keyring==25.7.0`).
- Live connectivity check (`keyring` -> `GroqProvider` `qwen/qwen3.8-27b` & `GeminiProvider` `gemini-3.5-flash-lite`) — both returned valid structured JSON `{"ok": true}` on synthetic non-PII ping prompts.
- Live local Ollama check (`OllamaProvider` `qwen3.5:4b` on `http://127.0.0.1:11434`) — `qwen3.5:4b` (`3.3 GB`) pulled and verified live (`{"ok": true, "skills": ["Python"]}`, `48.93s` CPU cold start, `44` prompt / `280` completion tokens).
- `uv run pytest -q` — passed (`111 passed`, including 5 M4 JD-intelligence/interval-scoring/resume-gap/CLI-export tests in `tests/unit/test_m4_ranking_and_jd.py`, M0–M3 unit/Playwright/integration tests, and backward-compatible Phase 1C/2 tests).
- `uv run ruff check .` — passed (`All checks passed!`).
- `uv run ruff format --check .` — passed (`83 files already formatted`).

## Known Issues & External Blockers
- Live external aggregator URLs and official company career portals (`config/sources.yaml`) remain disabled until the owner provides approved URLs and marks `access_status: approved` + `enabled: true` for live runs.
- Standalone Playwright Chromium binary is not downloaded in `%LOCALAPPDATA%\ms-playwright`; `launch_isolated_context` falls back cleanly to system Microsoft Edge / Google Chrome headless channels.
- Live GitHub public API and public portfolio URL fetching were verified with mocked `httpx.MockTransport` in default tests; live network runs depend on owner URLs.

## Exact Next Implementation Task
- **M5, Task 1:** Inspect existing `app/api.py` and `frontend/` components against `JOB_DISCOVERY_RANKING_SPEC.md` §10.2 & M5 Gate, implement/update loopback FastAPI endpoints (`127.0.0.1`, Host/Origin/CSRF checks) for profile import/review/snapshot, source config, discovery run start/cancel/status, manual intake, ranked jobs + explainability + missing-link attachment + JSON/CSV export, and update the React/Vite dashboard with integration & build verification.
