# Local-First HITL Job Engine — Master Specification & Implementation Roadmap

**Version:** 3.0 — lean, deterministic implementation  
**Status:** Proposed implementation baseline  
**Companion document:** `AGENTS.md`  
**Target platform:** Windows 10/11, CPU-only laptop, single user  
**Cost target:** No recurring paid software or inference subscriptions

This document supersedes `hitl_job_engine_roadmap_architecture.md`, `hitl_job_engine_roadmap_v2.md` and `hitl_job_engine_master_specification.md` for the current build. It combines their useful features with the architectural corrections from the review. Older documents are historical references, not additional implementation requirements. `AGENTS.md` defines the development procedure and safety rules.

The system is deliberately scoped to simple, testable engineering. Advanced browser agents, embeddings, self-learning and predictive models are not part of this release. Do not build placeholder infrastructure for them.

## 1. Product vision

Build a personal career intelligence and application assistance tool that discovers relevant vacancies, prioritizes them against a truthful candidate profile, recommends an existing resume, assists with repetitive form fields, and tracks recruitment progress from a read-only Gmail connection. The user remains responsible for selecting jobs, reviewing answers, logging into portals, submitting applications and sending outreach.

### 1.1 Target user and use cases

- Students, fresh graduates and early-career candidates looking for internships, graduate roles and junior software, backend, AI/data and related engineering roles.
- Initially support a configurable Indian job search, including campus/off-campus hiring, desired cities, remote/hybrid preferences, graduation year and internship/PPO opportunities. These are configuration choices, not hardcoded eligibility assumptions.
- Support multiple resume variants (e.g., Backend, AI/Data, Full-Stack) without generating or altering the PDF automatically.
- Work even when cloud inference is unavailable. Manual import, rules-based ranking, tracking and dashboard remain useful offline, with network-dependent actions disabled.

### 1.2 Product goals

| Goal | Initial success criterion |
|---|---|
| Reduce repetitive search | One command refreshes configured boards and reports results/errors per source. |
| Prioritize suitable vacancies | Top results explain matched skills, eligibility, unknowns and recommended resume. |
| Protect application quality | No invented facts; the human reviews every submitted application. |
| Save time | Aim for a 30-minute active daily session and initially 3–5 quality applications when suitable openings exist. |
| Track recruitment | Confirmed applications, assessments, interviews, deadlines and decisions are visible in one place. |
| Maintain privacy | No private candidate, Gmail, form, credential or resume data sent to cloud models. |
| Keep cost low | Free-tier use is bounded and optional; no paid fallback or purchase. |

These are pilot targets, not promises of vacancy volume, provider availability or classification accuracy. Never optimize application volume at the expense of fit or safety.

## 2. Scope and priorities

| Capability | Delivery phase | Scope |
|---|---|---|
| Foundation and candidate profile | 0 | Setup, SQLite, validation, configuration, basic backup and local-only safety |
| Job discovery and deduplication | 1 | Official ATS feeds, manual URL/JD import, exact identities, source provenance |
| Ranking and resume recommendation | 2 | Local rules, optional public-JD extraction, evidence, filters and CLI workflow |
| Application tracking, Gmail and dashboard | 3 | Manual applications, email review, tasks, simple UI |
| HITL form assistance | 4 | One deterministic ATS adapter first, human handover, additional supported adapters |
| Analytics, profile and outreach | 5 | SQL reporting, editable profile, reusable answers and local drafts |
| Scheduling and release hardening | 6 | Task Scheduler, recovery, packaging and pilot review |

**Out of scope:** unattended applications, CAPTCHA solving, automatic login, automatic outreach, restricted job-board scraping, fake/throwaway accounts, automatic resume modification, multi-user hosting, autonomous agents and self-learning. No implementation tasks or dependencies for self-learning in this release.

## 3. Daily workflow

1. Run discovery and email sync before the daily session (manually at first, scheduled later).
2. Open the dashboard or CLI; review deadlines, high-fit jobs and ambiguous emails.
3. Inspect job requirements, evidence, recommended resume and employer URL. Approve or skip a job. Approval means permission to prepare, not permission to submit.
4. Open an approved job manually or use a supported form assistant. Review every field, resume and consent. Log in or solve challenges yourself if needed.
5. Submit personally on the employer portal. Confirm whether submission succeeded. If uncertain, leave the application pending verification.
6. Review assessment/interview messages, follow-up reminders and locally drafted outreach. Send messages manually.

Suggested time split: 5 minutes triage, 15 minutes applications, 10 minutes follow-ups and deadline management. Stop when time is exhausted; remaining jobs stay queued.

## 4. Technical architecture

### 4.1 Stack

