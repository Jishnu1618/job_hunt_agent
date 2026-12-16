# AGENTS.md — Coding Agent Instructions

**Project:** Local-First Hybrid Agentic HITL Job Engine v3.1  
**Applies to:** Any coding agent, IDE assistant or human developer working in this repository.  
**Authoritative specification:** `MASTER_SPEC_V3.md` (read before modifying code).

## 1. Mission and boundaries

Build a simple, reliable, single-user Windows application that plans and discovers jobs intelligently, semantically screens JDs, ranks them against a verified local profile, tracks applications and assists with validated form filling. Use LLMs for understanding and bounded search planning; code controls execution. Work phase by phase. Deliver a working, tested vertical slice before expanding scope.

The user personally approves jobs, reviews all answers, submits applications, handles login/CAPTCHA and sends outreach. The application is not an autonomous application bot. Self-learning, unrestricted browser agents, embeddings/vector databases, distributed workers and complex infrastructure are out of scope. A bounded search refinement loop is permitted only in Phase 1D; no agent framework is required. Do not install or scaffold them.

## 2. Instruction precedence

1. Non-negotiable safety and privacy requirements below.
2. User's explicit current task and approved scope.
3. `MASTER_SPEC_V3.md`, which defines product behavior and phase gates.
4. Existing repository conventions, tests, README and progress log.

The three earlier roadmap documents are historical references. Do not silently reintroduce their conflicting choices. If a requested change conflicts with safety or the current specification, explain the issue and propose a safe alternative. Ask for owner approval only for meaningful scope, architecture, security or destructive changes; otherwise choose the simplest reversible implementation and state the assumption.

## 3. Mandatory safety rules

### 3.1 Human control

- NEVER submit a job application automatically. Never call a submission endpoint, simulate the final click, press Enter to submit, or create a generic browser execution endpoint.
- Approval of a job authorizes preparation only. It does not authorize submitting, sending outreach, accepting an offer or consenting to legal declarations.
- Do not auto-send emails, messages, connection requests or referral requests.
- Do not bypass CAPTCHAs, login challenges, site restrictions, rate limits or platform access controls; do not create throwaway accounts or scrape restricted portals. Use permitted feeds and manual import.
- Do not invent skills, experience, employment dates, work authorization, salary, demographic details, credentials or answers. Missing/uncertain answers require the user.
- Never mark a job APPLIED just because a form was filled, the user pressed Enter or a browser navigation occurred. Require confirmed evidence or explicit human attestation. Do not automatically retry an uncertain submission.

### 3.2 Privacy and credentials

- Use synthetic fixtures and example profiles. Do not open, copy, upload, print or include real resumes, Gmail messages, OAuth tokens, browser cookies, profile values or secrets in coding-agent prompts/context, tests or logs. If an agent can index the workspace, exclude private directories from indexing and agent access; Git ignore alone is insufficient.
- All private processing is local. Cloud inference may receive explicitly classified public job/board text and, only after owner opt-in and preview, minimized sanitized search preferences or field labels. Keep full personal profiles, resumes, private pasted JDs, emails, screenshots, raw DOM, current field values and form answers local. Labels and options may contain private values: default to local-only when uncertain. Use task-specific input builders rather than serializing entire objects. Never send private payloads to Groq/OpenRouter or other remote models.
- No cloud fallback for private tasks. If Ollama is unavailable, fall back to rules/manual review, not a cloud service.
- Never commit secrets. Use Windows Credential Manager/keyring for runtime credentials. Example config contains placeholders only. Do not request actual secrets in chat; document how the owner configures them locally.
- No raw personal values or full prompts in logs. Redact errors, URLs with secrets, headers and token values. Do not add telemetry or remote logging.

### 3.3 Local and external execution

