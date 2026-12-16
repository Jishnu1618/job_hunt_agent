# Development progress

Authoritative specification: `JOB_DISCOVERY_RANKING_SPEC.md` (sole authority for current build)
Current milestone: **M2 — Browser discovery vertical slice (one aggregator)** (M0 & M1 Complete)
Status: M1 gate passed; ready to start M2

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
- [ ] **M2 — Browser discovery vertical slice (one aggregator)**
  - [ ] M2.1: Playwright observation, ephemeral element IDs, typed action contract (`observe`, `search`, `select_filter`, `open_listing`, `scroll`, `next_page`, `back`, `expand_description`, `extract_jobs`, `finish`, `needs_human`), SSRF/host policy, cancellation & budgets
  - [ ] M2.2: LLM observe/reason/act/extract loop with `FakeLLMProvider` on synthetic multi-page aggregator HTML fixtures + one owner-approved live aggregator pilot
- [ ] **M3 — Multi-source aggregation and manual intake**
- [ ] **M4 — JD intelligence, ranking and resume recommendation**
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

## Test Results
- `uv lock` & `uv sync --locked` — passed (`50` packages, including `pypdf==5.9.0`, `python-docx==1.2.0`, `playwright==1.66.0`, `keyring==25.7.0`).
- `uv run pytest -q` — passed (`97 passed`, including M1 PDF/DOCX/CSV/GitHub/conflict/snapshot/deletion tests and local `127.0.0.1` Playwright fixture test).
- `uv run ruff check .` — passed (`All checks passed!`).
- `uv run ruff format --check .` — passed (`72 files already formatted`).

## Known Issues & External Blockers
- Live Ollama, Groq, and OpenRouter endpoints remain unverified live until owner enables them and configures local Ollama / `keyring` API keys.
- Live aggregator URLs and company career portals (`config/sources.yaml`) require owner-supplied URLs and explicit access approval before M2 live runs.
- Live GitHub public API and public portfolio URL fetching were verified with mocked `httpx.MockTransport` in default tests; live network runs depend on owner URLs.

## Exact Next Implementation Task
- **M2, Task 1:** Implement Playwright page observation (`observe_bounded`), ephemeral element ID snapshot mapping, typed browser action schema (`observe`, `search`, `select_filter`, `open_listing`, `scroll`, `next_page`, `back`, `expand_description`, `extract_jobs`, `finish`, `needs_human`), SSRF/allowed-hosts policy enforcement, and cancellation/budget controls in `app/discovery/browser.py` + `app/discovery/policy.py` with synthetic multi-page HTML fixtures.