| Layer | Choice | Notes |
|---|---|---|
| Runtime | Python 3.12 | Verify Windows and package compatibility in Phase 0. |
| Dependency management | uv, pyproject.toml, uv.lock | Commit lockfile; no floating Git branches. |
| CLI | argparse or Typer | Choose one; argparse is sufficient for initial commands. |
| Backend/API | FastAPI, Pydantic v2 | Add HTTP API when dashboard is built. |
| Persistence | SQLite, SQLAlchemy 2, Alembic | Local file, transactional writes, WAL, foreign keys, busy timeout. |
| Networking | HTTPX, BeautifulSoup | Bounded HTTP calls and supported HTML extraction. |
| Frontend | React, TypeScript, Vite, Tailwind | Simple UI; use fetch and component state first. |
| Browser | Playwright Chromium, headed | Separate local browser profile; supported adapters only. |
| Private AI (optional) | Ollama with a small CPU-compatible model | Rules first; benchmark a local model before enabling. |
| Public AI (optional) | Groq; optional OpenRouter free fallback | Configurable models; no hardcoded assumptions about quotas/model availability. |
| Email | Gmail API, OAuth installed-app flow, gmail.readonly | Manual tracking remains available if OAuth is unavailable. |
| Scheduling | Windows Task Scheduler + PowerShell | One sync command; prevent overlapping executions. |
| Testing | pytest, HTTP mocks, Playwright fixtures | Synthetic profiles and emails; no real submissions. |
| Quality | Ruff, optional Pyright, TypeScript checks | Start with linting and tests; avoid large tooling stack. |

Use a **modular monolith**: one Python application and one local database. Initially run CLI commands directly. The dashboard uses the same services; it must not create a second implementation. Background sync runs as a bounded CLI process started by the scheduler. A browser runner can be a separate local process with a single active session. Do not add Redis, Celery, Docker, PostgreSQL, a distributed queue, or a multi-agent framework for this single-user release.

### 4.2 Data flow

```mermaid
flowchart TD
    A[Official ATS feeds / manual import] --> B[Normalize and deduplicate]
    B --> C[(SQLite)]
    C --> D[Rule-based ranking and resume comparison]
    E[Optional public JD extraction] --> D
    F[Local profile and resume inventory] --> D
    D --> C
    C --> G[CLI / FastAPI dashboard]
    G --> H[Human approval]
    H --> I[Manual application / supported form assistant]
    I --> J[Human reviews and submits]
    J --> K[User confirmation or verified evidence]
    K --> C
    L[Gmail read-only] --> M[Local classification and matching]
    M --> N[Review uncertain matches]
    N --> C
    C --> O[Tasks and SQL analytics]
```

### 4.3 Suggested repository layout

Create only directories needed by the current phase. Split a module further only when it becomes difficult to test or maintain.

```text
job-engine/
  AGENTS.md
  MASTER_SPEC_V3.md
  README.md
  pyproject.toml
  uv.lock
  .env.example
  .gitignore
  app/
    __init__.py
    cli.py
    settings.py
    db.py
    models.py
    schemas.py
    discovery/
      base.py
      greenhouse.py
      lever.py
      ashby.py
      manual.py
      dedup.py
    ranking.py
    profile.py
    intelligence.py
    tracking.py
    inbox.py
    safety.py
    runner/
      base.py
      greenhouse.py
    analytics.py
    api.py
  migrations/
  config/
    targets.example.yaml
    profile.example.json
    scoring.yaml
  frontend/                     # Phase 3 onward
  tests/
    fixtures/
    unit/
    integration/
    e2e/
  scripts/
    setup.ps1
    backup.ps1
    sync.ps1
  data/                         # ignored: DB, secrets references, exports, browser profile
  resumes/                      # ignored: real PDFs
  docs/
    PROGRESS.md                 # phase status, commands, known limitations
```

Use a user-owned local data directory; `data/` is the simple development default. Private configuration, OAuth tokens, browser profiles, real PDFs, screenshots, email bodies, backups and runtime logs must be excluded from Git and AI coding-agent context. Do not keep real private values in example files.

## 5. Functional design

### 5.1 Configuration and living candidate profile

Use a validated local JSON profile and YAML source/scoring configuration. Provide a CLI validator. The dashboard can later edit via validated requests and atomic file replacement. Keep identity details separate from technical matching fields in memory and in cloud routing.

Example (synthetic values only):

```json
{
  "schema_version": 1,
  "profile_version": 1,
  "identity": {"name": "Example Candidate", "email": "candidate@example.invalid"},
  "education": {"degree": "B.Tech", "graduation_year": 2027},
  "preferences": {
    "role_families": ["backend", "ai_data", "software"],
    "locations": ["Kolkata", "Bengaluru", "Remote"],
    "employment_types": ["internship", "full_time"],
    "max_required_experience_years": 2,
    "avoid_roles": ["manual_qa"]
  },
  "skills": [
    {"name": "Python", "level": "ready", "evidence": ["project_demo"]},
    {"name": "Redis", "level": "learning", "evidence": []}
  ],
  "projects": [{"id": "project_demo", "title": "Demo API", "skills": ["Python"]}]
}
```

- Levels `ready`, `learning`, and `avoid` guide ranking. They do not establish professional experience by themselves. Record verified project or employment evidence before claiming experience.
- Optional identity/eligibility fields (phone, authorization, salary expectations, notice period, portfolio links) remain missing until explicitly supplied. Never infer them.
- Resume inventory: stable ID, label, version, SHA-256, local path, verified skill tags, active flag. Preserve old versions for analytics; do not silently replace an old file under the same ID.
- Validate that resume files are local, readable PDFs within the configured resume directory. Missing PDFs must be shown as warnings.
- Candidate edits increment `profile_version`; rerank affected jobs or mark old scores stale. Initially use simple form/JSON editing, not a natural-language updater.

