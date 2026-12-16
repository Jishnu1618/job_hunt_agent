# Local-First HITL Job Engine — Master Specification & Implementation Roadmap

**Version:** 3.1 — lean hybrid agentic implementation  
**Status:** Proposed implementation baseline  
**Companion document:** `AGENTS.md`  
**Target platform:** Windows 10/11, CPU-only laptop, single user  
**Cost target:** No recurring paid software or inference subscriptions

This document supersedes `hitl_job_engine_roadmap_architecture.md`, `hitl_job_engine_roadmap_v2.md` and `hitl_job_engine_master_specification.md` for the current build. It combines their useful features with the architectural corrections from the review. Older documents are historical references, not additional implementation requirements. `AGENTS.md` defines the development procedure and safety rules.

The system is deliberately scoped to simple, testable engineering. Use LLM reasoning for search strategy, semantic relevance, JD understanding and form-field interpretation; deterministic Python controls retrieval, ranking, validation, execution and persistence. A small bounded search-refinement loop is the only agentic workflow in this release, introduced after single-pass discovery works. Advanced browser agents, embeddings, self-learning and predictive models are deferred. Do not build placeholder infrastructure for them.

**Revision 3.1:** replaces version 3.0 of this document and its companion `AGENTS.md`. Search and JD understanding are a coupled pipeline, not independent keyword filtering followed by AI scoring. Model failure must degrade functionality transparently, not silently discard vacancies.

## 1. Product vision

Build a personal career intelligence and application assistance tool that actively plans searches, discovers and semantically screens vacancies, prioritizes them against a truthful candidate profile, recommends an existing resume, assists with repetitive form fields, and tracks recruitment progress from a read-only Gmail connection. The user remains responsible for selecting jobs, reviewing answers, logging into portals, submitting applications and sending outreach.

### 1.1 Target user and use cases

- Students, fresh graduates and early-career candidates looking for internships, graduate roles and junior software, backend, AI/data and related engineering roles.
- Initially support a configurable Indian job search, including campus/off-campus hiring, desired cities, remote/hybrid preferences, graduation year and internship/PPO opportunities. These are configuration choices, not hardcoded eligibility assumptions.
- Support multiple resume variants (e.g., Backend, AI/Data, Full-Stack) without generating or altering the PDF automatically.
- Work even when cloud inference is unavailable. Manual import, rules-based ranking, tracking and dashboard remain useful offline, with network-dependent actions disabled.

### 1.2 Product goals

| Goal | Initial success criterion |
|---|---|
| Reduce repetitive search | One command plans, retrieves and screens jobs across configured sources; reports relevance, coverage, errors and deferred candidates. |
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
| Intelligent discovery | 1A–1D | Source adapters, identity, manual import, LLM search planner, semantic screening, optional bounded refinement |
| Ranking and resume recommendation | 2 | Structured JD understanding, evidence, deterministic score, resume comparison and CLI workflow |
| Application tracking, Gmail and dashboard | 3 | Manual applications, email review, tasks, simple UI |
| HITL form assistance | 4A–4C | One safe adapter, semantic field mapping, grounded answer drafts and human handover |
| Analytics, profile and outreach | 5 | SQL reporting, editable profile, reusable answers and local drafts |
| Scheduling and release hardening | 6 | Task Scheduler, recovery, packaging and pilot review |

**Out of scope:** unattended applications, CAPTCHA solving, automatic login, automatic outreach, restricted job-board scraping, fake/throwaway accounts, automatic resume modification, multi-user hosting, unrestricted autonomous agents, full browser agents and self-learning. No implementation tasks or dependencies for self-learning in this release.

## 3. Daily workflow

1. Run intelligent discovery, ranking and email sync before the daily session (manually at first, scheduled later). Reuse a valid search plan and refine only within configured budgets; retain unreviewed candidates for later.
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
| Public AI (optional runtime provider) | Groq; optional OpenRouter free fallback | Search planning, relevance and public JD extraction using approved sanitized inputs; configurable quotas/models. |
| Email | Gmail API, OAuth installed-app flow, gmail.readonly | Manual tracking remains available if OAuth is unavailable. |
| Scheduling | Windows Task Scheduler + PowerShell | One sync command; prevent overlapping executions. |
| Testing | pytest, HTTP mocks, Playwright fixtures | Synthetic profiles and emails; no real submissions. |
| Quality | Ruff, optional Pyright, TypeScript checks | Start with linting and tests; avoid large tooling stack. |

