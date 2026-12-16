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
uv run python -m app.cli discover --targets config/targets.example.yaml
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

Phases 0, 1, 2, and Phase 3 core dashboard/API tasks (Tasks 1–4) are complete:
- **Phase 0:** Project packaging, `uv.lock`, `.gitignore`, validated local settings ([app/settings.py](app/settings.py)), synthetic configs, SQLite/Alembic migrations, profile/resume validator ([app/profile.py](app/profile.py)), and SQLite backup/restore ([app/backup.py](app/backup.py)).
- **Phase 1:** Greenhouse/Lever/Ashby adapters, deduplication/upsert ([app/discovery/dedup.py](app/discovery/dedup.py)), SSRF-safe manual URL and pasted-JD import ([app/discovery/manual.py](app/discovery/manual.py)), and discovery/list CLI.
- **Phase 2:** Deterministic 100-point rubric and 80/20 resume comparison ([app/ranking.py](app/ranking.py), [config/scoring.yaml](config/scoring.yaml)), score caching, triage and human-confirmed application recording ([app/tracking.py](app/tracking.py)), and disabled-by-default public-only JD extraction ([app/intelligence.py](app/intelligence.py)).
- **Phase 3 (Backend + Core UI):** Recruitment events, deadline-sorted tasks, 14-day inactivity/follow-up flags ([app/tracking.py](app/tracking.py)), mocked Gmail read-only MIME decoding/classification/matching and review queue ([app/inbox.py](app/inbox.py)), loopback-only FastAPI API with Host/Origin/session/CSRF checks ([app/api.py](app/api.py)), and React/TypeScript/Tailwind SPA ([frontend/](frontend/)) with Today, Jobs, Applications, and Inbox Review views.

Remaining Phase 3 items (live Gmail OAuth consent and optional local Ollama email extraction) and Phases 4–6 are tracked in [docs/PROGRESS.md](docs/PROGRESS.md).