- API listens on `127.0.0.1`; require local authorization, valid Host/Origin and CSRF protection for mutations. No wildcard CORS, LAN binding, insecure debug endpoint or exposed arbitrary execution capability.
- Treat all URLs, job descriptions, emails and webpage text as untrusted. Validate public HTTPS URLs and every redirect; reject private/reserved addresses and unsupported hosts; use a pasted-JD fallback. No automatic link-following from email.
- LLMs may propose search plans/refinements, classify relevance, extract facts, map field labels and draft text. Validate output with Pydantic and contextual checks. The only agentic loop is a bounded read-only search dispatcher: Python validates proposals and calls configured source adapters, never arbitrary tools/URLs. Never grant a model direct tool execution, browser control, shell access or database write privileges.
- Use bounded requests, timeouts, response sizes, retries and quotas. Stop on access blocks. Never activate paid billing or use an undocumented fallback.
- Use a dedicated browser profile and headed Playwright only for approved supported layouts. Never attach to the user's personal browser or import cookies. Test form safety against synthetic fixtures. If safe handover or submission blocking is uncertain, leave automation disabled and use manual mode.
- Kill switch must stop new automation and be checked between actions. Stop only owned worker/browser resources; do not kill unrelated programs. Keep manual tracking available.

## 4. Development style: simple first

- Use Python, SQLAlchemy, SQLite, Alembic, FastAPI, React/Vite and Playwright as specified. Do not add dependencies because they are fashionable. No Redis/Celery/Docker/PostgreSQL, agent frameworks or extra services unless separately approved.
- Keep one source of truth for business logic. CLI and API call the same service functions; UI does not duplicate eligibility or scoring logic.
- Prefer ordinary functions, typed dataclasses/Pydantic models and small modules. Use a minimal adapter interface only where multiple integrations require it. No speculative abstractions, base class hierarchies, factories or generic plugin architecture.
- Use deterministic rules for identity, scoring, validation, execution and analytics; use LLMs where semantic understanding and adaptive search are needed. Build fake provider tests first; live inference requires configuration and owner permission. Always preserve a visible rules/manual fallback. Do not misrepresent a rules-only fallback as full semantic search.
- Use clear names, explicit error handling, small functions and type annotations. Avoid broad `except Exception` that hides errors; boundary-level handling may log a redacted error and return a defined failure result.
- Use SQLAlchemy transactions, foreign keys, unique keys and migrations. Do not create/update production schema implicitly at app startup. Preserve history and actual submitted resume IDs.
- Store UTC timestamps consistently and retain uncertainty in dates/statuses. Never invent values for missing data. Use `None`/explicit unknown states.
- Add the smallest number of files needed. Do not generate empty future directories or unused boilerplate.

## 5. Start-of-task checklist

Before editing:

1. Read `MASTER_SPEC_V3.md`, this file, `README.md` and `docs/PROGRESS.md` if present.
2. Inspect repository tree, `git status --short`, dependency files and relevant existing tests. Do not inspect private runtime directories.
3. Identify the current phase, the exact task, its dependencies and acceptance criteria. If the repository already implements part of a phase, preserve it and fill the gap; do not rewrite from scratch.
4. State a short plan (usually 3–5 steps), files likely affected and safety assumptions. Keep scope to one logical task.
5. Run relevant existing tests before changes when feasible. Record any pre-existing failures separately.

Never revert unrelated user edits, reset branches, delete production data or overwrite real configuration. Do not run `git clean -fdx`, `git reset --hard`, broad delete commands, destructive migrations, or install system-level software without explicit approval. Do not commit/push, create schedules or initiate real external actions unless requested.

## 6. Implementation loop (every task)