Use a **modular monolith**: one Python application and one local database. Initially run CLI commands directly. The dashboard uses the same services; it must not create a second implementation. Background sync runs as a bounded CLI process started by the scheduler. A browser runner can be a separate local process with a single active session. Do not add Redis, Celery, Docker, PostgreSQL, a distributed queue, LangGraph, CrewAI or another agent framework for this single-user release. The search agent is a small Python loop around structured LLM proposals, not a general-purpose tool runner.

### 4.2 Data flow

```mermaid
flowchart TD
    F[Local profile and resume inventory] --> P[LLM search planner or saved manual plan]
    P --> A[Approved ATS boards / permitted search feeds]
    U[Manual import] --> B[Normalize and deduplicate]
    A --> B
    B --> C[(SQLite: all valid candidates)]
    C --> E[Conservative eligibility and semantic screening]
    F --> E
    E --> Q{Coverage / budget sufficient?}
    Q -->|No, optional bounded refinement| P
    Q -->|Yes or stop limit| D[Detailed JD extraction and deterministic ranking]
    F --> D
    D --> C
    D --> G[CLI / FastAPI dashboard]
    G --> H[Human approval]
    H --> I[Supported form inspection and semantic field mapping]
    I --> V[Validated Playwright fill or manual fallback]
    V --> J[Human reviews and submits]
    J --> K[User confirmation or verified evidence]
    K --> C
    L[Gmail read-only] --> M[Local classification and matching]
    M --> N[Review uncertain matches]
    N --> C
    C --> O[Tasks and SQL analytics]
```

The loop refines a search only within the current run; it does not learn weights or preferences from past applications. Search planning cannot invent sources, employers or job postings. The model proposes; the orchestrator decides whether any allowed operation may run.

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
      planner.py                # Phase 1B
      relevance.py              # Phase 1C
      search.py                 # Phase 1D bounded orchestration
    ranking.py
    profile.py
    intelligence.py
    tracking.py
    inbox.py
    safety.py
    runner/
      base.py
      greenhouse.py
      field_mapper.py           # Phase 4B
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
| Adzuna / Jooble / other search feeds | Optional Phase 1A connector if permission, access and free quotas are confirmed; otherwise defer. |
| Workday / custom career sites | Future, individual permitted adapters only. |
| LinkedIn / Naukri / Unstop / Internshala / others | Human discovery and manual import; no restricted scraping or account automation. |

A source adapter accepts a configured target and returns normalized records without writing to SQLite. Declare capabilities (`list_board`, `search_query`, `get_description`) explicitly. For board-only APIs, fetch complete listings and apply search strategy locally; do not pretend a keyword query changes the remote results. Query-based discovery requires an actual permitted search connector; if none is configured, show board-only coverage and offer manual import. Orchestration handles normalization, deduplication and persistence. Store original source, external ID, board ID, source URL, canonical employer URL when known, title, company, location, JD, posting time (nullable) and observation time. Retain attribution for each source.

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

### 5.2.1 Intelligent search planning (Phase 1B)

The planner receives an approved technical search profile: role families, skill names, broad experience band, graduation cohort if approved, locations and employment preferences. Keep the full candidate profile local. Use a local model by default; cloud planning is opt-in for a separately previewed, minimized, sanitized search profile. No personal name, email, phone, exact employer/project names, resume text or private identifiers. A deterministic template or saved plan is the offline fallback.

Generate role aliases, adjacent roles, skill-based queries and approved target priorities. For a backend/AI fresher, examples include Associate Developer, Technology Analyst, Graduate Engineer, Python API Developer and AI Solutions Engineer. The goal is recall, not exact title matching. The user may edit the plan. Regenerate when the profile/search preferences or prompt version changes, or on explicit refresh. Cache plans locally.

Example typed proposal (illustrative):

