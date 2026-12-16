# Local-First HITL Job Engine (v3)

A single-user, local-first Windows application for job discovery, deterministic profile-grounded ranking, application tracking, and optional deterministic Human-in-the-Loop (HITL) form assistance.

> **Authoritative specification:** [MASTER_SPEC_V3.md](MASTER_SPEC_V3.md)  
> **Development & safety rules:** [AGENTS.md](AGENTS.md)  
> **Implementation status:** [docs/PROGRESS.md](docs/PROGRESS.md)

## Prerequisites (Windows PowerShell)

- Python 3.12 or 3.13 (`C:\Python_new\python.exe` — verified with Python 3.13.12)
- [`uv`](https://docs.astral.sh/uv/)

## Setup & Verification

```powershell
uv sync --locked
uv run alembic upgrade head
uv run python -m app.cli profile validate --path config/profile.example.json
uv run python -m app.cli discover --targets config/targets.example.yaml --refresh-plan
uv run python -m app.cli discover --targets config/targets.example.yaml --refine
uv run python -m app.cli screen --profile config/profile.example.json
uv run python -m app.cli import-job --company "Example Co" --title "Backend Intern" --jd-text "Python and SQL"
uv run python -m app.cli rank
uv run python -m app.cli jobs list
uv run python -m app.cli jobs shortlist 1
uv run python -m app.cli applications record 1 --confirm
uv run python -m app.cli backup
uv run uvicorn app.api:app --host 127.0.0.1 --port 8000
uv run pytest -q
uv run ruff check .
uv run ruff format --check .

# Frontend (React / Vite / Tailwind)
cd frontend
npm ci
npm run lint
npm run build
```

## Current Scope

Under the v3.1 Hybrid Agentic specification (`AGENTS (1).md`, `MASTER_SPEC_V3 (1).md`):
- **Phase 0 (Complete):** Project packaging, `uv.lock`, `.gitignore`, validated local settings ([app/settings.py](app/settings.py)), synthetic configs, SQLite/Alembic migrations, profile/resume validator ([app/profile.py](app/profile.py)), and SQLite backup/restore ([app/backup.py](app/backup.py)).
- **Phases 1A–1D (Complete — fixture-verified):** Greenhouse/Lever/Ashby adapters with explicit `AdapterCapabilities`, deduplication/upsert ([app/discovery/dedup.py](app/discovery/dedup.py)), SSRF-safe manual URL & pasted-JD import ([app/discovery/manual.py](app/discovery/manual.py)), sanitized search planner & cache ([app/discovery/planner.py](app/discovery/planner.py)), batched semantic relevance screening with evidence verification & backlog persistence ([app/discovery/relevance.py](app/discovery/relevance.py)), and bounded search refinement loop ([app/discovery/search.py](app/discovery/search.py)).
- **Phase 2 (Core + Screening Reuse Complete):** Deterministic 100-point rubric and 80/20 resume comparison ([app/ranking.py](app/ranking.py), [config/scoring.yaml](config/scoring.yaml)), score caching with Phase 1C fact reuse, triage and human-confirmed application recording ([app/tracking.py](app/tracking.py)), and disabled-by-default public-only JD extraction ([app/intelligence.py](app/intelligence.py)).
- **Phase 3 (Backend + Core UI):** Recruitment events, deadline-sorted tasks, 14-day inactivity/follow-up flags ([app/tracking.py](app/tracking.py)), mocked Gmail read-only MIME decoding/classification/matching and review queue ([app/inbox.py](app/inbox.py)), loopback-only FastAPI API with Host/Origin/session/CSRF checks ([app/api.py](app/api.py)), and React/TypeScript/Tailwind SPA ([frontend/](frontend/)) with Today, Jobs, Applications, and Inbox Review views.

Remaining v3.1 items are tracked in [docs/PROGRESS.md](docs/PROGRESS.md).