1. **Define contract:** inputs, outputs, error cases and safety boundary. Use the specification rather than inventing conflicting APIs.
2. **Write tests:** add focused synthetic fixtures and regression checks. For security-sensitive work, write failure/abuse tests first.
3. **Implement minimal code:** make the smallest change that satisfies the contract. Do not mix refactors, UI redesigns or unrelated features into the task.
4. **Validate:** run focused tests, lint and applicable type checks, then relevant integration tests. Use temporary DBs and mocked network clients.
5. **Inspect diff:** verify no secrets, generated private data, unrelated edits, hidden network calls, removed checks or unnecessary dependencies.
6. **Document:** update README only for actual commands/features; update `docs/PROGRESS.md` with task status, tests run, decisions and next dependency.
7. **Report:** summarize changes, tests and actual results, limitations and next small task. If tests cannot run, explicitly state why and leave the gate open.

Do not mark a phase complete if any required test or acceptance criterion is unresolved. Never weaken safety checks, skip failing tests or mock away the behavior that a test is intended to validate merely to obtain a passing result.

## 7. Ordered development queue

Complete phases sequentially; the detailed gates live in `MASTER_SPEC_V3.md` §9. Within the current phase, select one unchecked item from `docs/PROGRESS.md`. If this file is missing, initialize it using the queue below. Do not implement later phases automatically in the same task.

| Phase | Task order | Stop condition |
|---|---|---|
| 0 | Project setup → settings/examples → DB/migrations → profile validator → test backup | Reproducible local setup and passing foundation tests |
| 1A | Normalized job schema → Greenhouse fixtures/adapter → dedup/upsert → Lever → Ashby → manual import → CLI; optional permitted search feed | Broad retrieval safe and idempotent; distinct jobs preserved |
| 1B | Typed search profile/plan → manual template → fake LLM → validation/cache → source-aware execution | Validated search strategy expands aliases and never adds unapproved endpoints |
| 1C | Batched relevance → evidence and conservative blockers → cache/states → coverage summary | Nonstandard titles survive, uncertain/unscreened candidates remain visible |
| 1D (optional) | Run budget/history → validated second proposal → stop tests | Useful additional coverage without repeat fetches; may defer explicitly |
| 2 | Structured JD extraction → skill aliases/filters → rubric → resume comparison → cache → triage/manual application tracking | Intelligent CLI MVP; transparent degraded rules-only mode if AI unavailable |
| 3 | Events/tasks → Gmail mocked sync → review queue → local API security → React core views → optional local parsing | Manual tracking and reviewed inbox events work end-to-end |
| 4A | Attempt state and stop controls → synthetic form fixtures → one deterministic adapter → validation → human handover → Q&A → optional further ATS adapters | Safety tests pass; unsupported portals manual |
| 4B | Safe field descriptors → alias mapping → fake/local LLM mapper → contextual validation → existing executor | Alternate labels supported; invalid/stale mappings cannot execute |
| 4C | Scoped Q&A → grounded local drafts → user approval → supported field/copy | No unsupported facts, no automatic consent or submit |
| 5 | Profile/resume UI → SQL analytics → skill-gap counts → local draft templates | Accurate, local-only insights and copy-only drafts |
| 6 | Sync orchestration/lock → scheduler instructions → recovery → retention/backup → release regression/pilot | Stable local release; documented failures and fallback |

Phase 0 should be the first task in an empty repository. A first coding task should not install Playwright, Ollama models, npm packages or Gmail OAuth libraries unless needed by that task. Add them when their phase starts; feasibility checks can be documented/skipped until owner supplies access.

## 8. Integration-specific implementation guidelines

### Discovery

Create a normalized schema and pure adapter mapping function before network code. Mock source responses. Separate fetch/parse from DB upsert. Use provider + board + external ID for exact identity, verified requisition/canonical URL for trusted cross-source identity, and review for uncertain duplicates. Failed/partial fetch must not close listings. Do not claim a live source works until a permitted smoke test succeeds. Declare whether an adapter supports full board listing, query search or detail fetching. Retrieve complete board listings rather than enforcing title filters. Never emulate search by repeatedly polling the same static feed.

### Intelligent search planner and relevance