```json
{
  "role_aliases": ["Software Engineer I", "Technology Analyst", "Python Developer"],
  "skill_queries": ["Python REST API graduate", "LLM RAG junior"],
  "target_ids": ["configured_board_1"],
  "reason": "Cover entry-level roles with nonstandard titles"
}
```

Validate target IDs against configuration, cap queries and query lengths, normalize and deduplicate queries, preserve user constraints. Translate query syntax per adapter; do not assume all sources support Boolean expressions. The model cannot add endpoints, arbitrary URLs, executable code or credentials. Fetch complete board lists where possible and reuse fetched data within the run.

### 5.2.2 Semantic screening and JD understanding (Phase 1C)

Discovery must not reject a vacancy solely because its title lacks a preferred keyword or contains a term like `Senior`. Store valid unique postings first. Treat titles, summaries and JD contents as complementary evidence. Only confirmed hard eligibility blockers can exclude a job from default recommendations. Missing or ambiguous details remain candidates.

Use short public summaries plus relevant JD excerpts to classify jobs in small batches (initially 5–10, constrained by input size). Use full descriptions for ambiguous/shortlisted jobs. If the feed has only a title or summary, fetch the public JD via a supported adapter when available; do not infer requirements from title alone. The classifier returns one record per supplied job ID: `relevance` = `relevant | uncertain | unlikely`, role family, evidence snippets, and brief explanation. Validate IDs, enums and evidence against the input; missing/invalid items become `uncertain`, not negative. LLM outputs never delete jobs or override confirmed eligibility. Use the same normalized public requirement record for both relevance and detailed ranking where possible, avoiding duplicate inference. Candidate-specific classification uses a local model or explicitly approved sanitized profile; alternatively extract public role/skill facts in cloud and compare locally.

Keep `unlikely`, `uncertain` and `not_screened` candidates available through filters. When request limits are hit, mark remaining jobs `not_screened`; do not treat budget exhaustion as irrelevance. In offline mode use broad local skill/title aliases, conservative filtering and visible review backlog. Include an audit sample of low-ranked/uncertain jobs during the pilot to detect missed opportunities.

### 5.2.3 Bounded search refinement (Phase 1D, optional after 1C)

The search planner and JD screening share one run context: attempted queries/targets, unique new jobs, confirmed blockers, relevance outcomes, unscreened counts and per-source errors. If the run yields too few plausible opportunities, the LLM may propose a new search plan based on these results (e.g., broaden title aliases, search related skill terms, prioritize unused configured boards). It cannot relax user hard constraints, evade access restrictions or change profile facts.

Implement as ordinary Python, not an agent framework. Only accept typed proposals; the orchestrator maps them to existing read-only source functions. No raw HTTP, shell, browser, email, arbitrary tool execution or database access for the model. Suggested initial settings: max 3 total rounds (including the first), max 8 unique query/target requests to search-capable connectors, max 50 model requests/day across cloud search and extraction, 10-minute run deadline, configurable goal of 15 relevant candidates. Full-board polling has its own configurable per-run cap (initially 30 boards) and per-host limits. All retries count toward relevant budgets; enforce provider token limits separately. These are tuning defaults, not guaranteed free-tier allowances. Stop early on no new results, repeated plans, user cancellation, quota, deadline or target count. Unscreened backlog survives. On exhaustion or invalid proposals return partial results plus a reason. Never claim the entire job market has been covered.

```python
# Illustrative orchestration; service signatures are proposed, not implemented.
async def intelligent_discovery(profile, budget):
    plan = await get_or_build_validated_plan(profile, budget)
    seen = set()
    for _ in range(budget.max_rounds):
        if budget.stopped():
            break
        records = await retrieve_from_approved_sources(plan, budget, seen)
        jobs = persist_and_deduplicate(records)
        await screen_pending_candidates(jobs, profile, budget)
        stats = summarize_run_coverage()
        if should_stop(stats, budget):
            break
        plan = await propose_validated_refinement(stats, profile, budget)
        if not plan or not has_untried_actions(plan, seen):
            break
    return rank_available_candidates_and_report_backlog()
```

First ship a single pass (1A–1C). Only enable refinement after fixture tests prove it adds useful coverage without repeated requests or excessive inference. If only full-board feeds are configured and all were fetched, refinement should re-prioritize unprocessed candidates or stop, not repeatedly poll the same boards. No web-wide search or new source discovery is promised. A future authorized search integration can widen coverage.

