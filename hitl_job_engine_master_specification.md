# Local-First, Self-Learning HITL Job Engine — Master Specification

A zero-GPU, zero-subscription **Human-in-the-Loop (HITL)** job discovery, self-learning ranking, form-filling, and inbox-tracking system built to run locally on Windows around a single **30-minute daily ritual**.

---

## 1. Significance, Goals & Targets

### Why This System Exists (Significance)
* **Beats the "Spray-and-Pray" Trap:** Fully autonomous bots get accounts banned, hallucinate experience, and waste applications on bad fits. This system automates the repetitive 80% (discovery, scoring, form-filling, tracking) while keeping **you** in control of the final **Apply** click and high-ROI human outreach.
* **First-Mover Advantage for Freshers:** Official company career pages often publish roles 24–72 hours before job boards. Targeting whitelisted career pages and resolving aggregator links directly to employer portals avoids the 500+ applicant pileups on Easy Apply.
* **Closes the Loop Between Job Hunt & Study:** By tracking `missing_skills` across high-scoring roles and learning from your real click/interview outcomes, the system actively tells you *what to study next* and adapts as your skills grow.
* **100% Local, Private & Free:** Runs on any standard CPU laptop with **$0/month** in subscriptions, keeping your resume, credentials, and Gmail inbox under your control.

### Core Goals & Measurable Targets
* **Daily Time Cap:** Complete the entire job-hunt workflow in **30 minutes/day** (5 min triage + 15 min HITL applying + 10 min manual referrals/follow-ups).
* **Application Quality:** Submit **10–15 highly targeted, verified applications/day** (zero hallucinated answers, zero blind clicks).
* **Zero Missed Deadlines:** Automatically detect and pin **100% of OA and Interview invitations** from Gmail with deadlines.
* **Continuous Adaptation:** Transition from LLM rubric scoring to personalized ML ranking after **30–100 logged decisions**, pruning dead portals and weak resume versions every Sunday.

---

## 2. Zero-GPU, $0/Month Tech Stack

| Layer | Tool / Model | Role & Rationale |
| :--- | :--- | :--- |
| **Coding / Build Agents** | **Google Antigravity** (IDE/CLI) + **OpenCode CLI** (`deepseek-v4.1-flash-free` / `glm-5.3-flash-free`) + **Aider + Ollama** (offline backup) | Free coding agents to scaffold and maintain the repo without a $20/mo subscription. |
| **Cloud Inference APIs** *(Free GPUs)* | **Groq Free Tier** (`qwen/qwen3.8-27b`) primary + **OpenRouter `:free`** fallback | Runs large open-weight models (vision + tool-calling + 131K context) on cloud GPUs for free via OpenAI-compatible SDK. |
| **Local Private LLM** *(CPU)* | **Ollama** (`qwen2.5:3b` or `gemma3:4b`) | 100% offline, private JSON extraction for Gmail parsing—inbox data never leaves your laptop. |
| **Local ML & Embeddings** *(CPU)* | **`FastEmbed`** (`BAAI/bge-small-en-v1.5`, ~63 MB ONNX) + **`River`** (`LogisticRegression`) | Zero-GPU local job embeddings and incremental online learning (`learn_one`) from your clicks. |
| **Discovery & Scraping** | **`python-jobspy`** (GitHub `main`), Greenhouse/Lever/Ashby JSON APIs, Playwright | Fast, rate-limit-safe multi-source ingestion + aggregator-to-company redirect resolver. |
| **Form-Filling Engine** | **Playwright** (Tier 1) + **`browser-use==1.0.8`** (Tier 2) + Persistent Chrome Profile | Fast deterministic filling for standard ATS; AI vision/DOM navigation for unfamiliar portals. |
| **Backend, DB & UI** | **Python 3.11+**, **FastAPI**, **SQLite**, **React / Next.js + Tailwind** | Lightweight local-first stack (`localhost:3000`) scheduled via **Windows Task Scheduler**. |

---

## 3. Complete System Capabilities

### A. Fresher-First Multi-Source Discovery
1. **Whitelisted Company Watchlist (`config/targets.yaml`):**
   * **Tier A (Zero-Browser ATS JSON):** Polls public JSON endpoints for Greenhouse, Lever, and Ashby directly via Python `requests`, pre-filtering for fresher keywords (`Intern`, `Graduate`, `2027`, `Entry`, `Associate`, `SDE-1`, `0-1`) before spending any LLM tokens.
   * **Tier B (Custom/Enterprise Portals):** Uses Playwright to watch pre-filtered career page URLs (e.g., Workday, Amazon, Microsoft, Big 4) and diffs only *brand-new* links against SQLite.
