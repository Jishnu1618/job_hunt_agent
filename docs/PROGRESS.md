# Development progress

Authoritative specification: `JOB_DISCOVERY_RANKING_SPEC.md` (sole authority for current build)
Current milestone: **M0–M6, A1–A5 & Custom Email Drafts Complete**
Status: Custom Email Drafting & Gmail Drafts (`0011_email_drafts`) complete (`133 passed` in `pytest`, `105 files already formatted`, Ruff clean, React ESLint & Vite production build clean).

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
- [x] **M5 — Local dashboard**
  - [x] M5.1: Loopback FastAPI endpoints & in-process discovery worker (`app/api.py`, `app/dashboard_service.py`) for source YAML editing (`GET/POST /api/sources`, `PATCH /api/sources/{id}`), base64/URL/text profile import & review/snapshot/delete, single-run discovery start/cancel/polling, bulk URL & hiring-post intake, missing-link attachment (`PATCH /api/jobs/{id}`), merge/split duplicates, and PII-free CSV/JSON export (`GET /api/export`)
  - [x] M5.2: Minimal React + TypeScript dashboard (`frontend/src/App.tsx`, `JobsView.tsx`, `ReviewQueueView.tsx`, `DiscoverView.tsx`, `SourcesView.tsx`, `ProfileView.tsx`, `api.ts`, `types.ts`) verified via `eslint .` and `tsc -b && vite build`
  - [x] M5.3: M5 gate end-to-end API integration test (`tests/integration/test_m5_dashboard_api.py`)
- [x] **M6 — Reliability, pilot and packaging**
  - [x] M6.1: Persistent daily UTC cloud quota & token tracker (`app/llm/quota.py`), bounded single-retry backoff (`_post_with_retry`) on transient HTTP `429`/`503`/network errors across providers (`app/llm/providers.py`), `:free`-only OpenRouter enforcement, and quota visibility on `health`, `/api/health`, and `/api/discover/status`
  - [x] M6.2: Stale/abandoned `"running"` run reconciliation (`reconcile_stale_running_runs` in `app/discovery/scheduler.py`) preserving partial jobs on recovery, idempotent repeat-run verification, and `restore <archive> --to <dir>` CLI (`app/backup.py`, `app/cli.py`) including `sources.yaml` and `scoring.yaml`
  - [x] M6.3: Synthetic M6 evaluation benchmark (`app/evaluation.py` measuring top-K precision, relevant recall vs title-only baseline, and zero ineligible leakage), Windows helper scripts (`scripts/setup_windows.ps1`, `scripts/run_dashboard.ps1`, `scripts/run_discovery.ps1`), offline/Task Scheduler documentation (`README.md`), and M6 gate test suite (`tests/unit/test_m6_reliability_and_eval.py`)
- [x] **A1 — Application Agent Data Model, Identity Extensions & Safety Policy** (`docs/APPLICATION_AGENT_IMPLEMENTATION_PLAN.md`)
  - [x] `migrations/versions/0010_application_agent.py` adding `application_attempts`, `application_field_fills`, and `qa_bank_entries` tables plus ORM models (`app/models.py`)
  - [x] Extended optional local form-fill fields in `ProfileIdentity` (`app/profile/validator.py`)
  - [x] Strict `PRIVATE`-only provider gate (`assert_private_application_provider`), `click_submit`-free schema (`ApplicationActionProposal`), multi-signal `is_final_submission_button`, legal/consent lock, and resume SHA-256/path traversal guard (`app/application/policy.py`, `tests/unit/test_application_policy.py`)
- [x] **A2 — Viewport-Aware Browser Observation & Application Form Executor**
  - [x] Upgraded `app/discovery/browser.py` (`_DOM_INSPECT_SCRIPT`) with viewport-proximity sorting and dynamic scroll-offset `visible_text` slicing so scrollable feeds surface items beyond the first 60 nodes
  - [x] Implemented `app/application/browser.py` (`observe_form_bounded`, `launch_application_context`, `install_application_host_route`, `execute_application_action`) with label binding, CAPTCHA/login gates, verified file uploads, and live DOM TOCTOU anti-submit re-checks (`tests/unit/test_application_browser.py`)
- [x] **A3 — Batched Field Mapper, Approved Q&A Bank & LLM-Directed Application Agent**
  - [x] Approved reusable Q&A bank CRUD + question matcher (`app/application/qa_bank.py`)
  - [x] Tier 1 deterministic mapper + Tier 2 single batched `PRIVATE` LLM field mapper/grounded screening drafter (`app/application/mapper.py`)
  - [x] LLM-directed application loop (`app/application/agent.py`) enforcing Hard Stop 1 (`prepare_application_attempt`), screening draft approval pause (`awaiting_answer_approval`), Hard Stop 2 (`ready_for_final_review` with 0 auto-submits), and manual confirmation (`confirm_application_submitted`, `tests/unit/test_application_agent.py`)
- [x] **A4 — Application Agent FastAPI Routes, Worker Lock & CLI Commands**
  - [x] Shared service helpers (`app/application/service.py`), local private identity persistence (`local_identity.json` merged by `resolve_active_profile`), and single-active `ApplicationWorkerManager`
  - [x] CSRF-protected `/api/applications/attempts*`, `/api/profile/identity`, and `/api/profile/qa-bank*` routes (`app/api.py`) plus `apply` and `qa` CLI subcommands (`app/cli.py`, `tests/integration/test_application_api.py`)
