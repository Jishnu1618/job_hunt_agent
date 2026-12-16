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
- Configure optional cloud LLM API keys via Windows Credential Manager (`keyring` service `hitl-job-engine`, accounts `groq_api_key` / `openrouter_api_key`) or runtime environment variables (`GROQ_API_KEY`, `OPENROUTER_API_KEY`). Local private tasks use loopback Ollama (`http://127.0.0.1:11434`) when enabled.

## Current Milestone Status

- **M0 (Foundation & Feasibility):** Complete (`init`, `health`, `sources list`, unified `app/llm/` contracts & privacy policy, redacted logging, synthetic fixtures, `playwright` + `keyring`, and local Playwright HTML fixture test).
- **M1 (Candidate Profile Ingestion & Review):** Complete (`profile_sources` / `profile_evidence` / `profile_versions` migration `0007`, `pypdf` / `python-docx` / TXT / Markdown / transcript CSV / public portfolio URL / bounded GitHub repo ingestion, scanned-PDF detection, conflict flagging, coursework vs. employment isolation, independent per-resume coverage, and `profile import|review|snapshot|delete` CLI).

See [docs/PROGRESS.md](docs/PROGRESS.md) for the **M2–M6** roadmap.