Implement 1B and 1C as ordinary typed Python functions. Use a manual query/alias template first, then an LLM provider behind the same contract. Validate plans against approved source/target IDs, query lengths, allowed filters and budget; never let a model invent a URL or source. For semantic screening, store all valid unique postings first. Use JD text and title together, not exact title alone. Exclude only confirmed hard blockers from default recommendations; uncertain, unlikely and not-screened jobs remain accessible. Validate one classification per known job ID and evidence against supplied excerpts. Partial or invalid responses become uncertain; budget exhaustion becomes not-screened. Cache by JD/profile/classifier versions, and reuse extracted JD facts for ranking.

For 1D, if enabled, wrap existing functions in a simple for-loop with at most 3 total rounds by default. Respect the central request/token/time budgets and per-source limits in the master spec. Use prior results and coverage counts for a second proposal only when useful; deduplicate queries/targets across the run. Stop on no new results, repeated plans, no permitted untried action, goal, cancellation, timeout or quota. Return partial results with reason and backlog. Test with fake sources showing an unusual-title job and improved second-pass coverage. Do not install a multi-agent framework, add unrestricted tool calling or train from feedback. Do not promise broad web coverage without an actual permitted query-capable source.

### Ranking

Implement structured JD extraction with evidence and mandatory/preferred/unknown distinctions first, reusing valid discovery facts. Implement pure factor functions and unit tests for aliases, unknowns, hard blockers, weights, ranges and deterministic ordering. Validate weights total 100. Return explanation and evidence; do not ask an LLM for a personal fit score. Use verified resume tags and profile evidence. Cache extraction and ranking with appropriate versions. No embeddings, feedback training or predictive scoring in this release.

### Gmail and tracking

Begin with manual application records and synthetic messages. Use read-only OAuth; no send/write scopes. Deduplicate by message ID, keep proposed events separate from confirmed events and require review of proposed state changes in this release. Handle multiple jobs at the same company, repeated/rescheduled events, timezone uncertainty and out-of-order messages. Never overwrite a confirmed status with an ambiguous or stale email. Preserve separate tasks for multiple deadlines. Keep raw email content out of persistent logs/storage by default.

### Form assistant

Implement a narrow adapter with an explicit supported host/layout and typed operations. Do not expose unrestricted browser actions. First build a synthetic fixture with required fields, alternate submit pathways and unexpected navigation. Add tests for keyboard/implicit/JS submissions, unknown network actions, consent, unknown fields, CAPTCHA, cancellation and false success. Use per-adapter action/network restrictions; a text-only blocker is not sufficient. If any safety guarantee is uncertain, do not enable that adapter. Hand off to the user only after automation is stopped. Test submission verification with fixture outcomes and explicit human attestation, never real test applications. Real form preparation requires owner opt-in and verified portal support.

After Phase 4A passes, implement Phase 4B: inspect only supported forms; generate field descriptors with stable snapshot IDs and safe labels/types/options; prefer deterministic aliases and use LLM mapping only for unresolved fields. Local inference by default, cloud only for explicitly approved sanitized descriptors. Never pass raw DOM/current values or provide browser tools. Output is a proposed mapping to whitelisted profile keys or `requires_review`, not a selector or action. Validate field identity, snapshot freshness, semantic intent, compatible type/options and verified local value before passing to the existing executor. Pause on ambiguity, sensitive fields, unsupported widgets or changed page; never expand portal permissions based on a mapping. Re-run all submission safety tests.

In Phase 4C, reuse approved scoped Q&A; generate new screening drafts locally from verified evidence, present them for explicit review and fill only approved text in supported fields. Otherwise copy-only/manual. Never fabricate facts, consent automatically or save unapproved answers. Model failure is not permission to use a cloud provider or relax safety.

### UI/API

Implement the basic data flow before styling. Prefer simple forms, tables and status indicators. Handle loading, empty, error and disabled states. Mutation endpoints validate input, local authorization and origin/CSRF. Avoid using file paths as client IDs. No arbitrary browser commands or submit endpoints. Poll only when needed; avoid WebSockets and elaborate state libraries initially.