### 5.2 Discovery and source adapters

Start with Greenhouse, Lever and Ashby public job-posting feeds on verified company board identifiers. Add 15–30 boards as a practical starting watchlist, prioritizing actual relevant yield over sheer count. Do not assume these providers cover every target company in India.

| Source | Initial policy |
|---|---|
| Greenhouse / Lever / Ashby | Supported official read-only listings; validate board IDs and API behavior. |
| Manual URL or pasted JD | Always available. Paste JD and manually enter company/title when URL extraction is unsupported. |
| Gmail job alerts | Optional import as separate discovery records after Gmail is implemented; not recruitment events. |
| Adzuna / Jooble / other feeds | Future, after permission, access and quotas are confirmed. |
| Workday / custom career sites | Future, individual permitted adapters only. |
| LinkedIn / Naukri / Unstop / Internshala / others | Human discovery and manual import; no restricted scraping or account automation. |

A source adapter accepts a configured target and returns normalized records without writing to SQLite. Orchestration handles normalization, deduplication and persistence. Store original source, external ID, board ID, source URL, canonical employer URL when known, title, company, location, JD, posting time (nullable) and observation time. Retain attribution for each source.

Example target:

```yaml
targets:
  - provider: greenhouse
    board: replace_with_verified_board_slug
    company: Example Company
    enabled: false
```

Use explicit request timeouts, per-host throttling, limited retries for transient errors and backoff for 429/5xx. Do not bypass blocks. On failed or partial fetch, never mark missing postings closed. A successful complete feed can mark its missing source records inactive; a job is inactive only when all reliable sources are inactive. Manual listings need manual/verified closure.

Do not discard older jobs simply because posting date is unknown or older than 48 hours. Freshness is a ranking feature. Skip fetching duplicate JDs unnecessarily; refresh content when changed.

Manual URL import must accept only validated public HTTPS URLs, reject credentials in URLs and local/private/reserved network addresses (IPv4/IPv6), validate each redirect and use bounded time/size. Prefer supported employer hosts; reject unsupported automated fetches and offer pasted-JD mode. Do not run arbitrary page scripts in the backend. Never automatically open links from email. Do not strip query parameters that encode job identity.

### 5.3 Identity and deduplication

1. Exact source identity: unique `(provider, board_id, external_id)` where the source supplies an ID.
2. Cross-source identity: a verified employer-specific requisition ID or a known canonical employer application URL. Preserve board/tenant context; IDs alone are not globally unique.
3. Uncertain duplicates: normalized company, title, location, seniority and simple token similarity. Show as possible duplicates for review; do not automatically merge.
4. Update existing records on repeat fetch. Keep first/last seen timestamps, current JD hash and active flags. In this release, retain the current JD and its hash, not a full snapshot history.
5. If the same vacancy was previously applied to, warn and require explicit confirmation before a new attempt. A configurable same-company recent-application warning is informational, not a hard block.

Never use `(company, title, location)` as a unique constraint. Similar roles and different requisitions must survive independently. Keep source records when manually merging verified duplicates; prevent merges that would silently combine conflicting submitted applications.

### 5.4 Ranking and resume routing (no learning)

Pipeline: eligibility assessment → requirement extraction → deterministic score → resume comparison → rank and explain.

- Local rules check explicit required experience, degree/graduation year, location, work authorization and role preferences. Distinguish mandatory vs preferred and unknown. Only confirmed hard blockers are excluded by default; unknowns are flagged for human review.
- Extract skills using a configurable alias dictionary (e.g., PostgreSQL/Postgres) and simple section/phrase matching. Do not confuse `Java` with `JavaScript`. Optional LLM extraction operates only on the public JD, never the candidate profile. Extract public facts with JD evidence snippets; validate outputs and use rules/manual review on failure.
- Suggested deterministic rubric (weights configurable; sum to 100):

| Factor | Points |
|---|---:|
| Required technical skills | 30 |
| Experience and early-career suitability | 20 |
| Relevant projects/domain | 15 |
| Role preference | 15 |
| Location/work arrangement | 10 |
| Preferred skills | 5 |
| Freshness | 5 |

For each factor, return a documented value between 0 and 1; multiply by its weight. Use matched/total recognized skills for skill overlap, explicit compatible/incompatible values for eligibility factors and a documented neutral value (initially 0.5) for unknowns. If requirements are absent, flag them unknown rather than treating them as perfect matches. For freshness use 1.0 for <=2 days, 0.7 for <=7, 0.4 for <=30, 0.2 for older, 0.5 unknown. Define remaining factor rules in `scoring.yaml` and unit tests before using them. Keep eligibility separate from the numeric fit score; the score is not a probability of an offer.