2. **Aggregator → Direct Company Link Resolver:**
   * Uses **HiringCafe**, **FetchJobs**, and `python-jobspy` (Indeed/LinkedIn **External Apply only**, plus Naukri) as discovery radar.
   * `resolve_final_url()` follows redirects, strips UTM tracking parameters, and saves the **employer's direct career-page URL** so you apply at the source.
3. **Direct Fresher Channels:** Keeps **Unstop** (hiring challenges/hackathons) and **Internshala** (internship-to-PPO) tagged as `direct_portal` so high-conversion Indian fresher pipelines aren't filtered out.
4. **Automated Search Dorks & Manual Link Dropper:** Runs daily search dorks (`site:boards.greenhouse.io ...`) and lets you paste any URL from LinkedIn, X, or WhatsApp into the dashboard for instant scraping and scoring.
5. **Deduplication & Freshness:** SHA-256 hash on normalized `(company + title + location)` eliminates cross-board duplicates and prioritizes postings under 24–48 hours old.

### B. 2-Layer Matching + Self-Learning Preference Engine
1. **Layer 1 — Hard Deterministic Filters (0 LLM Tokens):** Drops senior titles (`Senior`, `Staff`, `Lead`, `Manager`), `3+ years` requirements, and unwanted locations instantly.
2. **Layer 2 — Atomic Boolean Rubric (Groq / Ollama):** Evaluates discrete `true/false` checks (`is_fresher_friendly`, `matches_primary_stack`, `matches_secondary_stack`, `projects_relevant`, `no_hard_blockers`) and computes a deterministic `0–100` score + auto-selects the best resume PDF (`Backend`, `AI/Data`, or `Full-Stack`).
3. **Layer 3 — Self-Learning Online ML (`FastEmbed` + `River`):**
   * Logs weighted feedback signals in SQLite:
     * `Skipped on Dashboard` = **0.0**
     * `Approved, Abandoned at Form` = **0.2**
     * `Clicked Apply` = **1.0**
     * `Received OA / Interview` = **1.5**
   * Updates incremental `River` weights on every action and blends scores dynamically as data grows:
     $$\text{Final Score} = (1 - \alpha) \cdot \text{Rubric\_Score} + \alpha \cdot \text{ML\_Apply\_Probability}$$
     *(Cold-start schedule: $\alpha = 0.0$ for 0–30 decisions → $\alpha = 0.3$ for 31–100 → $\alpha = 0.6$ for 100+).*
   * **Anti-Echo-Chamber Guardrail:** Reserves 10% (1–2 daily slots) for high-rubric "wildcard" jobs where the ML model is uncertain (~50%).
   * **Weekly Preference Sync:** Every Sunday, summarizes your last 15 Applied vs. Skipped JDs into `config/learned_preferences.md` and injects it into the LLM scorer.

### C. Living Profile & Study Progress Sync
* **`config/master_profile.json` (3 Skill Tiers):**
  * `production_ready`: Full scoring weight; safe for the form-filler to claim.
  * `currently_learning`: Flags matching jobs as `Stretch / Learning`; **blocked** from being claimed as expert experience on forms.
  * `avoid`: Auto-penalized stacks/roles (e.g., Manual QA, PHP).
* **Frictionless Updates:**
  * **Natural-Language CLI/Box (`update_profile.py`):** Type *"Finished Redis caching project, moved Docker to production_ready"* → LLM shows JSON diff → saves on confirmation.
  * **Dashboard Pills:** One-click promotion from `Learning` → `Ready` and availability toggles.
  * **Sunday Study Loop:** Dashboard aggregates top `missing_skills` from the week's roles to guide your next week of studying.

### D. Two-Tier HITL Form-Filling Agent
* **Tier 1 (Deterministic Playwright — 0 Tokens):** Fills Greenhouse, Lever, and Ashby in ~2 seconds; only calls LLM for open-ended custom questions.
* **Tier 2 (AI Browser Agent):** Uses `browser-use==1.0.8` + Groq (`qwen/qwen3.8-27b`) in `mode='ultrafast'` connected to your persistent Chrome profile (staying logged into Naukri, Instahyre, Wellfound, Indeed).
* **Programmatic Hard-Stop:** Code blocks any click matching `Submit`, `Apply`, or `Confirm`, and pauses immediately on CAPTCHAs, login walls, or unknown screening questions. You verify, click **Apply**, and press `Enter`.
* **Auto-Growing Q&A Bank & Proof:** Captures confirmation screenshots to `data/screenshots/` and saves any new answers you typed into `config/qa_bank.json`.

