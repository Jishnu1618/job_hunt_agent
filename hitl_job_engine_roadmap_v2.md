# Local-First HITL Job Application & Tracking Engine (v2)

A zero-GPU, zero-subscription **Human-in-the-Loop (HITL)** job discovery, form-filling, and inbox-tracking system designed to run locally on Windows around a single **30-minute daily session**. It automates discovery, scoring, form-filling, and email status tracking while keeping you in full control of the final **Apply** click and high-ROI referral outreach.

**Changes from v1:** safer source weighting (less LinkedIn/Naukri scraping risk), supply-chain pinning, real deduplication, isolated browser profile for the AI agent, field-validation before pause, a global kill switch, richer schema (salary/visa/remote), resume-performance analytics, and drafting assistance for outreach.

---

## 1. System Overview & Tech Stack

| Dimension | Specification |
| :--- | :--- |
| **Hardware & Cost** | CPU-only local laptop; **$0/month** (no Gemini API, no Claude/Codex subscriptions) |
| **Build Tools** | Google Antigravity IDE/CLI + OpenCode CLI (`deepseek-v4.1-flash-free` / `glm-5.3-flash-free`) |
| **Runtime LLMs** | **Groq Free Tier** (primary) + **OpenRouter `:free`** (fallback) + **Local Ollama** (private email parsing, all PII-bearing tasks) |
| **Core Runtime** | Python 3.11+, FastAPI, SQLite, Playwright, `browser-use==1.0.8`, React/Next.js + Tailwind |
| **Daily Cadence** | 10 min automated pre-run → 5 min triage → 15 min HITL form-filling → 10 min manual outreach |
| **Safety Primitives** | Code-level Submit/Apply blocker, dedicated automation-only Chrome profile, global kill switch, per-action audit log |

---

## 2. Core System Capabilities