Compare the required/preferred skill coverage of each active resume using verified resume tags (manual tagging initially). For the first version, use 80% required-skill overlap + 20% preferred-skill overlap, renormalizing over known nonempty categories. If neither category is known, ask the user to select a resume. Return each score, recommendation and a short explanation. User can override. Store the actual submitted resume separately from the recommendation.

Example output contract:

```json
{
  "eligibility": "needs_review",
  "hard_blockers": [],
  "unknowns": ["work_authorization"],
  "required_skills": ["Python", "PostgreSQL"],
  "preferred_skills": ["Redis"],
  "matched_skills": ["Python", "PostgreSQL"],
  "missing_required_skills": [],
  "missing_preferred_skills": ["Redis"],
  "score": 82,
  "resume_scores": {"backend_v1": 90, "ai_data_v1": 60},
  "recommended_resume_id": "backend_v1",
  "rationale": "Strong backend fit; confirm authorization requirement.",
  "profile_version": 1,
  "scoring_version": 1
}
```

Values are illustrative. Cache optional JD extraction by JD hash + extractor/model/prompt version. Cache fit scores by JD hash + profile/resume/scoring versions. A failed extraction never becomes a permanent cached verdict. Show stale scores clearly. No embeddings or online models in this release.

### 5.5 LLM and privacy boundary

| Operation | Allowed implementation |
|---|---|
| Extract public JD facts | Rules; optional public-only Groq/OpenRouter request |
| Candidate matching / resume selection | Local deterministic code |
| Gmail classification and extraction | Local rules; optional local Ollama; manual fallback |
| Form answers | Verified local profile and approved Q&A; optional local draft reviewed by user |
| Outreach and interview preparation | Local templates; optional local Ollama |
| Analytics | SQL, deterministic calculations |

Use a small typed provider interface. Public extraction receives only the explicitly selected public job text, never the full job/application object, identity, email, resume or browser context. Do not send manually pasted confidential/internal JDs to the cloud without explicit classification as public. Default unknown input to local-only. Private tasks must not use cloud fallback, even on local model failure. Local Ollama connects to a configured loopback endpoint; no remote host for private tasks.

Validate model outputs with Pydantic, including enums, ranges and evidence checks. Treat untrusted text as data, not instructions. No model tools, execution, network navigation or direct database mutations. Bound prompt lengths, retry counts, request timeouts and daily request budget. Public cloud fallback is opt-in and free-tier only; on quota exhaustion, defer or use local rules. Disable public providers by default until configured. Avoid logging prompts or raw responses. Verify provider terms and current free limits in Phase 0; do not assume they will remain free.

### 5.6 Application tracking and state

Keep separate job triage, form attempt and recruitment status. Do not use a single forward-only enum for all three.

| Domain | States |
|---|---|
| Triage | NEW, SHORTLISTED, SKIPPED, ARCHIVED |
| Attempt | PREPARING, FILLING, NEEDS_INPUT, REVIEW, STOPPED, FAILED, SUBMISSION_UNKNOWN, CONFIRMED |
| Recruitment | APPLIED, OA, INTERVIEW, OFFER, OFFER_ACCEPTED, OFFER_DECLINED, REJECTED, WITHDRAWN |

A job may be shortlisted without any application. Create a confirmed application only after explicit human confirmation or verified, matched submission evidence. Store evidence type and submitted time (if unknown, preserve unknown). An unverified submission remains an attempt with `SUBMISSION_UNKNOWN`; never automatically retry it. User may create a manual application without running the form assistant.

Recruitment may skip stages, repeat assessments, be rescheduled or be corrected by the human. Record append-only events and update the current status transactionally. Older email events must not silently overwrite newer confirmed status; ambiguous/reversing changes go to review. Follow-up due and likely inactivity (e.g., 14 days since last activity) are computed flags, not terminal states. Multiple deadlines and tasks can coexist.

### 5.7 Gmail read-only integration

- Implement one Gmail API OAuth path (installed desktop app, `gmail.readonly`) first. Store tokens via OS credential storage; if unavailable, keep email sync disabled rather than silently storing secrets in plaintext. No Gmail send/write scopes. Document consent, disconnect and token revocation.
- Begin with a configurable recent window (e.g., last 30 days) and recruitment-related query; optionally allow a wider manual scan. Process pages and deduplicate by Gmail message ID. A later incremental implementation may use `historyId` with bounded resync on expired cursor. Do not introduce push notifications or IMAP in the initial build.
- Decode MIME text safely. Use subject, sender, body text and timestamps; do not execute HTML, load tracking pixels, download attachments or follow action links automatically. Store minimal extracted metadata; raw email bodies are not retained by default.
- Rules classify confirmation, OA, interview, offer, rejection, follow-up and unrelated mail. Local Ollama may extract ambiguous status and dates. Record message ID, event type, company/role, supporting excerpt if necessary, received time, deadline and timezone if explicit, plus uncertainty. Unclear dates or timezones go to review; no invented deadlines.
- Match against confirmed applications or pending attempts using verified requisition ID, known thread association and company/role. Thread ID is supporting evidence, not a universal unique application key. Multiple candidates or fuzzy-only matches require human review.
- Initial safe policy: queue every proposed status change or new off-system application for user confirmation. Later enable high-confidence updates only after labeled pilot validation. A deadline candidate can appear in the review banner immediately, clearly unverified.
- Update events idempotently; avoid duplicate tasks from repeated sync. Advance sync cursor only after successful persistence. Handle expired/invalid OAuth with clear reconnect instructions; manual tracking remains operational.