### E. Automated Email Sync & Tracking Dashboard
* **Connection:** Gmail API (OAuth 2.0 `gmail.readonly`) or IMAP + App Password.
* **Private Local Parsing:** Local Ollama extracts `{company, role, status, deadline, action_url, summary}` from new recruiter/ATS emails.
* **Forward-Only State Machine:** `DISCOVERED (0)` → `APPROVED (1)` → `APPLIED (2)` → `OA (3)` → `INTERVIEW (4)` → `OFFER (5)` (`REJECTED` allowed from any active stage).
* **Smart Matching & Alerts:** Locks Gmail `thread_id` to SQLite rows; auto-creates `source="email_auto"` rows for off-system/campus applications; pins urgent OA/Interview deadlines to the top banner; flags 14+ days of silence as `Follow Up / Likely Ghosted`.

---

## 4. Major Flaws & Built-In Mitigations

| Major Flaw | Engineering Mitigation |
| :--- | :--- |
| **Slow AI Browser Runs** | Batch approved jobs by portal (login once), cap daily approvals at 10–15, use Tier 1 Playwright for standard ATS, and enable `browser-use` ultrafast mode. |
| **LinkedIn IP Throttling (`HTTP 429`)** | Cap `python-jobspy` to 2–3 pages per query with randomized delays; shift bulk discovery to direct ATS JSON APIs, HiringCafe, FetchJobs, and Naukri. |
| **Hallucinated Form Answers** | Strict grounding in `master_profile.json` + `qa_bank.json`; `currently_learning` skills are read-only for scoring; unknown questions force a HITL pause. |
| **Free API Rate Limits** | OpenAI-compatible `llm_client.py` automatically falls back: Groq → OpenRouter `:free` → local Ollama. |
| **Over-Engineering Before Applying** | Ship in 3 strict phases—start applying with Phase 1 (CLI + SQLite) on Weekend 1 before building the React dashboard. |
| **Ambiguous Rejection Emails** | Lock `gmail_thread_id` on first match, fuzzy-match `(company + role)` within 60 days, and store full email timelines in `application_events`. |

---

## 5. Project Directory Structure

```text
job-engine/
├── config/
│   ├── master_profile.json      # 3-tier skills, bio, projects, CTC, notice period, resume paths
│   ├── qa_bank.json             # Auto-growing reusable answers for custom screening questions
│   ├── learned_preferences.md   # Weekly LLM summary of Applied vs. Skipped patterns
│   └── targets.yaml             # Whitelisted ATS slugs, custom career URLs, search queries
├── resumes/                     # Tailored PDFs (backend.pdf, ai_data.pdf, fullstack.pdf)
├── data/
│   ├── jobs.db                  # Local SQLite database
│   ├── river_model.pkl          # Persisted incremental River ML model
│   └── screenshots/             # Proof-of-submission PNGs linked to each applied job
├── backend/
│   ├── db.py                    # SQLite schema & forward-only state machine helpers
│   ├── llm_client.py            # Provider-agnostic wrapper (Groq -> OpenRouter -> Ollama)
│   ├── profile_updater.py       # Natural-language CLI/API updater for master_profile.json
│   ├── discover.py              # ATS JSON + Custom URL Watcher + JobSpy + Redirect Resolver
│   ├── scorer.py                # Layer 1 filters + Layer 2 rubric + Layer 3 FastEmbed/River ML
│   ├── email_sync.py            # Gmail API / IMAP poller + local Ollama JSON extractor
│   ├── runner/
│   │   ├── router.py            # Routes URL to Tier 1 (Playwright) or Tier 2 (browser-use)
│   │   ├── ats_deterministic.py # Fast zero-token fillers for Greenhouse / Lever / Ashby
│   │   └── hitl_agent.py        # browser-use==1.0.8 + hard-stop Submit blocker + pause hook
│   └── api.py                   # FastAPI server powering the local dashboard
├── frontend/                    # React / Next.js + Tailwind dashboard (localhost:3000)
└── morning_sync.bat             # Windows Task Scheduler entry point
```

---

## 6. Core SQLite Schema (`data/jobs.db`)

