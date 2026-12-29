# Lighthouse — Design

Date: 2026-12-28
Status: Draft, awaiting approval

## 1. Intent

Lighthouse is a small self-hosted web app that finds two kinds of jobs for each approved user:

1. **Relocation jobs** — jobs in the countries/cities the user wants to move to, where the employer genuinely offers visa sponsorship or relocation support the user can actually use.
2. **Remote jobs** — remote jobs the user can take from where they currently live.

On a fixed interval, one shared run pulls jobs from several sources, filters them cheaply in code, sends only the survivors to an LLM (the owner's OpenRouter key) to confirm relocation support and extract structured details, and delivers matches into each user's jobs table.

Audience: the owner and friends for now; may open up later. Design for a small group, keep the door open for growth.

## 2. Goals, non-goals, anti-goals

**Goals**
- Open registration with **admin approval**; cookie-based login.
- Per-user search setup: multiple target locations (country, optional city), multiple job titles with hidden, automatically generated variants.
- One shared, scheduled run for everyone (`POLL_INTERVAL_HOURS`, default 48).
- One server-level OpenRouter key and model (env vars), used for classification and title variants.
- Cheap keyword gate and title/location matching before any LLM call; LLM only for jobs at least one approved user needs.
- Deduplication so no job is processed twice.
- A jobs table with viewed/unviewed state and hide-viewed.
- Jobs older than 90 days purged with all related data.
- Admin section: approve/manage users (with last-active time), view run reports, Run now.
- Detailed per-run report logged in the backend and visible to admins only.
- Simple, good-looking UI (theme **Sage**, §12).

**Non-goals (v1)**
- BYOK / per-user keys, per-user schedules.
- Run reports or costs visible to regular users.
- In-app spending limits (the owner sets a limit on the OpenRouter key itself).
- Email verification, email-based password reset (admin resets via CLI).
- Tier 2/3 job sources, LinkedIn/Indeed scraping.
- Notifications (email, push, chat).
- Dark mode; mobile-specific layout (responsive enough to use on a phone is fine).

**Anti-goals** (failure even if it "works")
- **Missing genuine jobs.** Owner's rule: *duplicates are preferred over missing a genuine non-duplicate job.* Every filter, dedup rule and matcher leans toward keeping a job when in doubt.
- Spending tokens twice on the same job, or on jobs no approved user needs.
- A noisy table full of irrelevant matches.

## 3. Constraints

- Backend Python, async FastAPI, SQLite. Frontend Preact. (Owner's choice.)
- LLM access only via OpenRouter, one server key.
- Two processes from one codebase: `web` (FastAPI) and `worker` (run loop) — §7.
- Sources must be fetchable without paid APIs or browser automation.
- Attribution required for Himalayas and the CC BY 4.0 ATS dataset. Arbeitnow asks for payment for commercial use; Himalayas forbids redistribution to other job boards — fine for private use, revisit if this goes public.

**Environment variables**

| Variable | Default | Purpose |
|---|---|---|
| `OPENROUTER_API_KEY` | — (required) | Key for all LLM calls |
| `OPENROUTER_MODEL` | recommended model (§11) | Model for classification and title variants |
| `POLL_INTERVAL_HOURS` | 48 | Time between scheduled runs |
| `SESSION_IDLE_MINUTES` | 30 | Session expiry after last activity |
| `SECRET_KEY` | — (required) | Session/cookie signing |
| `DATABASE_URL` | `sqlite+aiosqlite:///data/lighthouse.db` | Database location |
| `HIMALAYAS_API_KEY` | empty | Optional; raises Himalayas rate limits |
| `RETENTION_DAYS` | 90 | Purge age (builder's call to expose; owner set 90) |
| `LOOKBACK_DAYS` | 60 | Max posting age accepted at fetch time |

## 4. Approaches considered (decisions)

### 4.1 Title matching
| Option | Summary | Verdict |
|---|---|---|
| A. Built-in synonym list only | Hand-written synonym groups + word-order-free matching | Weak beyond tech roles |
| **B. A + one-time LLM expansion per title** | Saving a title triggers one LLM call that generates variants; matching is plain text against the variants | **Chosen.** Any profession, ~$0.0001 per title once, zero per-job cost |
| C. Embedding similarity | Score every job title against user titles | Rejected: noisy, opaque, adds a ~100 MB model |

Variants are **hidden from users** (they can't accidentally delete or edit them). Users add more titles if they want more coverage. Admins can view a user's variants read-only and regenerate them.

### 4.2 Seniority
Seniority words ("Senior", "Lead", "Staff", "II") are ignored in matching. Users set a **minimum years of experience** instead, applied as a table filter (§10.4).

### 4.3 Classification sharing
Jobs are stored and classified **once globally**. The LLM extracts job-level facts only; per-user eligibility is computed in code.

### 4.4 Scheduling
| Option | Verdict |
|---|---|
| **DB-driven loop in a worker process** | **Chosen.** Schedule derived from the `runs` table: restart-safe, handles Run now and crashes, ~10 lines |
| APScheduler | In-memory schedule resets on restart unless given its own job store — more parts for one job |
| Cron / systemd timer | Awkward in Docker; Run now would need the web process to spawn processes |
| Celery | Needs a broker (no SQLite support), Beat has the same persistence issue, sync tasks fight our asyncio pipeline; built for distributing many tasks, we have one job per 48 h. Revisit (or arq / Procrastinate) at Postgres scale |

### 4.5 Job sources
**Owner chose Tier 1 for v1.** Fetchers are pluggable: adding a Tier 2 source = one new module.

| Tier | Sources |
|---|---|
| **1 (v1)** | Greenhouse, Ashby, Lever public board APIs · Himalayas API · Arbeitnow API · HN "Who is hiring" (Algolia) · We Work Remotely RSS |
| 2 (later) | Workable, Recruitee, Personio, Teamtailor, SmartRecruiters · RemoteOK, Jobicy · Relocate.me (HTML) · Reed (UK) · Welcome to the Jungle |
| 3 (optional) | LinkedIn/Indeed via JobSpy (home IP, opt-in) · VisaSponsor.jobs, TokyoDev/Japan Dev |
| Skip | The Muse (dead), Remote.co (paywalled), Remotive (11-job free API), Glassdoor/Wellfound (bot walls), Adzuna/Jooble/Careerjet (snippets only), USAJobs |

### 4.6 Database
SQLite for v1 (simplest to run; fine up to a few hundred users). Code stays portable (SQLAlchemy, standard SQL, no SQLite-only features) so moving to Postgres is configuration + data migration. See §14.

## 5. Tier 1 sources — fetch plan

All return full job descriptions. Endpoints verified live 2026-12-28.

| Source | Endpoint | Notes |
|---|---|---|
| Greenhouse | `GET boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true` | Whole board per call; HTML `content` |
| Ashby | `GET api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true` | `descriptionPlain`, `isRemote`, `workplaceType` |
| Lever | `GET api.lever.co/v0/postings/{slug}?mode=json` (EU: `api.eu.lever.co`) | Try EU host if global 404s; remember in `ats_boards.host` |
| Himalayas | `GET himalayas.app/jobs/api/search` | Remote only. **One query per distinct normalized title across all approved users** (+ `country` filter). Attribution required |
| Arbeitnow (visa) | `GET arbeitnow.com/api/job-board-api?visa_sponsorship=true` | Response has no visa field; tag jobs from this query `arbeitnow_visa` |
| Arbeitnow (general) | `GET arbeitnow.com/api/job-board-api` | For its remote jobs |
| HN Who is hiring | Algolia `search_by_date?tags=story,author_whoishiring` → `hn.algolia.com/api/v1/items/{id}` | Current + previous month's threads. One job row per top-level comment |
| We Work Remotely | RSS (all + relevant categories) | Remote only |

**ATS company list.** Seed from `storesignalhq/ats-job-boards` (CC BY 4.0; ~5.6k Greenhouse, ~3.4k Ashby, Lever) via CLI import; re-import monthly without touching manually added boards. Admin can add slugs via CLI. Credit on the About page.

**Politeness.** Per-host concurrency limits and timeouts; a failing source/board is logged and skipped, never fails the run.

## 6. Architecture

```
docker compose
 ├─ web     FastAPI: API, static Preact build, auth, /extend, admin
 └─ worker  run loop: purge → variants → fetch → match → gate → classify → deliver
 (shared SQLite file on a volume, WAL mode)
```

The pipeline is written as separate stages so a future switch to a task queue changes only what invokes them.

## 7. Scheduling

The worker loops every ~30 s:

```python
while True:
    if a_run_was_requested():                         # Admin "Run now" → runs row with status 'queued'
        start_run(trigger="manual")
    elif now() >= last_scheduled_run_start() + POLL_INTERVAL_HOURS:
        start_run(trigger="scheduled")
    sleep(30)
```

- Schedule is derived from `runs`, not memory: restarts keep the same next-run time; after downtime longer than the interval, exactly one run starts on boot (no catch-up backlog).
- One run at a time. While running, the worker updates `runs.heartbeat_at` every minute. On startup, a `running` run with a stale heartbeat is marked `failed` and work continues fresh; completed classifications are kept.
- Run now is disabled in the UI while a run is queued or running.

## 8. The run pipeline

1. **Purge.** Delete jobs where `COALESCE(posted_at, first_seen_at)` is older than `RETENTION_DAYS`, cascading to `user_jobs`; record each in `purged_jobs` so it can't come back as new.
2. **Variants.** Generate variants for any title that has none (covers failed background generation).
3. **Build matching indexes** in memory from approved users' variants and locations (§9).
4. **Fetch** all sources (streaming, board by board). Skip any posting whose known `posted_at` is older than `LOOKBACK_DAYS`, or whose `(source, source_job_id)` is in `purged_jobs`.
5. **Normalize** to a common record (HTML → text, dates, remote flags). Count title words for `title_word_counts` (§9.4).
6. **Identity dedup.** Batch-lookup `(source, source_job_id)`. Known and `content_hash` unchanged → bump `last_seen_at`, clear `closed_at`, skip the rest. Changed → re-gate and re-classify.
7. **Title match** (index, §9). No approved user matches → discard (not stored). HN comments are matched on full text.
8. **Location / mode pre-filter** per matched user (loose): job location mentions a target country/city, or the job looks remote. Keep only jobs that pass for at least one user whose title also matched.
9. **Keyword gate** (§10.1), stored on the job.
10. **Cross-source dedup** (§10.2); duplicates reuse the original's classification.
11. **Classify** (§11) every stored, gate-passing, unclassified job. **A job is classified only if at least one approved user needs it** (steps 7–9 all passed for the same user). If OpenRouter refuses because the key limit is reached, stop classifying, leave the rest `pending` for the next run, and mark the run `partial`.
12. **Per-user eligibility** (§10.3) for the users each job matched; insert new `user_jobs` rows.
13. **Closure** for ATS boards fetched successfully this run (§8.1).
14. **Save** `title_word_counts`; finish the run row (`status`, counts, tokens, cost, `details`), and emit one structured log line with the full report.

### 8.1 Closed jobs
- After a **successful** full fetch of an ATS board: jobs present → `last_seen_at = now`, `closed_at = NULL` (re-published jobs reopen). Stored jobs from that board with older `last_seen_at` and `closed_at IS NULL` → `closed_at = now`.
- A failed download (timeout, 5xx, parse error) never closes anything.
- A board returning 404 increments `consecutive_failures`; only when it is deactivated after several consecutive failed runs are its remaining jobs closed.
- Feed sources (Himalayas, Arbeitnow, HN, WWR) never close jobs; they age out via purge.
- Closed jobs stay in users' tables (permanent log), greyed with a "Closed" label.

## 9. Title matching

### 9.1 Variants
- Saving a title triggers background variant generation (server key/model). Users never see variants. The typed title itself is always a variant.
- Built-in synonym groups supplement LLM variants (`origin = builtin`).

### 9.2 Normalization (variants and job titles)
Lowercase; unify spelling variants (full stack / fullstack / full-stack; front end / frontend; back end / backend; Sr. → senior); split into words keeping `c++`, `c#`, hyphenated terms; **drop seniority words** (junior, jr, senior, sr, lead, staff, principal, intern, i–iv, level numbers).

### 9.3 Match rule
A job title matches a variant if it contains **all words of the variant**, whole words, any order, extra words allowed ("engineer" ≠ "engineering").
**Filler words** (small editable list: development, application, applications) are optional inside a variant as long as ≥ 2 real words remain: "backend development engineer" also matches "backend engineer"; "development engineer" stays as is. Implemented by also indexing the reduced form.

### 9.4 Index
```python
owners_by_chip: dict[frozenset[str], set[tuple[user_id, title_id]]]   # identical variants across users merged
index:          dict[str, list[tuple[frozenset[str], owners]]]        # anchor word → variants filed under it
```
- Each distinct variant is filed under its **least common word** (anchor). Matching a job title looks up only its own words and checks those variants for a subset match. Work scales with number of jobs × words per title, not with users or variants. Correctness never depends on the anchor choice.
- Word rarity comes from `title_word_counts`: during each run, all fetched titles' words are counted; only counts for words appearing in any variant are saved (hundreds to a few thousand rows). A built-in list of generic job-title words (engineer, developer, manager, analyst, specialist, assistant, …) is treated as very common, covering the first run and newly added titles. Ties break alphabetically.
- Locations: users indexed by target country; remote jobs checked against remote scope for candidate users only.

## 10. Filtering rules

> **Superseded in part (2026-12-29):** model, reasoning and provider routing, the compact answer format, requirement tags and the location-aware pre-filter are specified in `2026-12-29-cost-and-location-design.md`.


### 10.1 Keyword gate
Pass if **either**:
- **Relocation path:** broad dictionary of visa/relocation phrases (visa sponsorship, we sponsor, relocation package/assistance/support/bonus/allowance, relocate you, immigration support, work permit support, Blue Card, H-1B, skilled worker visa, highly skilled migrant, Critical Skills, Global Talent visa, moving costs, plus common non-English equivalents such as German "Visum"/"Umzugskosten", Dutch "kennismigrant"). Arbeitnow `arbeitnow_visa` jobs pass automatically.
- **Remote path:** source flags remote, or text contains remote phrases (remote, fully remote, work from anywhere, distributed team, remote-first, WFH, anywhere in the world, …).

Dictionary lives in one editable module. Negative phrases do **not** exclude at the gate.

### 10.2 Deduplication
- Identity: `(source, source_job_id)`, always.
- Cross-source: same job **only** when normalized company + title + location match exactly. Duplicate sets `duplicate_of`, reuses classification, never gets `user_jobs` rows. Kept (not discarded) so it's recognized instantly next run.
- Gate-failed jobs are remembered by identity; re-gated only if content changes.

### 10.3 Per-user eligibility (code)
**Relocation job** (any work mode, e.g. "remote within Germany, we sponsor visas" counts for a user targeting Germany) is shown if:
- a job location is in one of the user's target countries (and city, if specified — loose), **and**
- LLM confirmed visa sponsorship or relocation support, **or** the job carries `arbeitnow_visa`, **and**
- no stated work-authorization requirement excludes the user. Users count as authorized in their citizenship countries/blocs and their residence country. If the job states nothing about authorization: no tag, no exclusion.

**Remote job** is shown if its scope fits the user's residence/timezone, and work authorization doesn't exclude them:

| Job says | Label | Shown? |
|---|---|---|
| Anywhere | Worldwide | Yes |
| Country/region/timezone including the user (residence country, continent, or UTC-offset overlap) | Your region | Yes |
| Country/region/timezone excluding the user | — | No |
| Just "Remote" | Unspecified | Yes, labeled |

**Permanent log.** Once inserted, a `user_jobs` row stays until the job is purged — regardless of later settings changes or re-classification. Settings changes affect only future runs; the settings page says so.

### 10.4 Min YoE (table-time filter)
Applied when rendering, so changes are instant. Shown if the job's stated YoE upper bound ≥ the user's setting ("3–5 years" with setting 5 → shown; "2+" → hidden; "5+" → shown). No stated YoE → always shown. No setting → no filter.

## 11. LLM

> **Superseded in part (2026-12-29):** model, reasoning and provider routing, the compact answer format, requirement tags and the location-aware pre-filter are specified in `2026-12-29-cost-and-location-design.md`.


- OpenRouter chat completions with structured output (JSON schema); usage accounting on to get exact cost per call.
- **Classification output (job-level facts only):**
  - `relocation_support` yes/no + evidence quote; `visa_sponsorship` yes/no/not_mentioned + evidence.
  - `work_authorization_requirements`: list of `{scope: country|bloc|region, value, kind: citizenship|existing_work_authorization}`.
  - `titles` (list; first = primary — HN comments may list several roles), `company`.
  - `locations` `[{city, country}]`; `work_mode` onsite/hybrid/remote; `employment_type`.
  - `remote_scope` `{type: worldwide|countries|regions|timezones|unspecified, values}`.
  - `requirements` (≤ ~6; technical skills for technical roles, key qualifications otherwise).
  - `yoe_min`, `yoe_max`; `posted_date` if stated and missing from the source.
- **Title variants:** separate small prompt, same key/model; tokens and cost added to the next run's totals.
- **Model candidates** (OpenRouter prices 2026-12-28, $/M in/out): Qwen 3.7 Flash (0.03/0.13), Mistral 5 Nano (0.04/0.12), DeepSeek V4.1 Flash (0.05/0.24), GPT-OSS 120B (0.09/0.36), Claude Haiku 5.5 (0.10/0.50), GPT-6 Luna (0.10/0.50). ~$0.10–0.40 per 1,000 classified jobs.
- **Default `OPENROUTER_MODEL`:** during the build, benchmark the six on ~50 hand-labelled real postings; default to the cheapest that gets relocation/work-authorization calls right.
- **Spending limit:** set on the OpenRouter key by the owner; the app only handles the refusal gracefully (§8 step 11).

## 12. Accounts, sessions, admin

- Email + password (argon2). Statuses: `pending` (default after registration), `approved`, `rejected`, `suspended`. First admin created via CLI.
- Pending users can log in and set up profile/searches; their Jobs page shows "waiting for approval". Runs ignore non-approved users entirely (their titles aren't matched, so nothing is classified for them). Rejected/suspended users see a short notice and nothing else.
- **Sessions:** httpOnly cookie referencing a `sessions` row; idle expiry `SESSION_IDLE_MINUTES` (default 30). The UI calls `POST /api/session/extend` once on mount and every 60 s. The server only writes when the new expiry moves meaningfully (> a few minutes) and updates `users.last_active_at` in the same write — no per-minute writes per user.
- **Admin → Users:** pending first, Approve/Reject; status, registered, last active ("Online now"/relative), title/location counts; Make admin, Suspend, Delete; view a user's variants read-only + Regenerate.
- **Admin → Runs:** Run now; next run, interval, 30-day spend, jobs stored; run list (started, trigger, status, duration, fetched, classified, new for users, tokens, cost); expandable funnel (fetched → unchanged → new/changed → title match → gate → classified/dup reused → new rows) and per-source breakdown (fetched, new/changed, matched, errors, time); failure/partial reasons.

## 13. User interface

**Theme: Sage.** Reference mockups: `.superpowers/brainstorm/*/content/themes-2.html` (option G), `settings-v2.html`, `settings-admin.html`.

| Token | Value |
|---|---|
| Background | `#f4f6f1` |
| Surface | `#ffffff` |
| Border / row border | `#dfe5d8` / `#e8ece3` |
| Text / muted | `#1d2a1f` / `#6d7b6c` |
| Accent | `#4d7c55` |
| Relocation badge | bg `#e3eedc`, text `#3d6a45` |
| Remote badge | bg `#e1ecf2`, text `#376178` |
| Unspecified / pending | bg `#f3ead8`, text `#86662a` |
| Error | bg `#f6e3df`, text `#9a3d2c` |
| Radius | 12 px controls, 16 px cards; pill chips |
| Font | DM Sans (JetBrains Mono for numbers in admin) |

Light mode only.

**Pages**
- **Login / Register.**
- **Jobs.** Filter bar: All / Relocation / Remote; Min YoE quick-adjust; Hide viewed; small "Updated 9h ago" text (no run report).
  Columns: Posted (relative; faded "~" when approximate) · Title (dot when new; "+N roles") · Company · Location + badge (Relocation + visa / Relocation / Worldwide / Your region · … / Unspecified) · Requirements (chips) · YoE · Source · viewed toggle (eye).
  Newest posted first. Title click opens the posting in a new tab and marks viewed; eye toggles. Viewed rows faded; closed rows greyed with "Closed". "New" = first shown in the latest run and not yet viewed.
- **Settings.** Notice "Changes apply from the next update — in Xh. Jobs already in your list stay." Sections: Profile (citizenships, residence, timezone) · Locations (country + optional city chips) · Job titles (titles only; hint to add more titles for more coverage) · Filters (min YoE stepper). Autosave.
- **Admin** (admins only): Users, Runs (§12).
- **About:** source attributions.

## 14. Data model

```sql
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

-- ─── Users ──────────────────────────────────────────────────────────
CREATE TABLE users (
  id                 INTEGER PRIMARY KEY,
  email              TEXT    NOT NULL UNIQUE COLLATE NOCASE,
  password_hash      TEXT    NOT NULL,
  is_admin           INTEGER NOT NULL DEFAULT 0,
  status             TEXT    NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'approved', 'rejected', 'suspended')),
  approved_at        TEXT,
  last_active_at     TEXT,
  residence_country  TEXT,                       -- ISO-2
  timezone           TEXT,                       -- IANA
  min_yoe            INTEGER CHECK (min_yoe IS NULL OR min_yoe >= 0),
  created_at         TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE sessions (
  id          TEXT    PRIMARY KEY,                -- SHA-256 of cookie token
  user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at  TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  expires_at  TEXT    NOT NULL
);
CREATE INDEX ix_sessions_user ON sessions(user_id);

CREATE TABLE user_citizenships (
  user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  country  TEXT    NOT NULL,
  PRIMARY KEY (user_id, country)
);

-- ─── Searches ───────────────────────────────────────────────────────
CREATE TABLE search_locations (
  id       INTEGER PRIMARY KEY,
  user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  country  TEXT    NOT NULL,
  city     TEXT                                   -- NULL = whole country
);
CREATE UNIQUE INDEX ux_search_locations ON search_locations(user_id, country, COALESCE(city, ''));
CREATE INDEX ix_search_locations_country ON search_locations(country);

CREATE TABLE search_titles (
  id          INTEGER PRIMARY KEY,
  user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title       TEXT    NOT NULL,
  created_at  TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE title_chips (                        -- hidden variants
  id               INTEGER PRIMARY KEY,
  title_id         INTEGER NOT NULL REFERENCES search_titles(id) ON DELETE CASCADE,
  chip             TEXT    NOT NULL,
  chip_normalized  TEXT    NOT NULL,
  origin           TEXT    NOT NULL CHECK (origin IN ('llm', 'builtin')),
  UNIQUE (title_id, chip_normalized)
);

CREATE TABLE title_word_counts (                  -- rarity for index anchors; variant words only
  word   TEXT    PRIMARY KEY,
  count  INTEGER NOT NULL
) WITHOUT ROWID;

-- ─── Sources ────────────────────────────────────────────────────────
CREATE TABLE ats_boards (
  id                    INTEGER PRIMARY KEY,
  ats                   TEXT    NOT NULL CHECK (ats IN ('greenhouse', 'ashby', 'lever')),
  slug                  TEXT    NOT NULL,
  host                  TEXT    NOT NULL DEFAULT 'global' CHECK (host IN ('global', 'eu')),
  origin                TEXT    NOT NULL CHECK (origin IN ('dataset', 'manual')),
  active                INTEGER NOT NULL DEFAULT 1,
  last_fetched_at       TEXT,
  consecutive_failures  INTEGER NOT NULL DEFAULT 0,
  UNIQUE (ats, slug)
);

-- ─── Jobs (shared; includes classification) ─────────────────────────
CREATE TABLE jobs (
  id                      INTEGER PRIMARY KEY,
  source                  TEXT    NOT NULL,
  source_job_id           TEXT    NOT NULL,
  ats_board_id            INTEGER REFERENCES ats_boards(id) ON DELETE SET NULL,  -- NULL for non-ATS
  url                     TEXT    NOT NULL,
  title_raw               TEXT    NOT NULL,
  company_raw             TEXT,
  location_raw            TEXT,
  description_z           BLOB    NOT NULL,       -- zlib-compressed plain text
  content_hash            TEXT    NOT NULL,
  source_remote_flag      INTEGER,
  source_tags             TEXT    NOT NULL DEFAULT '[]',
  posted_at               TEXT,
  posted_at_approx        INTEGER NOT NULL DEFAULT 0,
  first_seen_at           TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_seen_at            TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  closed_at               TEXT,
  dedup_key               TEXT,
  duplicate_of            INTEGER REFERENCES jobs(id) ON DELETE SET NULL,
  gate_status             TEXT    NOT NULL DEFAULT 'pending'
                          CHECK (gate_status IN ('pending', 'passed', 'failed')),
  gate_paths              TEXT    NOT NULL DEFAULT '[]',
  cls_status              TEXT    NOT NULL DEFAULT 'pending'
                          CHECK (cls_status IN ('pending', 'done', 'failed', 'skipped')),
  cls_attempts            INTEGER NOT NULL DEFAULT 0,
  cls_error               TEXT,
  cls_content_hash        TEXT,
  classified_at           TEXT,
  relocation_support      INTEGER,
  visa_sponsorship        TEXT CHECK (visa_sponsorship IN ('yes', 'no', 'not_mentioned')),
  work_auth_requirements  TEXT,
  work_mode               TEXT CHECK (work_mode IN ('onsite', 'hybrid', 'remote')),
  employment_type         TEXT,
  remote_scope_type       TEXT CHECK (remote_scope_type IN
                            ('worldwide', 'countries', 'regions', 'timezones', 'unspecified')),
  remote_scope_values     TEXT,
  locations               TEXT,
  titles                  TEXT,
  company                 TEXT,
  requirements            TEXT,
  yoe_min                 INTEGER,
  yoe_max                 INTEGER,
  evidence                TEXT,
  UNIQUE (source, source_job_id)
);
CREATE INDEX ix_jobs_age     ON jobs(COALESCE(posted_at, first_seen_at));
CREATE INDEX ix_jobs_board   ON jobs(ats_board_id, last_seen_at);
CREATE INDEX ix_jobs_dedup   ON jobs(dedup_key);
CREATE INDEX ix_jobs_pending ON jobs(cls_status) WHERE cls_status = 'pending';

CREATE TABLE purged_jobs (
  source         TEXT NOT NULL,
  source_job_id  TEXT NOT NULL,
  purged_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (source, source_job_id)
) WITHOUT ROWID;

-- ─── Runs & per-user results ────────────────────────────────────────
CREATE TABLE runs (
  id               INTEGER PRIMARY KEY,
  trigger          TEXT    NOT NULL CHECK (trigger IN ('scheduled', 'manual')),
  status           TEXT    NOT NULL DEFAULT 'queued'
                   CHECK (status IN ('queued', 'running', 'ok', 'partial', 'failed')),
  queued_at        TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  started_at       TEXT,
  finished_at      TEXT,
  heartbeat_at     TEXT,
  jobs_fetched     INTEGER NOT NULL DEFAULT 0,
  jobs_classified  INTEGER NOT NULL DEFAULT 0,
  tokens_in        INTEGER NOT NULL DEFAULT 0,
  tokens_out       INTEGER NOT NULL DEFAULT 0,
  cost_usd         REAL    NOT NULL DEFAULT 0,
  details          TEXT,                          -- JSON: funnel + per-source breakdown
  error_summary    TEXT
);

CREATE TABLE user_jobs (                          -- permanent log until purge
  user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  job_id          INTEGER NOT NULL REFERENCES jobs(id)  ON DELETE CASCADE,
  match_kind      TEXT    NOT NULL CHECK (match_kind IN ('relocation', 'remote')),
  remote_label    TEXT    CHECK (remote_label IN ('worldwide', 'your_region', 'unspecified')),
  run_id          INTEGER REFERENCES runs(id) ON DELETE SET NULL,
  first_shown_at  TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  viewed_at       TEXT,
  PRIMARY KEY (user_id, job_id)
) WITHOUT ROWID;
CREATE INDEX ix_user_jobs_run ON user_jobs(run_id, user_id);
```

Column notes: `first_seen_at` = approximate posting date fallback and purge clock for undated jobs; `last_seen_at` + `ats_board_id` = closure detection (§8.1); `closed_at` = grey "Closed" in permanent logs; `duplicate_of` = cross-source dedup (§10.2).

## 15. Scalability

**Built in from v1** (keeps cost proportional to distinct jobs, not users):
1. Fetch once for everyone; Himalayas one query per distinct title.
2. Indexed title matching (§9.4) and country-indexed location matching.
3. Gate, dedup and classification once per job, reused by all matching users.
4. Eligibility computed only for users who matched a job.
5. Incremental processing: batch identity/hash lookups, unchanged jobs skip everything, bulk writes in short transactions, streaming per board.
6. Bounded storage: only matched jobs stored, compressed descriptions, 90-day purge.

**Remaining challenges**
1. LLM cost grows with the variety of users' fields/locations (all on the owner's key; mitigated by OpenRouter key limit and admin approval).
2. Fetch volume from one IP (~9k boards per run, more with Tier 2): rate limits/blocking; shared Himalayas quota.
3. Freshness: 48 h interval; more frequent runs amplify (2).
4. Run length grows with sources and backlog; sets a floor on interval.
5. Matching quality outside tech/English (variants, gate dictionary).

**SQLite limits and path forward.** One writer for the whole DB (crawler batches and user clicks queue behind each other); single machine (no second app server, no network filesystem); no automatic failover; fewer features (no `SKIP LOCKED` queues, weaker JSON indexing, limited `ALTER TABLE`); async driver gives little parallelism. Fine for the owner's group and likely a few hundred users. Move to Postgres (+ arq/Procrastinate worker queue) when a second server, zero-downtime, or parallel crawl workers are needed.

## 16. Technical stack (builder may refine)

- Python 3.12+, FastAPI, SQLAlchemy 2.x async + aiosqlite, Alembic.
- httpx async client; selectolax/BeautifulSoup for HTML → text.
- argon2 password hashing; httpOnly session cookie.
- Preact + TypeScript + Vite; plain CSS with Sage tokens; built assets served by FastAPI.
- Admin CLI: create admin, reset password, import ATS dataset, add board slugs.
- Docker Compose (`web`, `worker`), SQLite on a volume; HTTPS via the owner's reverse proxy.
- pytest with recorded source fixtures; heavy unit tests for normalization, matcher/index, gate, dedup, eligibility, closure, scheduler loop.

## 17. Left to the builder

- Exact indexes beyond those listed, migrations.
- Concurrency limits, timeouts, retry/backoff per source.
- Final keyword dictionary, filler-word list, generic-word list, synonym groups (within the rules above).
- LLM prompts (within §11's contract) and the model benchmark harness.
- Jobs table pagination/virtualization.
- Company/location normalization for `dedup_key` (must stay strict).
- Country → continent/timezone reference data.
- Threshold for deactivating ATS boards (consecutive failures).