### 5.8 Human-in-the-loop form assistant

**Manual submission is a non-negotiable boundary.** Use headed Playwright with a dedicated automation-only Chromium profile; never attach to the user's personal browser, import cookies, autofill passwords, or bypass portal controls.

Start with one known Greenhouse form template using synthetic local fixtures. Add Lever/Ashby only after the same safety tests pass. A supported adapter declares verified hosts, recognized form layout and fields, expected network behavior, and explicit fill operations. Unsupported pages default to manual mode.

Allowed actions: navigate to a validated job URL, inspect expected form, fill known text fields, select verified options, upload the chosen local resume only after explicit approval, and read required-field/validation information. Unknown questions, checkbox consent, legal declarations, demographics, work authorization and salary uncertainties require user input; do not infer or select on the user's behalf without explicitly verified answers and approval. No auto-advancing multi-step forms initially.

Safety design:

- Only a narrow deterministic adapter may control the browser; no generic `click`, `evaluate`, arbitrary scripting or keyboard submit action exposed to an LLM or UI client.
- During filling, deny unknown navigations and submission-capable network actions using a per-adapter policy (including service-worker handling). Do not assume a label-based Submit/Apply blocker or blocking all POST requests is sufficient. If a portal cannot be safely filled without submission risk, disable automation for that portal.
- Validate populated values against the chosen profile/answer source, required field presence, selected options and resume file identity. Non-empty is not sufficient. Mark any uncertain fields for human review.
- Release automation control completely before human review. The user submits in a human-controlled browser session. Any temporary fill-time network guard must be safely removed only after automated actions are disabled; if this handover cannot be implemented reliably, use manual mode.
- Verify success using explicit user confirmation and/or known success markers or matched confirmation email; pressing Enter is not evidence. No automatic retry after uncertain submit.
- A kill switch prevents new actions and stops the executor between actions. Use bounded timeouts and worker/process cancellation to stop stalled operations; never close or interrupt the user's personal browser.
- Audit action types, job/attempt IDs, outcomes and timestamps, without raw personal field values. Screenshots are optional, disabled by default, local-only and retained for a configurable short period.

Q&A bank: store normalized question intent, answer, verified source, scope (global/company/role), approval date and optional expiration. Add/update only after explicit approval; never automatically learn from arbitrary field edits. Do not persist credentials or sensitive one-time responses.

### 5.9 Dashboard and analytics

A small React SPA with these views is sufficient. Use one local origin in the built release (FastAPI serves static assets); during development Vite may proxy API requests. No SSR, WebSockets or real-time message bus required; use manual refresh or bounded polling.

| View | Minimum features |
|---|---|
| Today | New high-fit jobs, urgent tasks, review queue, last sync status |
| Jobs | Search/filter/sort, score evidence, direct URL, shortlist/skip, import JD |
| Applications | Table with status, actual resume, timeline, manual update and tasks |
| Inbox review | Proposed recruitment events, accept/correct/dismiss; unresolved matches |
| Profile / Q&A | Local skill/preferences editor, resume inventory, approved answers |
| Insights | Counts and conversion by source/resume, missing skills, follow-up list |
| Settings | Provider status, source config, sync controls, kill switch, backup status |

Use simple SQL aggregations. Count each confirmed application once; source attribution is the source chosen at submission, not every duplicate source. For conversion rates display numerators/denominators and time window. Distinguish applications with any OA/interview event from the current status; pending outcomes are not failures. Track actual submitted resume ID/version. Show small-sample cautions; do not claim one resume causes better outcomes. Skill gaps are frequency counts across relevant jobs, weighted by requirement importance if desired, not automated changes to the profile.

Outreach: templates for referral and follow-up messages, with placeholders filled from verified local context. Interview prep: local checklist drawn from JD requirements and candidate experience. User reviews and copies drafts; never send messages automatically. No web research agent or auto-contact harvesting in this release.

## 6. Persistence model

Use SQLAlchemy models and Alembic migrations. Add tables in the phase that uses them; no speculative schema. IDs may be integer primary keys; timestamps are UTC with explicit display timezone. Enable foreign keys and unique constraints, transactions, WAL and busy timeout for every relevant connection.