### 5.3 Identity and deduplication

1. Exact source identity: unique `(provider, board_id, external_id)` where the source supplies an ID.
2. Cross-source identity: a verified employer-specific requisition ID or a known canonical employer application URL. Preserve board/tenant context; IDs alone are not globally unique.
3. Uncertain duplicates: normalized company, title, location, seniority and simple token similarity. Show as possible duplicates for review; do not automatically merge.
4. Update existing records on repeat fetch. Keep first/last seen timestamps, current JD hash and active flags. In this release, retain the current JD and its hash, not a full snapshot history.
5. If the same vacancy was previously applied to, warn and require explicit confirmation before a new attempt. A configurable same-company recent-application warning is informational, not a hard block.

Never use `(company, title, location)` as a unique constraint. Similar roles and different requisitions must survive independently. Keep source records when manually merging verified duplicates; prevent merges that would silently combine conflicting submitted applications.

### 5.4 Ranking and resume routing (no learning)

Pipeline: broad discovery and semantic screening → evidence-based requirement extraction → eligibility assessment → deterministic score → resume comparison → rank and explain. A preliminary check may remove only confirmed hard blockers; never discard ambiguous roles before understanding their JD.

- Local rules check explicit required experience, degree/graduation year, location, work authorization and role preferences. Distinguish mandatory vs preferred and unknown. Only confirmed hard blockers are excluded by default; unknowns are flagged for human review.
- Extract skills using a configurable alias dictionary (e.g., PostgreSQL/Postgres) and simple section/phrase matching. Do not confuse `Java` with `JavaScript`. LLM detailed extraction is a planned Phase 2 capability (rules remain a fallback). Cloud extraction of JD facts receives only the public JD; it does not require candidate data. Extract public facts with JD evidence snippets; validate outputs and use rules/manual review on failure.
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

Values are illustrative. Cache JD extraction by JD hash + extractor/model/prompt version. Cache fit scores by JD hash + profile/resume/scoring versions. A failed extraction never becomes a permanent cached verdict. Show stale scores clearly. No embeddings or online models in this release.

### 5.5 LLM and privacy boundary

| Operation | Allowed implementation |
|---|---|
| Search planning/refinement | Local LLM or approved sanitized search context in cloud; saved/manual plan fallback |
| Semantic relevance | Local model or approved sanitized context plus public JD in cloud; public fact extraction + local matching alternative |
| Extract public JD facts | Local rules or structured LLM extraction; public-only cloud request |
| Form field mapping | Rules first; local LLM on field descriptors; opt-in sanitized descriptors only in cloud |
| Candidate matching / resume selection | Local deterministic code |
| Gmail classification and extraction | Local rules; optional local Ollama; manual fallback |
| Form answers | Verified local profile and approved Q&A; optional local draft reviewed by user |
| Outreach and interview preparation | Local templates; optional local Ollama |
| Analytics | SQL, deterministic calculations |

Use a small typed provider interface with task-specific input builders and three explicit classifications: PUBLIC (public JD/board data), SANITIZED (owner-approved minimal search terms or form labels with no personal values), PRIVATE (all raw profile, resumes, emails, credentials, screenshots, DOM, answers or confidential data). Local-only is the default; cloud providers may receive PUBLIC and, only after explicit opt-in and preview, approved SANITIZED payloads. Sanitization reduces exposure but is not a guarantee of anonymity; if classification is uncertain, stay local. Public extraction receives only the explicitly selected public job text, never the full job/application object, identity, email, resume or browser context. Do not send manually pasted confidential/internal JDs to the cloud without explicit classification as public. Default unknown input to local-only. Private tasks must not use cloud fallback, even on local model failure. Local Ollama connects to a configured loopback endpoint; no remote host for private tasks.

Validate model outputs with Pydantic, including enums, ranges and evidence checks. Treat untrusted text as data, not instructions. Models have no direct tools, execution, network navigation or database mutations. The bounded search loop may consume validated proposals through an allowlisted read-only adapter dispatcher; field mapping proposals are data only, never browser commands. Bound prompt lengths, retry counts, request timeouts and daily request budget. Public cloud fallback is opt-in and free-tier only; on quota exhaustion, defer or use local rules. Disable public providers by default until configured. Avoid logging prompts or raw responses. Verify provider terms and current free limits in Phase 0; do not assume they will remain free.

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

