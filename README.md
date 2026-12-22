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
uv run python -m app.cli restore data/backups/<backup.zip> --to <restore-dir>
uv run python -m app.cli qa add --question "Notice period" --answer "Immediate"
uv run python -m app.cli apply prepare <job_id> --resume-id <resume_id>
uv run python -m app.cli apply run <attempt_id>
uv run python -m app.cli apply confirm <attempt_id> --confirm --submitted-now
uv run python -m app.cli email draft --to <recruiter@company.com> --company "<Company>" --role "<Role>" --jd-text "<JD>" --save-to-gmail
uv run python -m app.cli email list
.\scripts\setup_windows.ps1
.\scripts\run_dashboard.ps1
.\scripts\run_discovery.ps1
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
```

### Private Data & Credentials (Windows)

- Store real runtime data outside the workspace when ready (e.g. set `$env:JOB_ENGINE_DATA_DIR="$env:LOCALAPPDATA\JobIntelligence\data"` in your PowerShell session or User environment variables; `.env` is not auto-loaded by `AppSettings`).
- Never commit `.env`, `config/profile.json`, `config/sources.yaml`, `config/scoring.yaml`, `config/targets.yaml`, `data/`, or `resumes/`.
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
- **M6 (Reliability, Pilot & Packaging):** Complete (`app/llm/quota.py` `daily_cloud_request_budget` + bounded single-retry backoff across `Ollama`/`Groq`/`OpenRouter`/`Gemini` with `:free`-only OpenRouter enforcement, stale/abandoned `"running"` run reconciliation into `"interrupted"` preserving partial jobs, backup/restore verification including `sources.yaml` and `scoring.yaml` via `restore <archive> --to <dir>`, synthetic benchmark `app/evaluation.py`, and Windows helper scripts in `scripts/`).
- **A1–A5 (HITL Application Browser Agent):** Complete (`0010_application_agent` migration, `app/application/` policy/browser/qa_bank/batched `PRIVATE` mapper/LLM-directed agent/service, viewport-aware scrolling in discovery & forms, multi-signal TOCTOU anti-submit checks, `apply` & `qa` CLI commands, CSRF-protected API endpoints, and React UI controls in `JobsView`, `ApplicationsView`, and `ProfileView`).
- **Custom Email Drafting & Gmail Drafts (`email_drafts`):** Complete (`0011_email_drafts` migration, `app/email_drafting.py` `PRIVATE`-only email drafter with verified resume attachment + Google OAuth2 `gmail.compose` Drafts API integration, `/api/email-drafts*` & `/api/gmail/oauth/*` endpoints, `app.cli email` commands, and **Email Drafts** UI tab — draft-only, never auto-sends).
- **Live Status:** Live Groq (`qwen/qwen3.8-27b`) and Gemini (`gemini-3.5-flash-lite`) API connectivity verified from Windows Credential Manager (`keyring`), and local Ollama (`qwen3.5:4b`) verified live; discovery, aggregation, M4 ranking, and A1–A5 HITL application prefill are verified against local `127.0.0.1` Playwright fixtures. Supervised single-portal live pilot runs remain owner-triggered.

### HITL Application Browser Agent (Two Hard Stops)

1. **Enable locally:** Set `$env:JOB_ENGINE_ENABLE_LOCAL_LLM="true"` and `$env:JOB_ENGINE_ENABLE_FORM_ASSISTANT="true"`. Form mapping and screening question drafts run strictly on local Ollama (`PRIVATE` — cloud LLMs are blocked by `assert_private_application_provider`).
2. **Hard Stop 1 (Prepare):** On a `ready` job in the dashboard `Ranked Jobs` tab (or `app.cli apply prepare <job_id>`), click **Prepare HITL Application (Hard Stop 1)** and confirm your resume variant.
3. **Prefill & Screening Approval:** Launch **Prefill (Headed)** in `Applications`. Pending screening answers pause at `awaiting_answer_approval`; CAPTCHA/login gates pause at `needs_human`.
4. **Hard Stop 2 (Review & Personal Submit):** The agent blocks submission at multiple DOM/action signals and pauses at `ready_for_final_review` with the headed browser open. Inspect every field, **personally click Submit on the employer portal**, and then click **Confirm Manually Submitted** (`app.cli apply confirm <attempt_id> --confirm`). Test one supported live portal under supervision before expanding portal coverage.

### Custom Email Drafting & Gmail Drafts (`gmail.compose` Draft-Only)

1. **Privacy & Safety:** Emails are drafted strictly locally (`PRIVATE` Ollama `qwen3.5:4b` or deterministic verified fallback) and saved ONLY to **Gmail Drafts** (`drafts.create`); nothing is ever sent automatically.
2. **One-time Gmail OAuth setup:** In Google Cloud Console, enable **Gmail API**, set up OAuth Consent Screen (add your Gmail address as a Test User), create an **OAuth Client ID (Desktop app)**, and enter your Client ID/Secret in the dashboard **Email Drafts -> Configure OAuth Client** (or `app.cli email gmail-setup --client-id ... --client-secret ...`), then click **Connect Gmail Drafts** (`gmail-connect`).
3. **Draft & Attach:** Enter a recipient email address and job description details (or pre-fill from any ranked job), optionally select a verified PDF/DOCX resume to attach, review/edit the generated draft, and click **Save to Gmail Drafts**.

### Offline & Quota-Limited Mode

- **Daily cloud cap:** `JOB_ENGINE_DAILY_CLOUD_REQUEST_BUDGET` (default `50`) persists UTC daily usage and tokens in `<data_dir>/provider_quota.json` and surfaces live counts via `health`, `GET /api/health`, and `GET /api/discover/status`.
- **Zero paid fallback:** Non-`:free` OpenRouter models are rejected before any request is sent (`enforce_llm_privacy_policy`).
- **Offline / quota-exhausted fallback:** Set `JOB_ENGINE_ENABLE_PUBLIC_LLM=false` (or use local Ollama `qwen3.5:4b` with `JOB_ENGINE_ENABLE_LOCAL_LLM=true`) and continue ingesting manual URLs or pasted hiring posts/JDs via `intake` or the dashboard `Discover` tab.

### Optional Windows Task Scheduler & Troubleshooting

- **Scheduled runs:** Run `.\scripts\run_discovery.ps1` once manually to verify `config/sources.yaml`, or schedule it in PowerShell:

```powershell
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument '-NoProfile -ExecutionPolicy Bypass -File "E:\personal agent\scripts\run_discovery.ps1"'
$trigger = New-ScheduledTaskTrigger -Daily -At 9am
Register-ScheduledTask -TaskName "HITLJobDiscovery" -Action $action -Trigger $trigger
```

- **Interrupted runs & emergency stop:** Creating `<data_dir>/kill_switch.flag` halts active discovery cleanly. Abandoned `"running"` runs from crashes are reconciled to `"interrupted"` automatically on `health`, dashboard status polling, or the next `discover --all` run while retaining saved partial jobs.
- **Browser binary fallback:** If `%LOCALAPPDATA%\ms-playwright` Chromium is not installed, `launch_isolated_context` automatically falls back to system Microsoft Edge or Google Chrome headless channels.

See [docs/PROGRESS.md](docs/PROGRESS.md) for the complete **M0–M6** build log.