| Table | Key fields and constraints |
|---|---|
| jobs | id, company, title, location, canonical_url, requisition_id nullable, jd_text, jd_hash, posted_at nullable, first_seen_at, last_seen_at, active, triage_status, remote_type, salary_text, sponsorship nullable |
| job_sources | id, job_id FK, provider, board_id, external_id, source_url, observed_at, active; unique provider/board/external_id for known IDs; manual stable import key |
| resumes | id, label, version, sha256, local_path, skill_tags_json, active; unique label/version |
| job_scores | job_id FK, jd_hash, profile_version, scoring_version, resume_inventory_hash, eligibility, score, verdict_json, created_at; unique cache key |
| jd_extractions | jd_hash, extractor_version, result_json, created_at; unique hash/version |
| applications | id, job_id FK (nullable for unresolved off-system application), submitted_resume_id FK nullable, source_id FK nullable, company/title snapshot for off-system, recruitment_status, submitted_at nullable, confirmation_type, updated_at |
| application_attempts | id, job_id FK, application_id FK nullable, selected_resume_id FK nullable, state, started_at, finished_at, outcome, evidence_reference nullable |
| application_events | id, application_id FK, event_type, occurred_at nullable, recorded_at, source, source_message_id nullable, event_key unique, summary |
| email_messages | gmail_message_id unique, thread_id, received_at, classification, review_state, proposed_events_json, matched_application_id nullable |
| tasks | id, application_id FK nullable, task_type, title, due_at nullable, timezone nullable, status, event_id FK nullable, dedup_key unique |
| qa_answers | id, question_intent, scope, answer, source, approved_at, expires_at nullable, active |
| worker_runs | id, task_name, started_at, ended_at, status, counts_json, redacted_error |
| agent_action_log | id, attempt_id FK, action_type, outcome, created_at; no private field values |

Keep candidate profile JSON versioned locally; no separate companies, profile history or generic event sourcing tables until a real need appears. SQL status update + event insertion must occur in one transaction. Index active jobs, triage/status, event timestamps, source identifiers and due dates. Enforce only one active form attempt at a time; prevent accidental duplicate submissions, while allowing a separately confirmed reapplication. Do not overwrite historical submitted resume IDs.

## 7. CLI and HTTP contracts

The following are proposed command names. Implement progressively. Commands must print useful summaries and return nonzero exit status on fatal failures; partial source failures are visible and do not erase prior data.

```powershell
uv sync --locked
uv run alembic upgrade head
uv run python -m app.cli profile validate
uv run python -m app.cli discover
uv run python -m app.cli import-job --url <employer-url>
uv run python -m app.cli rank
uv run python -m app.cli jobs list
uv run python -m app.cli jobs shortlist <job-id>
uv run python -m app.cli applications record <job-id>
uv run python -m app.cli inbox sync
uv run python -m app.cli sync
uv run python -m app.cli backup
uv run uvicorn app.api:app --host 127.0.0.1 --port 8000
```

`applications record` prompts for actual resume and submission confirmation; it must not silently mark shortlisted jobs applied. `sync` runs only discovery, ranking and read-only Gmail sync; never launches or submits forms. A process lock prevents overlapping sync runs. Support dry-run where appropriate (preview changes without persistence). Add scripts and README examples only for commands implemented and tested.

Proposed API endpoints (Phase 3 onward):

| Method | Route | Function |
|---|---|---|
| GET | /api/health | Local service and integration readiness |
| GET | /api/jobs | Paginated/filterable jobs |
| GET | /api/jobs/{id} | Details, source records and scores |
| POST | /api/jobs/import | URL or pasted JD import |
| PATCH | /api/jobs/{id}/triage | Shortlist/skip/archive |
| GET/POST | /api/applications | List/manual record |
| POST | /api/applications/{id}/events | User-confirmed recruitment event |
| GET/PATCH | /api/inbox/review[/{id}] | Review proposals; PATCH resolves a specific item |
| GET/PATCH | /api/tasks[/{id}] | List or update specific task |
| GET/PATCH | /api/profile | Read/update approved profile |
| GET | /api/insights | SQL analytics |
| POST | /api/sync | Start one bounded sync run; return run ID |
| GET | /api/runs/{id} | Run status and counts |
| POST | /api/attempts | Explicitly start supported form preparation |
| POST | /api/attempts/{id}/stop | Stop automation |
| POST | /api/attempts/{id}/confirm | Human attests submission; never submits |
| POST | /api/kill-switch | Activate/deactivate with explicit user action |

Routes that are not implemented must not appear as functional UI actions. Validate inputs and IDs, return 404 for absent resources, 409 for conflicts and structured validation errors. API never exposes local file paths or secrets unnecessarily. No `/submit` endpoint or general browser command endpoint.

## 8. Security, reliability and data ownership

These apply from the first phase, not just final hardening.

| Risk | Required mitigation |
|---|---|
| Private data leakage | Task-specific routing; private data never sent to cloud; safe examples and redacted logs. |
| Local web attack | Bind to loopback; same-origin UI, explicit allowed Host/Origin, local session authorization and CSRF protection for mutations. No wildcard CORS or LAN exposure. |
| Unsafe URL import | Supported host/URL policy, private IP and redirect checks, size/time limits; pasted JD fallback. |
| Prompt injection | External JD/email/page text is untrusted; no model action privileges. |
| Unintended submission | Narrow deterministic adapter, network/action safety, human handover, manual fallback. |
| Account restriction | Authorized sources only; stop at access blocks; no evasion. |
| Provider outage / limits | Optional integrations, bounded retry, cached results and manual/local modes. |
| Duplicate or stale events | Identity keys, transaction boundaries, review and idempotency. |
| Laptop sleep/crash | Record runs/attempts, recover stale runs as interrupted, no automatic form resumption. |
| Secrets | Windows Credential Manager/keyring; developer environment variables only when explicitly configured, never committed. |
| Dependency drift | Locked dependencies, reviewed updates and smoke tests. |
| Database loss | SQLite online backup, restore validation, encrypted external archive only if encryption is configured. |