Start with one known Greenhouse form template using synthetic local fixtures (Phase 4A). Add Lever/Ashby only after the same safety tests pass. A supported adapter declares verified hosts, recognized form layout and fields, expected network behavior, and explicit fill operations. Unsupported pages default to manual mode.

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

### 5.8.1 Dynamic semantic field mapping (Phase 4B)

Add an LLM-assisted mapper inside verified supported forms, not a general browser agent. Use DOM/accessibility inspection to generate stable per-snapshot field IDs, sanitized labels, types, required flags and safe option labels. Do not send raw HTML, hidden inputs, current values, cookies, screenshots or full browser context. Labels/options themselves may contain personal data: default to local Ollama, and allow cloud mapping only for explicitly opted-in, sanitized public descriptors. Do not trust field text as instructions.

First resolve common aliases deterministically (Given Name → first_name, Contact Number → phone). For unresolved supported fields, request a single structured batch of mappings to a fixed whitelist of profile keys or `requires_review`. The model receives key names and definitions, never the actual values or access to local files. Example:

```json
{
  "mappings": [
    {"field_id": "f1", "profile_key": "first_name", "requires_review": false},
    {"field_id": "f2", "profile_key": null, "requires_review": true}
  ]
}
```

Validate every mapping: field ID exists and is unique, key is allowed, type/options compatible, intent unambiguous, value verified locally and field still matches the same snapshot. Never let the model generate selectors, arbitrary JavaScript, navigation, clicks or file paths. If a page changes, invalidate mappings and re-inspect or hand off. For ambiguous fields or unknown widgets, pause. The deterministic executor retrieves local values only after validation and performs the existing Phase 4A safe operations. For legal consent, demographics, salary, authorization and other sensitive declarations, require human input/explicit review; no automatic consent. An LLM mapping cannot enable an unsupported portal or weaken the adapter's submission boundary.

### 5.8.2 Grounded screening answer drafts (Phase 4C)

Reuse scoped, approved Q&A first. For novel open-ended questions, optionally ask local Ollama to draft using only relevant verified profile/project facts and the public JD. Require evidence references or mark unsupported claims. Present a draft for approval/edit; insert only after explicit approval and only in supported fields, otherwise offer copy-only text. Never invent experience or answer mandatory legal/eligibility questions from inference. Do not store a new answer as reusable until the user explicitly approves its scope. If Ollama is slow/unavailable, use templates or manual input. No model-driven multi-step navigation, login or final submission.

### 5.9 Dashboard and analytics

A small React SPA with these views is sufficient. Use one local origin in the built release (FastAPI serves static assets); during development Vite may proxy API requests. No SSR, WebSockets or real-time message bus required; use manual refresh or bounded polling.

| View | Minimum features |
|---|---|
| Today | New high-fit jobs, urgent tasks, review queue, last sync status |
| Jobs | Search/filter/sort, score evidence, direct URL, shortlist/skip, import JD; relevance/unscreened filters and search coverage |
| Applications | Table with status, actual resume, timeline, manual update and tasks |
| Inbox review | Proposed recruitment events, accept/correct/dismiss; unresolved matches |
| Profile / Q&A | Local skill/preferences editor, resume inventory, approved answers |
| Insights | Counts and conversion by source/resume, missing skills, follow-up list |
| Settings | Provider status, source config, search plan preview/budgets, sync controls, kill switch, backup status |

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
| relevance_results | job_id FK, jd_hash, search_profile_version, classifier_version, relevance, evidence_json, created_at; unique cache key; add in 1C |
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
uv run python -m app.cli discover --refresh-plan
# Optional after Phase 1D is enabled:
uv run python -m app.cli discover --refine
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
| Prompt injection | External JD/email/page text is untrusted; validated plans/mappings, allowlisted source dispatcher, no direct model action privileges. |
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

### Phase 1A — Source integration and manual import (3–5 sessions)