- [x] **A5 — Dashboard UI Controls & Live Controlled Pilot Prep**
  - [x] Added Hard Stop 1 preparation in `JobsView.tsx`, HITL session controls & pending screening approval editor + Hard Stop 2 manual submission confirmation in `ApplicationsView.tsx`, and Local Extended Identity & Q&A Bank editor in `ProfileView.tsx` (`App.tsx`, `api.ts`, `types.ts`)
  - [x] Updated `README.md` with HITL application Hard Stops, private local-only policy, and supervised single-portal pilot instructions
- [x] **Custom Email Drafting & Gmail Drafts (`0011_email_drafts`)**
  - [x] Migration `0011_email_drafts` + `EmailDraft` ORM model (`app/models.py`), `app/email_drafting.py` (`PRIVATE` Ollama/deterministic drafter, verified PDF/DOCX MIME attachments, PKCE `gmail.compose` OAuth client/token storage in `keyring` with `drafts.create`-only upload)
  - [x] CSRF-protected `/api/email-drafts*` & `/api/gmail/oauth/*` API routes (`app/api.py`), `email draft|list|save-gmail|gmail-setup|gmail-connect` CLI commands (`app/cli.py`), React `EmailDraftsView.tsx`, and `tests/unit/test_email_drafting.py` + `tests/integration/test_email_drafts_api.py`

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
- M5 profile uploads avoid `python-multipart` and reject arbitrary filesystem path strings (`extra="forbid"`), decoding owner-selected base64 uploads (<=10 MB, `.pdf/.docx/.txt/.md/.csv`) strictly into managed workspace runtime directories behind Host/Origin/SameSite-cookie/CSRF checks. Exports explicitly exclude candidate PII and local paths.
- M6 enforces a deterministic UTC daily cloud budget (`daily_cloud_request_budget`, persisted in `data/provider_quota.json`) and shared `_post_with_retry` bounded single-retry handling on transient failures while keeping zero paid OpenRouter fallback and offline Ollama/manual-intake operation intact.
- A1–A5 enforce strict `PRIVATE`-only inference (`assert_private_application_provider`), a `click_submit`-free schema (`ApplicationActionProposal`), multi-signal + live DOM TOCTOU anti-submit checks (`is_final_submission_button` + pre-click DOM re-evaluation), viewport-aware observation across both `app/discovery/browser.py` and `app/application/browser.py`, single-batched `PRIVATE` LLM field mapping (`map_form_fields_batched`), and a separate `app_browser_profile` headed context so Hard Stops 1 & 2 preserve human control.
- Custom Email Drafting enforces `PRIVATE`-only inference (`OllamaProvider` / deterministic verified fallback, blocking cloud models with `PrivacyPolicyError`), constructs RFC-2822 MIME messages with optional SHA-256-verified resume attachments, and authorizes strictly `gmail.compose` against `users/me/drafts` (never sending emails automatically).

## Test Results
- `uv lock` & `uv sync --locked` — passed (`50` packages, including `pypdf==5.9.0`, `python-docx==1.2.0`, `playwright==1.66.0`, `keyring==25.7.0`).
- Live connectivity check (`keyring` -> `GroqProvider` `qwen/qwen3.8-27b` & `GeminiProvider` `gemini-3.5-flash-lite`) — both returned valid structured JSON `{"ok": true}` on synthetic non-PII ping prompts.
- Live local Ollama check (`OllamaProvider` `qwen3.5:4b` on `http://127.0.0.1:11434`) — `qwen3.5:4b` (`3.3 GB`) pulled and verified live (`{"ok": true, "skills": ["Python"]}`, `48.93s` CPU cold start, `44` prompt / `280` completion tokens).
- `uv run pytest --tb=short` — passed (`133 passed, 1 warning in 58.31s`, covering M0–M6, A1–A5, `tests/unit/test_email_drafting.py`, and `tests/integration/test_email_drafts_api.py`).
- `uv run ruff check .` — passed (`All checks passed!`).
- `uv run ruff format --check .` — passed (`105 files already formatted`).
- `scripts/*.ps1` PowerShell AST validation (`System.Management.Automation.Language.Parser::ParseFile`) — passed (`setup_windows.ps1`, `run_dashboard.ps1`, `run_discovery.ps1`).
- Frontend `npm run lint` & `npm run build` (`tsc -b && vite build`) — passed (`40 modules transformed`, built `dist/index.html` cleanly in `975ms` including `EmailDraftsView.tsx`).

## Known Issues & External Blockers
- Live external aggregator URLs and official company career portals (`config/sources.yaml`) remain disabled until the owner provides approved URLs and marks `access_status: approved` + `enabled: true` for live runs.
- Standalone Playwright Chromium binary is not downloaded in `%LOCALAPPDATA%\ms-playwright`; `launch_isolated_context` falls back cleanly to system Microsoft Edge / Google Chrome headless channels.
- Live GitHub public API and public portfolio URL fetching were verified with mocked `httpx.MockTransport` in default tests; live network runs depend on owner URLs.

## Exact Next Implementation Task
- M0–M6 and A1–A5 implementation and fixture tests are complete. Gmail integration, outreach, analytics, and self-learning remain excluded.
- Next operational step (supervised live portal validation): enable `$env:JOB_ENGINE_ENABLE_LOCAL_LLM="true"` and `$env:JOB_ENGINE_ENABLE_FORM_ASSISTANT="true"`, save extended local identity & approved Q&A answers in the Profile tab (`local_identity.json` + `qa_bank_entries`), prepare one `ready` job, and supervise one live headed portal run up to Hard Stop 2 before expanding portal coverage.