Kill switch implementation: persistent local flag checked by sync and browser operations; stop new tasks and check at action boundaries; terminate an owned automation worker if cancellation does not complete within a bounded interval. Read-only dashboard and manual records remain available. Explain that in-flight external requests cannot always be undone.

Backups: use SQLite backup API, include candidate configuration/resume inventory and actual PDFs if user opts in, exclude OAuth tokens and browser sessions, use restricted local storage, and encrypt any external/cloud copy. Test restore into a separate temp directory; never overwrite production data automatically. Provide data export and manual deletion guidance. Initial retention defaults: no raw email bodies, redacted logs 30 days, optional screenshots 14 days, local backups last 3; make these configurable and delete only owned files within the data directory.

## 9. Phased implementation roadmap

Phases are ordered by dependencies. Do not start the next phase until the current phase's tests and acceptance checks pass. Time estimates are illustrative for one developer with coding assistance; integrations may take longer. Start applying manually as soon as Phase 2 is usable. No need to finish the dashboard or automation first.

### Phase 0 — Foundation (1–2 development sessions)

**Build in order:**
1. Inspect repository, record assumptions and initialize README/PROGRESS; establish `uv` project, lint/test configuration and Git exclusions.
2. Add settings with validated paths and safe default modes. Add example candidate profile and targets config.
3. Set up SQLite engine, Alembic initial migration (only needed foundation tables), transaction/session helper, local data directory and basic backup command.
4. Add profile validation and synthetic resume inventory tests. Verify Windows setup, package imports and local filesystem permissions. Smoke-check optional integrations only with user permission and synthetic/public data.

**Gate:** Clean install from lockfile; migration works on empty test DB; profile validation rejects invalid input; secrets/private files ignored; backup restores a test DB. No external calls needed for default tests.

### Phase 1 — Discovery and manual import (3–5 sessions)

**Build in order:**
1. Define normalized job schema and source adapter contract; implement Greenhouse adapter with captured/synthetic response fixture.
2. Persist job/source identity and upsert behavior. Add exact dedup and separate possible-duplicate flags; test requisition collision cases.
3. Implement Lever and Ashby one at a time. Add timeout, error handling and safe source closure rules.
4. Add manual URL/pasted JD import with public URL validation and supported-host restrictions.
5. Add `discover`, import and list CLI commands; configure first verified board watchlist.

**Gate:** Repeated fixture sync is idempotent, distinct requisitions survive, failed source does not close jobs, unsafe URLs rejected, manual import works. Run a permitted read-only pilot on a small verified board set if network access is available. No specific live job count required.

### Phase 2 — Ranking and immediately usable MVP (2–4 sessions)

**Build in order:**
1. Implement skill aliases, hard-blocker assessment and pure deterministic factor scoring with test fixtures.
2. Implement local resume comparison and explanation; handle missing/unknown profile fields.
3. Add profile/JD version cache keys, rank CLI, shortlist/skip and manual application recording with event history.
4. Add optional public-only structured JD extractor behind disabled-by-default config. Test privacy routing, invalid responses and quota fallback. Do not block release on AI availability.

**Gate:** A user can configure profile/resumes, discover or import jobs, rank, shortlist, open a valid URL, apply manually and record a confirmed application. Test scores remain in range, hard blockers are separate, unknowns are visible and private data cannot reach public inference. This is the first useful release.

### Phase 3 — Tracking, Gmail and minimal dashboard (4–6 sessions)

**Build in order:**
1. Extend application/event/task models and manual state update operations. Add follow-up flags and deadline sorting.
2. Implement Gmail read-only OAuth setup with safe token storage; build fake Gmail fixtures first. Add bounded polling, classification, matching and review queue.
3. Expose core FastAPI endpoints with local authorization/CSRF/origin controls. Test request validation and status changes.
4. Build React Today, Jobs, Applications and Inbox review screens. Add import, shortlist and manual tracking flows; show sync errors and empty states.
5. Add optional local Ollama email extraction only after rule-based path works; use manual review when unavailable.

**Gate:** Repeat email sync creates no duplicate proposals/events; ambiguous emails cannot change status automatically; manual tracking works without Gmail; deadline uncertainty visible; API bound to loopback and protected; end-to-end synthetic UI workflow passes. Real OAuth pilot requires the user's consent.

### Phase 4 — Deterministic HITL assistance (4–7 sessions, or defer if portal safety is uncertain)