### Multi-Source Job Discovery & Deduplication
* **Primary sources (low/no platform risk):** Direct JSON polling of Greenhouse, Lever, and Ashby career pages, plus aggregator APIs (Adzuna, Jooble, Arbeitnow, RemoteOK). Fast, immune to job-board rate limits, no ToS exposure.
* **Secondary source (accept-the-risk tier):** `python-jobspy` against LinkedIn/Naukri/Glassdoor/Indeed, run from a **separate throwaway browser profile/account**, never your primary identity, capped to 2–3 pages/query with randomized delays. Treat this as a bonus feed, not the backbone — if it gets throttled or banned, the system keeps working fine on the primary sources.
* **Automated Search Dorks:** Daily targeted queries (e.g., `site:boards.greenhouse.io "Software Engineer"`) to surface unlisted career-page roles.
* **Manual Link Dropper:** Paste any URL into the dashboard; the backend scrapes, normalizes, and scores it immediately.
* **Deduplication (fixed):**
  1. Normalize `company`, `title`, `location` — lowercase, strip punctuation, collapse whitespace, strip trailing level markers (`ii`, `2`, `sr.`, etc. into a separate `seniority` field rather than leaving them to pollute the title match).
  2. Hash the normalized triple with SHA-256 for exact-duplicate rejection.
  3. Run a secondary embedding-similarity pass (local `sentence-transformers`) against recent rows to catch near-duplicates the hash misses (e.g. slightly different title wording across boards).
  4. **Re-application guard:** warn (don't block) if an `APPLIED` row already exists for the same company within the last 90 days, even if the job hash differs — catches reposted roles.

### Grounded AI Scoring & Resume Routing
* Evaluates each JD in a fresh, stateless call against `master_profile.json`.
* Outputs strict JSON: `match_score (0–100)`, `missing_skills`, 2-line rationale, `recommended_resume`, plus newly added structured fields: `salary_range` (extracted or flagged "not listed"), `visa_sponsorship` (yes/no/unclear), `remote_type` (remote/hybrid/onsite), `seniority`.
* Scores are computed against **all** resume variants, not just the top pick, so you can see the runner-up score too.

### Two-Tier HITL Form-Filling Agent
* **Tier 1 (Fast Deterministic — 0 LLM Tokens):** Plain Playwright scripts for Greenhouse/Lever/Ashby, LLM called only for open-ended custom questions. **New:** after filling, a validation pass checks every required field is non-empty before advancing to review — a silently-broken selector now surfaces as a loud warning instead of an unreviewed blank field.
* **Tier 2 (AI Browser Agent):** `browser-use==1.0.8` on a **dedicated, automation-only Chrome profile** (separate from your personal browsing profile) with a strict `allowed_domains` allowlist, so a misfire can't touch your personal accounts or browsing session. Every action the agent takes (not just the final submit) is written to an audit log.
* **Programmatic Hard-Stop:** Code-level guardrails block any click on `Submit`, `Apply`, or `Confirm`, and pause immediately on CAPTCHAs, login walls, or unknown screening questions. You verify, click **Apply**, and hit `Enter` to advance. New answers are saved back to `qa_bank.json`.
* **Global Kill Switch:** a single flag checked by discovery, scoring, and the form-filler before every run — flip it to instantly halt all automation (e.g., you've landed an offer, or something is misbehaving).

### Automated Email Sync & Funnel Dashboard
* Gmail via OAuth 2.0 (`gmail.readonly`) or IMAP + App Password.
* Parsed locally via Ollama (`qwen2.5:3b` / `gemma3:4b`) — inbox content never leaves your laptop.
* **Expanded state machine:** `Discovered → Approved → Applied → OA → Interview → Offer → Offer Accepted / Offer Declined`, with `Rejected` and `Withdrawn` reachable from any non-terminal stage, and `Ghosted` auto-applied after 14+ days of silence (distinct from the live `Follow Up` flag so your funnel stats stay accurate).
* Urgent OA/Interview deadlines pinned to the top of the dashboard.

### New: Outreach & Analytics Layer
* **Referral/follow-up draft generator:** for your daily 10-minute outreach window, locally drafts a referral-request message or a follow-up email per target — you review, edit, and send manually. Nothing is auto-sent.
* **Interview-prep auto-brief:** the moment a row moves to `INTERVIEW`, generate a one-time local brief — company notes pulled from the JD/company page you already scraped, plus likely questions for the role.
* **Resume-performance analytics:** track `recommended_resume` against downstream outcome (`APPLIED → OA → INTERVIEW → OFFER`) per variant, so you see which resume is actually converting, not just which one the scorer picked.
* **Weekly funnel report:** conversion rate by source and by resume variant, generated by the local LLM, shown on the dashboard and optionally emailed to yourself.

---

## 3. Built-In Mitigations for Major Flaws

| Flaw | Concrete Engineering Fix |
| :--- | :--- |
| **LinkedIn/Naukri ToS & ban risk** | Demote to a secondary, accept-the-risk source on a throwaway profile; primary volume comes from ATS JSON APIs + aggregators, which carry no account risk. |
| **Supply-chain drift (`pip install ...@main`)** | Pin `python-jobspy` to a specific commit SHA, not a floating branch; bump deliberately after testing. |
| **Weak deduplication** | Normalize before hashing + secondary embedding-similarity pass + 90-day re-application guard by company. |
| **Tier 2 agent acting on your real accounts** | Dedicated automation-only Chrome profile, strict domain allowlist, full action-level audit log (not just the submit click). |
| **Silently broken form selectors** | Post-fill validation: flag any required field left empty before advancing to human review. |
| **No global stop** | Single kill-switch flag checked before every discovery/scoring/fill run. |
| **Slow AI Browser Runs** | Batch approved jobs by portal (login once), cap daily approvals at 10–15, Tier 1 for standard ATS, `browser-use` ultrafast mode. |
| **Hallucinated Answers** | Strict `master_profile.json` grounding; pause and ask rather than guess on missing data. |
| **Free API Rate Limits** | Provider-agnostic wrapper: Groq → OpenRouter `:free` → local Ollama fallback, no mid-session crash. |
| **Ambiguous Email Matching** | Lock Gmail `thread_id` to SQLite rows on first match; auto-create `source="email_auto"` rows for off-system applications. |
| **No backup / single point of failure** | Weekly scripted export of `config/` + `jobs.db` to an encrypted archive on a second drive or private cloud folder. |

---

## 4. Project Directory Structure

```text
job-engine/
├── config/
│   ├── master_profile.json      # Ground truth: bio, skills, projects, CTC, notice period, resume paths
│   ├── qa_bank.json             # Auto-growing reusable answers for custom screening questions
│   ├── kill_switch.flag         # Presence/value of this file halts all automation
│   └── targets.yaml             # Search queries, ATS company slugs (Greenhouse/Lever/Ashby)
├── resumes/                     # Tailored PDFs (backend.pdf, ai_data.pdf, fullstack.pdf)
├── data/
│   ├── jobs.db                  # Local SQLite database
│   ├── screenshots/             # Proof-of-submission PNGs linked to each applied job
│   └── backups/                 # Weekly encrypted exports of config/ + jobs.db
├── backend/
│   ├── db.py                    # SQLite schema & state machine helpers
│   ├── llm_client.py            # Provider-agnostic wrapper (Groq -> OpenRouter -> Ollama)
│   ├── discover.py              # ATS JSON + aggregator fetchers, JobSpy (secondary), deduplicator, JD scorer
│   ├── dedup.py                 # Normalization + hashing + embedding-similarity pass + re-application guard
│   ├── email_sync.py            # Gmail API / IMAP poller + local Ollama JSON extractor
│   ├── outreach.py              # Referral/follow-up draft generator, interview-prep brief generator
│   ├── analytics.py             # Resume-performance and weekly funnel report generation
│   ├── runner/
│   │   ├── router.py            # Routes URL to Tier 1 (Playwright) or Tier 2 (browser-use)
│   │   ├── ats_deterministic.py # Fast zero-token fillers + post-fill field validation
│   │   └── hitl_agent.py        # browser-use==1.0.8 on dedicated profile + hard-stop + action audit log
│   └── api.py                   # FastAPI server powering the local dashboard
└── frontend/                    # React / Next.js + Tailwind dashboard (localhost:3000)
```

---

## 5. Core SQLite Schema (`data/jobs.db`)

```sql
CREATE TABLE jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dedup_hash TEXT UNIQUE NOT NULL,        -- sha256(normalized company + title + location)
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT,
    seniority TEXT,                         -- extracted separately from title, e.g. "II", "Senior"
    remote_type TEXT,                       -- remote / hybrid / onsite
    salary_range TEXT,                      -- extracted, or 'not_listed'
    visa_sponsorship TEXT,                  -- yes / no / unclear
    source TEXT NOT NULL,                   -- ats_greenhouse, ats_lever, jobspy_linkedin, manual, email_auto
    apply_url TEXT NOT NULL,
    jd_text TEXT,
    match_score INTEGER,                    -- 0 to 100, for the recommended resume
    all_resume_scores TEXT,                 -- JSON: {"backend": 82, "ai_data": 91, "fullstack": 70}
    ai_verdict TEXT,
    recommended_resume TEXT,                -- path to selected PDF
    status TEXT DEFAULT 'DISCOVERED',       -- DISCOVERED, APPROVED, SKIPPED, APPLIED, OA, INTERVIEW,
                                             -- OFFER, OFFER_ACCEPTED, OFFER_DECLINED, REJECTED, WITHDRAWN, GHOSTED
    gmail_thread_id TEXT,
    deadline_at DATETIME,                   -- populated by email_sync for OAs/Interviews
    screenshot_path TEXT,
    discovered_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    applied_at DATETIME
);

CREATE TABLE application_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER REFERENCES jobs(id),
    event_type TEXT NOT NULL,               -- APPLIED_CONFIRMED, OA_INVITE, INTERVIEW, REJECTED, GHOSTED, WITHDRAWN
    summary TEXT,
    gmail_link TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE agent_action_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER REFERENCES jobs(id),
    action TEXT NOT NULL,                   -- e.g. "clicked field:email", "navigated:apply_url"
    tier TEXT NOT NULL,                     -- tier1 / tier2
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

---

## 6. Key Technical Implementation Rules

* **Pin `browser-use` Exact Version:**
  ```bash
  pip install "browser-use==1.0.8" "pydantic-ai-slim[groq]"
  ```
* **Pin `python-jobspy` to a commit SHA, not `main`:**
  ```bash
  pip install git+https://github.com/speedyapply/JobSpy.git@<commit-sha>
  ```
  *(Re-pin deliberately after testing a new commit — never float on a branch.)*
* **Two Chrome profiles, not one:** a personal profile for your own browsing, and a separate automation-only profile (`Browser('chrome', user_data_dir='.../job-engine-profile')`) that only the agent uses — isolates any agent misfire from your real accounts.
* **Kill switch check:** every entry point (`discover.py`, `hitl_agent.py`, `email_sync.py`) checks `config/kill_switch.flag` first and exits immediately if set.
* **Encrypt or exclude sensitive files:** `master_profile.json`, `jobs.db`, and `resumes/` should never be committed to a public repo; if you back this up to cloud storage, use an encrypted archive, not a raw folder sync.
* **Windows Automation:** Schedule `morning_sync.bat` via Windows Task Scheduler, 10 minutes before your session:
  ```bat
  @echo off
  cd /d C:\path\to\job-engine
  call .venv\Scripts\activate
  python backend\discover.py
  python backend\email_sync.py
  ```

---

## 7. 4-Phase Build Roadmap

| Phase | Timeline | Deliverables | Exit Criteria (Definition of Done) |
| :--- | :--- | :--- | :--- |
| **Phase 1: Lean MVP** *(Discovery + Email Sync)* | **Weekend 1 (Days 1–2)** | `master_profile.json`, `jobs.db`, `llm_client.py`, `discover.py` (ATS JSON + aggregators first, JobSpy as secondary), `dedup.py`, `email_sync.py`, CLI triage script | One command pulls 30+ fresh jobs, dedupes them correctly across sources, scores them 0–100 with salary/visa/remote fields, lets you approve in terminal, and syncs existing Gmail statuses into SQLite. |
| **Phase 2: HITL Form-Filler** | **Week 2 (Days 3–7)** | `ats_deterministic.py` with field validation, `hitl_agent.py` on a dedicated Chrome profile with action logging, hard Submit-blocker, confirmation screenshots, `qa_bank.json`, `kill_switch.flag` wiring | "Run Approved" fills 10 applications sequentially, flags any blank required field before pausing, pauses cleanly before every Submit click, and logs both screenshots and an action-level audit trail. |
| **Phase 3: Monitoring Dashboard & Outreach** | **Week 3 (Days 8–12)** | FastAPI + React/Tailwind Kanban & Table UI, Manual Link Dropper, Urgent OA/Interview banner, Ghosting detector, `outreach.py` (referral/follow-up drafts, interview-prep briefs) | Full 30-minute daily ritual runs end-to-end from `localhost:3000`, with draft outreach messages ready for your review each morning. |
| **Phase 4: Analytics & Hardening** | **Week 4 (Days 13–16)** | `analytics.py` (resume-performance + weekly funnel report), backup script to `data/backups/`, re-application guard tuning | Weekly report shows conversion by source and resume variant; a backup runs automatically and restores cleanly in a dry run. |

---

## 8. Daily 30-Minute Operating Routine

1. **T-10 mins (Automated):** Windows Task Scheduler runs `discover.py` and `email_sync.py` to pull fresh jobs, dedupe, score, extract salary/visa/remote fields, and update email statuses.
2. **Min 0–5 (Triage):** Open `localhost:3000`, drop any manual links, review the top 10–15 matches (with runner-up resume scores visible), and click **Approve**.
3. **Min 5–20 (HITL Form-Filling):** Click **Run Approved**. Verify each pre-filled form (including the field-validation warnings) in Chrome, click **Apply**, and press `Enter` to move to the next application.
4. **Min 20–30 (High-ROI Outreach):** Review and send the day's auto-drafted referral requests and follow-ups for your top targets; approve any new interview-prep briefs for upcoming calls.