1. Define normalized job schema and source adapter capabilities; implement Greenhouse with fixtures.
2. Implement exact identity, upsert and possible-duplicate flags; add Lever and Ashby one at a time.
3. Add safe manual URL/pasted JD import, timeouts, throttling and complete/partial feed handling.
4. Add `discover`, import and list CLI commands and a verified board watchlist. Optionally integrate one permitted search API if access and free quotas are available; otherwise document board-only coverage.

**Gate:** Repeat sync is idempotent; distinct requisitions survive; failed/partial feed does not close jobs; unsafe URLs rejected; full board retrieval does not depend on exact titles. No live job-count requirement.

### Phase 1B — Search planner (1–2 sessions)

1. Implement typed search profile and proposal schemas, manual/default plan and validation.
2. Add local or opt-in public/sanitized LLM provider via a fake provider first. Cache and preview role aliases, queries and target IDs; translate per source capability.
3. Execute approved plans using existing adapters; no arbitrary tools or URLs.

**Gate:** A nonstandard role alias can be generated and used; unknown sources/targets rejected; repeated plan does not cause duplicate calls; provider unavailable leaves saved/manual plan usable; private data stays local.

### Phase 1C — Semantic relevance screening (2–3 sessions)

1. Add batched structured relevance classification, evidence verification and conservative hard-blocker rules; test title/JD disagreement.
2. Persist screening states, uncertain and unscreened backlog, and cache by JD/profile/classifier version.
3. Add coverage summary and CLI filters; reuse public facts in Phase 2.

**Gate:** Fixtures include unusual relevant titles, misleading exact-match titles, missing JDs and incomplete model responses. Relevant roles are not removed by title filters; all valid candidates remain inspectable; no invalid model IDs/evidence are trusted; budget exhaustion leaves an explicit backlog.

### Phase 1D — Bounded refinement (optional, 1–2 sessions)

1. Add per-run history, budgets and stop conditions around existing planner/retriever/classifier functions.
2. Use a second proposal only when coverage indicates a useful untried action; cap rounds and deduplicate actions.

**Gate:** Fake search results show at least one additional relevant candidate from a revised permitted query or unused board; repeated plan, exhausted budget, no new results and cancellation stop correctly. For board-only runs never refetch unchanged boards to simulate search. If deferred, record this decision and proceed with the single-pass engine; no dependency on refinement for Phase 2.

### Phase 2 — Detailed JD analysis, ranking and usable MVP (2–4 sessions)

1. Define structured JD requirements with evidence, mandatory/preferred/unknown distinction; implement LLM extraction and local rules fallback.
2. Implement deterministic rubric, skill aliases, eligibility checks and resume comparison with fixtures; reuse valid facts from semantic screening.
3. Cache by JD/profile/resume/model/scoring versions; add rank CLI, shortlist/skip and manual application recording with event history.
4. Test ambiguous descriptions, unsupported claims, invalid model output, privacy routing and quota fallback.

**Gate:** The user can discover broadly, semantically screen, rank with evidence, shortlist, open a valid URL, apply manually and record a confirmed application. Scores are reproducible for identical structured inputs; hard blockers separate; unknowns visible. An unavailable model produces an explicit rules-only degraded mode, not a silent false verdict. This is the first useful release.

### Phase 3 — Tracking, Gmail and minimal dashboard (4–6 sessions)

**Build in order:**
1. Extend application/event/task models and manual state update operations. Add follow-up flags and deadline sorting.
2. Implement Gmail read-only OAuth setup with safe token storage; build fake Gmail fixtures first. Add bounded polling, classification, matching and review queue.
3. Expose core FastAPI endpoints with local authorization/CSRF/origin controls. Test request validation and status changes.
4. Build React Today, Jobs, Applications and Inbox review screens. Add import, shortlist and manual tracking flows; show sync errors and empty states.
5. Add optional local Ollama email extraction only after rule-based path works; use manual review when unavailable.

**Gate:** Repeat email sync creates no duplicate proposals/events; ambiguous emails cannot change status automatically; manual tracking works without Gmail; deadline uncertainty visible; API bound to loopback and protected; end-to-end synthetic UI workflow passes. Real OAuth pilot requires the user's consent.

### Phase 4A — Safe deterministic HITL assistance (4–7 sessions)