### Scheduling and backup

Schedule only read-only discovery/ranking/Gmail sync, never form execution. Prevent overlaps; log counts and redacted failures. Recover interrupted runs without false success or duplicate events. Use SQLite backup API and test restore in a temporary directory. Never replace the live database automatically. Do not create Windows scheduled tasks without user approval; provide tested commands/instructions instead.

## 9. Tests and developer commands

Use `tmp_path` databases, synthetic HTML forms and fake email/model responses. Default test suite must not require internet, API keys, browser login or real PII. Mark optional live read-only smoke tests separately and keep them off by default. Tests must not submit applications or send messages.

Run applicable commands once they exist:

```powershell
uv sync --locked
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
# Optional when configured:
uv run pyright
# Migrations only against a temporary/test database for automated verification:
uv run alembic upgrade head
# Frontend (after Phase 3):
cd frontend
npm ci
npm run lint
npm run build
```

Do not run migration verification against the user's live DB. Configure the test database explicitly before invoking Alembic. If `uv.lock` does not exist during first-time bootstrap, generate it with `uv lock` and review the result; then use locked installs. For frontend, generate and commit the lockfile initially; do not repeatedly regenerate it. Install Playwright browser binaries only when Phase 4 begins and document the local command. Use Windows-compatible paths and PowerShell examples; do not assume Unix tools are installed on the target laptop.

Minimum release checks: exact dedup, unsafe URL rejection, validated search plans, unusual title/JD disagreement, partial classifications and visible backlog, bounded refinement stop tests if enabled, deterministic score and unknown handling, privacy routing, idempotent Gmail review/events, API authorization, no automated submissions in safety fixtures, stale/invalid field mappings, grounded drafts, cancellation, database restore and manual fallback. Add regression tests when bugs are fixed.

## 10. Progress tracking and phase handoff

Maintain `docs/PROGRESS.md` as a concise implementation ledger. Suggested format:

```markdown
# Development progress
Current phase: 0 — Foundation
Status: In progress

- [ ] Initialize project and lockfile
- [ ] Add safe settings and sample config
- [ ] Add database and initial migration
- [ ] Add profile validation
- [ ] Verify backup/restore

## Last completed task
- Change: ...
- Tests actually run: ...
- Results: ...
- Decisions/assumptions: ...
- Known issues / blocked integrations: ...
- Next task: ...
```

Mark items complete only when acceptance criteria pass. Keep known limitations visible. Record substantive architecture choices in a brief note, not a new documentation system. When the owner requests a new feature, update the scope/phase only with their approval. Avoid accumulating contradictory instructions in multiple files.

## 11. Definition of done and final response template

A task is done when the requested behavior works, relevant tests pass, safety boundaries are intact, no private data or unrelated changes enter the diff, and progress is updated. A phase is done only when its full specification gate passes. Do not promise future completion or claim a tool/test ran without evidence.

Report concisely:

```text
Phase / task: ...
Implemented: ...
Files changed: ...
Verification: command(s), pass/fail/not run and reason
Safety: relevant checks and remaining limitations
Next step: one concrete task
```

If a dependency or access is missing, use mocked tests and preserve the manual fallback; clearly distinguish what is implemented from what has been verified on live integrations. Stop at the requested task boundary.

## 12. Suggested first prompt for the coding agent

> Read AGENTS.md and MASTER_SPEC_V3.md. Inspect the existing repository without opening private data. Implement only the first unfinished Phase 0 task: initialize the minimal Python project, dependency lockfile, Git exclusions, synthetic example configuration and basic test setup as appropriate. Do not implement later phases, install browser/AI packages, access live accounts or create a dashboard. Run the relevant tests and report results, decisions and the next task. Update docs/PROGRESS.md. If a repository already exists, preserve its working code and complete only missing foundation work.