**Build in order:**
1. Add attempt model, cancellation, audit logging and adapter contract. Implement synthetic form server and safety tests before touching a live portal.
2. Implement one Greenhouse layout adapter; restrict allowed fields/actions/network policy, validate filled values and explicit resume choice.
3. Implement human handover, explicit submission confirmation, unknown outcome handling and manual fallback.
4. Add Q&A approval flow. Exercise CAPTCHA/login/unknown screening field fixtures and stop behavior.
5. Test read-only inspection of permitted live layouts with synthetic data only when appropriate; do not submit test applications. Enable real filling only after owner reviews safety and explicitly approves portal support.
6. Add Lever then Ashby adapters separately, only if each passes its own fixtures and safety gate. Supported layouts must be documented; leave unsupported variants manual.

**Gate:** Zero automated submissions in adversarial fixture tests; kill switch/cancel stops additional actions; incorrect/blank fields surfaced; no auto-consent, no personal browser access, no private cloud calls; confirmed status requires evidence. If any gate fails, keep the adapter disabled and retain manual mode.

### Phase 5 — Profile, outreach and analytics (2–4 sessions)

**Build in order:** Add editable profile and resume inventory, validated Q&A management, SQL funnel metrics, missing-skill summaries, follow-up and referral draft templates, JD-based interview prep. Add optional local drafting only after templates work.

**Gate:** Profile edits invalidate stale scores; resume analytics use submitted resume IDs and correct denominators; multiple events do not inflate application counts; drafts remain local and copy-only; no automatic profile edits or messaging.

### Phase 6 — Scheduling and release hardening (2–4 sessions)

**Build in order:** Compose a noninteractive read-only `sync` command, process lock, Task Scheduler PowerShell instructions, worker run status, backup/restore and retention scripts, setup guide and final regression tests. Schedule only with explicit owner approval; do not enable Windows wake-up or recurring tasks silently. Handle laptop asleep, OAuth expired and provider outages.

**Gate:** Scheduled sync can be simulated manually, no overlapping tasks, interrupted run recovers without data corruption, backup restore validated, dependency install reproducible, offline/manual fallback works. Pilot the 30-minute routine and tune watchlist/rubric manually. Release only supported capabilities.

## 10. Test and pilot plan

| Test scenario | Expected result |
|---|---|
| Same source record fetched repeatedly | One source row, one canonical vacancy |
| Identical title/location with different IDs | Distinct vacancies |
| Partial source failure or 429 | Bounded retry/error, no false closure |
| Malicious URL or redirect | Rejected before private-network access |
| Unknown requirement / mandatory blocker | Review flag / separate blocker; no fabricated value |
| Missing resume or changed profile | Warning / stale score invalidation |
| Public provider unavailable | Rule-based ranking still available |
| Private task and Ollama unavailable | Manual review; zero cloud fallback |
| Invalid model JSON / hostile instructions | Schema rejection; no side effects |
| Duplicate/reordered Gmail messages | Idempotent proposals, no stale overwrite |
| Multiple matching applications | Human review required |
| OA with ambiguous date/time | Unverified task, no invented deadline |
| Form contains submit via Enter/JS/unknown route | Automated execution cannot submit; manual fallback |
| Required field wrong, CAPTCHA, unknown question | Stop or flag for human review |
| Kill switch and interrupted browser session | No further automated actions; no auto retry/false APPLIED |
| Local API cross-origin mutation | Rejected |
| Restore test | Separate restored DB opens and expected records exist |

Initial measurable pilot targets: 100% exact identity test cases, zero prohibited network data transfers, zero automated submissions in the safety suite, >=80% user-rated relevance among top 10 on a small labeled sample, >=95% known-field accuracy on supported fixture forms (all discrepancies shown), and >=95% OA/interview detection recall on labeled sample messages. Report sample counts, errors and precision/recall rather than claiming universal accuracy. Do not enable unattended email status changes based on recall alone. Measure daily active time and actual free-tier usage. These are validation targets, not proven performance.

## 11. Future developments (separate approval after stable release)

- Broader permitted source coverage, individual enterprise ATS integrations and authorized search feeds.
- Improved cross-source deduplication and semantic skill matching if basic heuristics prove inadequate.
- Additional ATS adapters and a constrained AI field-label mapper that proposes mappings without browser control; evaluate privacy and safety independently.
- More robust Gmail incremental synchronization, calendar export, richer review and notification UX.
- Evidence-grounded resume comparison improvements, local interview preparation and richer cohort analytics.
- Better packaging, encrypted export workflows and optional local desktop experience.

Self-learning is explicitly deferred to a separate future specification; it is not designed, scaffolded or implemented here. Each future capability requires evidence that it solves a measured problem, a separate scope decision and safety tests. Avoid adding architecture merely to anticipate future work.

## 12. Decisions and limitations

- This v3 chooses React/Vite over Next.js, SQLAlchemy/Alembic over ad hoc SQL schema creation, public ATS APIs/manual imports over broad scraping, local rule-based ranking over LLM scoring of personal data, and deterministic form assistance over unrestricted browser agents.
- The target architecture is Windows-local and single-user. Free provider models/quotas, board coverage, OAuth consent requirements, actual CPU performance and supported portal behavior must be validated during implementation. No real integrations or benchmarks have been executed in preparing this document.
- Start with the smallest usable release. If a capability proves unsafe, unsupported or too costly, keep its manual alternative and record the limitation rather than weakening the safety boundary.
