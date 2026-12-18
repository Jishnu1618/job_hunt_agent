# Job Discovery & Candidate Intelligence Engine

A local-first Windows application for LLM-directed job discovery, multi-source candidate profile intelligence, deduplication, and explainable ranking.

> **Authoritative specification:** [JOB_DISCOVERY_RANKING_SPEC.md](JOB_DISCOVERY_RANKING_SPEC.md)  
> **Implementation progress:** [docs/PROGRESS.md](docs/PROGRESS.md)

## Prerequisites (Windows PowerShell)

- Python 3.12 or 3.13 (`C:\Python_new\python.exe` — verified with CPython 3.13.12)
- [`uv`](https://docs.astral.sh/uv/)
- Microsoft Edge / Google Chrome (or `uv run playwright install chromium` for dedicated Playwright Chromium binaries)
- Optional frontend build tooling: Node.js 22+ & npm

## Setup, Initialization & Verification

```powershell
uv sync --locked
uv run python -m app.cli init
uv run python -m app.cli health
uv run python -m app.cli sources list --path config/sources.example.yaml
uv run python -m app.cli discover --source <approved_source_id> --sources config/sources.yaml
uv run python -m app.cli discover --all --sources config/sources.yaml
uv run python -m app.cli intake urls --urls-file <urls.txt>
uv run python -m app.cli intake post --text "<copied hiring post>" --post-url "<https-post-url>"
uv run python -m app.cli jobs queue --state needs_link
uv run python -m app.cli jobs attach-link <job_id> --url "<https-job-url>"
uv run python -m app.cli rank --high-fit --explain --export data/ranked.json
uv run uvicorn app.api:app --host 127.0.0.1 --port 8000
uv run python -m app.cli profile import --type resume --path <local-pdf-or-txt> --label backend
uv run python -m app.cli profile review --status proposed
uv run python -m app.cli profile snapshot
uv run python -m app.cli profile validate --path config/profile.example.json
uv run python -m app.cli backup
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
```

### Private Data & Credentials (Windows)

- Store real runtime data outside the workspace when ready (e.g. set `JOB_ENGINE_DATA_DIR=%LOCALAPPDATA%\JobIntelligence\data` in `.env`).
- Never commit `.env`, `config/profile.json`, `config/sources.yaml`, `config/targets.yaml`, `data/`, or `resumes/`.
- Configure optional cloud LLM API keys via Windows Credential Manager (`keyring` service `hitl-job-engine`, accounts `groq_api_key`, `gemini_api_key`, `openrouter_api_key`) or runtime environment variables (`GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`). Local private tasks use loopback Ollama (`http://127.0.0.1:11434`) when enabled.

### LLM Providers, APIs & Keys (Windows)

All LLM providers are **off by default** (`enable_local_llm=false`, `enable_public_llm=false`, `enable_sanitized_cloud_planning=false`) so nothing leaves your machine unless you enable a provider. Private raw resumes/transcripts/personal details are restricted strictly to local inference; cloud providers (`groq` / `gemini` / `openrouter`) only receive sanitized non-PII technical search summaries (`SANITIZED`) or public webpage/JD content (`PUBLIC`).

| Role / Layer | Provider | Default Model | Windows Env / Keyring Setup |
| --- | --- | --- | --- |
| **Private profile intelligence** | **Ollama (Local)** | `qwen3.5:4b` | Install Ollama (`ollama serve`, `ollama pull qwen3.5:4b`) and set `JOB_ENGINE_ENABLE_LOCAL_LLM=true` |
| **Primary discovery agent** | **Groq (Cloud)** | `qwen/qwen3.8-27b` | Keyring `hitl-job-engine` / `groq_api_key` (or `GROQ_API_KEY`) + `JOB_ENGINE_ENABLE_PUBLIC_LLM=true`, `JOB_ENGINE_PUBLIC_LLM_PROVIDER=groq`, `JOB_ENGINE_ENABLE_SANITIZED_CLOUD_PLANNING=true` |
| **High-volume public JD processing** | **Gemini (Cloud)** | `gemini-3.5-flash-lite` | Keyring `hitl-job-engine` / `gemini_api_key` (or `GEMINI_API_KEY`) + `JOB_ENGINE_BULK_PUBLIC_LLM_PROVIDER=gemini` |
| **Optional cloud backup** | **OpenRouter (`:free`)** | `meta-llama/llama-3.3-70b-instruct:free` | Keyring `hitl-job-engine` / `openrouter_api_key` (or `OPENROUTER_API_KEY`) + `JOB_ENGINE_PUBLIC_LLM_PROVIDER=openrouter` |

Store API keys cleanly in Windows Credential Manager (never in git files):

```powershell
uv run python -c "import getpass, keyring; keyring.set_password('hitl-job-engine', 'groq_api_key', getpass.getpass('Groq API key: '))"
uv run python -c "import getpass, keyring; keyring.set_password('hitl-job-engine', 'gemini_api_key', getpass.getpass('Gemini API key: '))"
```

## Current Milestone Status

- **M0 (Foundation & Feasibility):** Complete (`init`, `health`, `sources list`, unified `app/llm/` contracts & privacy policy, redacted logging, synthetic fixtures, `playwright` + `keyring`, and local Playwright HTML fixture test).
- **M1 (Candidate Profile Ingestion & Review):** Complete (`profile_sources` / `profile_evidence` / `profile_versions` migration `0007`, `pypdf` / `python-docx` / TXT / Markdown / transcript CSV / public portfolio URL / bounded GitHub repo ingestion, scanned-PDF detection, conflict flagging, coursework vs. employment isolation, independent per-resume coverage, and `profile import|review|snapshot|delete` CLI).
- **M2 (LLM-Directed Browser Discovery — One Aggregator):** Complete (`discovery_runs` migration `0008`, `app/discovery/policy.py`, `app/discovery/browser.py`, `app/discovery/agent.py`, `discover --source <id>` CLI, isolated Playwright contexts, ephemeral element IDs, SSRF/host route blocking, per-source budgets, `kill_switch.flag` cancellation, 4-tier `Ollama` + `Groq` + `Gemini` hybrid routing, and multi-page Playwright fixture + adversarial safety tests).
- **M3 (Multi-Source Aggregation & Manual Intake):** Complete (`0009_discovery_queues_and_intake` migration, `app/discovery/scheduler.py`, `app/discovery/intake.py`, priority-ordered + rotated scheduling with `60/30/10` category budgeting & failure isolation, cross-source richer-JD dedup while preserving separate requisitions, bulk URL / source homepage / restricted-URL handling, missing-link `needs_link` hiring-post queue, and `discover --all` / `intake` / `jobs queue|attach-link|merge|split-duplicate` CLI).
- **M4 (JD Intelligence, Ranking & Resume Recommendation):** Complete (`app/jd_intelligence.py` cached structured JD extraction by `(jd_hash, extractor_version)` with OR-group parsing, `load_candidate_profile_from_snapshot` verified M1 evidence integration including coursework & projects without inventing employment experience, contextual evidence pairing & synonym labeling, range bounds `[fit_lower, fit_upper]` + `evidence_coverage` + `not_applicable` weight renormalization, independent `60/30/10` per-resume recommendation with runner-up & master-gap disclosure, and `rank --eligibility|--queue|--min-score|--high-fit|--explain|--export` CLI).
- **M5 (Local Dashboard):** Complete (loopback FastAPI API in `app/api.py` + `app/dashboard_service.py` with Host/Origin/SameSite-cookie/CSRF protection for profile upload/URL/paste import, evidence review, snapshot preferences, YAML source configuration, in-process single-run discovery start/cancel/status polling, bulk URL/hiring-post intake, ranked jobs explainability, missing-link attachment, duplicate merge/split, and PII-free CSV/JSON export; built React/Vite UI in `frontend/`).
- **Live Status:** Live Groq (`qwen/qwen3.8-27b`) and Gemini (`gemini-3.5-flash-lite`) API connectivity verified from Windows Credential Manager (`keyring`); browser discovery verified against multi-page `127.0.0.1` Playwright fixtures and `FakeLLMProvider` while real external aggregators await owner-approved URLs.

See [docs/PROGRESS.md](docs/PROGRESS.md) for the **M2–M6** roadmap.