```sql
CREATE TABLE jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dedup_hash TEXT UNIQUE NOT NULL,        -- sha256(company + title + location)
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT,
    source TEXT NOT NULL,                   -- ats_greenhouse, watchlist_custom, aggregator_resolved, manual, email_auto
    apply_url TEXT NOT NULL,                -- final resolved company career URL
    jd_text TEXT,
    rubric_score INTEGER,                   -- 0 to 100 (Layer 2)
    ml_probability REAL,                    -- 0.0 to 1.0 (Layer 3 River)
    final_score REAL,                       -- blended score
    missing_skills TEXT,                    -- JSON array for Sunday study loop
    ai_verdict TEXT,
    recommended_resume TEXT,
    status TEXT DEFAULT 'DISCOVERED',       -- DISCOVERED, APPROVED, SKIPPED, APPLIED, OA, INTERVIEW, OFFER, REJECTED
    gmail_thread_id TEXT,
    deadline_at DATETIME,
    screenshot_path TEXT,
    discovered_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    applied_at DATETIME
);

CREATE TABLE feedback_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER REFERENCES jobs(id),
    action TEXT NOT NULL,                   -- SKIPPED, ABANDONED, APPLIED, OA_OR_INTERVIEW
    weight REAL NOT NULL,                   -- 0.0, 0.2, 1.0, 1.5
    skip_reason TEXT,                       -- Too Senior, Wrong Stack, Bad Company, Low Stipend
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE application_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER REFERENCES jobs(id),
    event_type TEXT NOT NULL,               -- APPLIED_CONFIRMED, OA_INVITE, INTERVIEW, REJECTED
    summary TEXT,
    gmail_link TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

---

## 7. Key Technical Setup Rules

* **Pin `browser-use` Exact Version:**
  ```bash
  pip install "browser-use==1.0.8" "pydantic-ai-slim[groq]"
  ```
* **Install `python-jobspy` from GitHub `main`:**
  ```bash
  pip install git+https://github.com/speedyapply/JobSpy.git
  ```
* **Install Local ML & Private Email Parsing:**
  ```bash
  pip install fastembed river fastapi uvicorn playwright
  playwright install chromium
  ollama pull qwen2.5:3b
  ```
* **Backup Coding Agent (If Antigravity Quota Runs Low):**
  ```bash
  npm i -g opencode-ai
  ```
* **Windows Task Scheduler (`morning_sync.bat`):** Schedule 10 minutes before your daily session:
  ```bat
  @echo off
  cd /d C:\path\to\job-engine
  call .venv\Scripts\activate
  python backend\discover.py
  python backend\email_sync.py
  ```

---

## 8. How to Proceed & Continue (Phased Build + Ongoing Targets)

### Phase 1: Lean MVP — Discovery, Scoring & Email Sync (Weekend 1: Days 1–2)
* **Build:** `master_profile.json`, `targets.yaml` (start with 15–20 whitelisted companies), `db.py`, `llm_client.py` (Groq + OpenRouter + Ollama), `discover.py`, `scorer.py` (Layers 1 & 2), `email_sync.py`, and a simple CLI triage script.
* **Exit Target:** One command pulls 30+ fresh fresher roles, resolves direct company URLs, scores them `0–100`, logs your existing Gmail applications, and lets you start applying immediately.

### Phase 2: HITL Form-Filler & Self-Learning Loop (Week 2: Days 3–7)
* **Build:** `ats_deterministic.py` (Greenhouse/Lever/Ashby), `hitl_agent.py` (`browser-use==1.0.8` + hard Submit blocker + screenshot capture + `qa_bank.json`), and Layer 3 `FastEmbed` + `River` online learning in `scorer.py`.
* **Exit Target:** Running your approved queue fills 10 applications sequentially in Chrome, pauses cleanly before every Submit click, logs confirmation screenshots, and updates `river_model.pkl` after every click.

### Phase 3: Monitoring Dashboard & Living Profile UI (Week 3: Days 8–12)
* **Build:** FastAPI (`api.py`) + React/Tailwind dashboard (`localhost:3000`) with Kanban/Table views, Manual Link Dropper, Urgent OA/Interview banner, 14-day Ghosting Detector, `My Profile` skill-tier pills, and `update_profile.py`.
* **Exit Target:** Complete 30-minute daily ritual runs end-to-end from `localhost:3000` with Windows Task Scheduler pre-fetching every morning.

### Ongoing Operating Targets (Week 4+)
* **Daily (30 Mins):**
  * **T-10m (Auto):** `discover.py` + `email_sync.py` run via Task Scheduler.
  * **Min 0–5:** Triage dashboard, drop manual links, approve top 10–15 jobs.
  * **Min 5–20:** Run HITL Form-Filler, verify fields, click **Apply**.
  * **Min 20–30:** Send 2–3 manual LinkedIn referral/follow-up notes for top targets.
* **Weekly Sunday Review (10 Mins):**
  * Run `learned_preferences.md` sync.
  * Review `Applied → OA/Interview` conversion by **Portal** and **Resume Version**; drop dead sources.
  * Check top `missing_skills` to set next week's study target and update `master_profile.json` via `update_profile.py`.