1. Add attempt model, cancellation, redacted audit logging and adapter contract; build synthetic fixture server and adversarial safety tests first.
2. Implement one Greenhouse layout with allowed operations/network policy, exact value validation and explicit resume choice.
3. Implement complete human handover, explicit confirmation, unknown submission outcome and manual fallback; add approved Q&A lookup.
4. Exercise CAPTCHA/login/unknown field, consent and unexpected submission routes in fixtures. Permitted live read-only layout inspection only after owner approval; never submit test applications. Enable live filling only after the owner approves tested portal support.
5. Expand Lever/Ashby independently after their own safety gates, if useful.

**Gate:** Zero automated submissions in adversarial fixtures; cancellation stops further actions; incorrect/blank fields surfaced; no auto-consent, private cloud calls or personal browser access; confirmed status requires evidence. If any safety gate fails, leave the adapter disabled and continue manual mode.

### Phase 4B — Dynamic LLM field mapping (1–3 sessions)

1. Extract safe per-snapshot descriptors for a supported synthetic form; implement deterministic alias matching.
2. Add local/explicitly opt-in sanitized LLM mapping for unknown labels; whitelist keys and validate IDs, types, options, intent and current DOM.
3. Pass only validated mappings to existing fill executor; pause on ambiguity; exercise injection, malformed mappings and changed page fixtures.

**Gate:** Alternate labels map to correct verified profile values; invalid or stale proposals cannot execute; no values or raw DOM leave the privacy boundary; every Phase 4A safety test still passes. Unsupported portals remain manual.

### Phase 4C — Grounded screening drafts (1–2 sessions)

1. Add approved/scoped Q&A lookup and simple local templates; add optional local model drafts with evidence references.
2. Present draft for explicit user approval; only approved answers may enter supported text fields. Manual copy is always available.

**Gate:** Missing facts yield human input, fabricated claims are rejected or flagged; no automatic consent, no automatic reuse of unapproved answers, no cloud fallback or submission. If local inference is unavailable, templates/manual answers work.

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
| Public provider unavailable | Saved/manual plan, rules-only screening/ranking and visible backlog |
| Relevant unusual title / misleading exact title | JD evidence determines relevance; no premature keyword rejection |
| Model proposes unknown source, repeated query or unsafe URL | Reject proposal; no call outside configured adapters |
| Search budget exhausted or model returns partial batch | Preserve candidates and report unscreened backlog and stop reason |
| Field mapper returns unknown key, stale field ID or hostile instructions | Reject mapping; no browser action |
| Screening draft invents experience | Reject/flag for review; never fill unapproved answer |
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

- Broader permitted source coverage, individual enterprise ATS integrations and authorized search feeds; new sources require owner approval.
- Improved cross-source deduplication and semantic skill matching if basic heuristics prove inadequate.
- Additional ATS adapters and more capable constrained navigation for multi-step forms; evaluate privacy and safety independently. Unrestricted browser agents remain out of scope until a separate design review.
- More robust Gmail incremental synchronization, calendar export, richer review and notification UX.
- Evidence-grounded resume comparison improvements, local interview preparation and richer cohort analytics.
- Better packaging, encrypted export workflows and optional local desktop experience.

Self-learning is explicitly deferred to a separate future specification; it is not designed, scaffolded or implemented here. Each future capability requires evidence that it solves a measured problem, a separate scope decision and safety tests. Avoid adding architecture merely to anticipate future work.

## 12. Decisions and limitations

- This v3 chooses React/Vite over Next.js, SQLAlchemy/Alembic over ad hoc SQL schema creation, public ATS APIs/manual imports over broad scraping, local deterministic ranking of LLM-extracted evidence over arbitrary LLM fit scores, bounded search planning/refinement over unrestricted agents, and validated semantic field mapping over unrestricted browser automation.
- The target architecture is Windows-local and single-user. Free provider models/quotas, board coverage, OAuth consent requirements, actual CPU performance and supported portal behavior must be validated during implementation. No real integrations or benchmarks have been executed in preparing this document.
- Start with the smallest usable release. If a capability proves unsafe, unsupported or too costly, keep its manual alternative and record the limitation rather than weakening the safety boundary.
