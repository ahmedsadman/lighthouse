# Company boards: automatic list + discovery — Design

Date: 2026-12-29 · Status: approved by owner in conversation · Extends spec `2026-12-28-lighthouse-design.md` §5

## Why
Greenhouse, Ashby and Lever only expose per-company boards, so Lighthouse needs a list of company slugs. Today an admin must run `import-ats` by hand, and the open dataset (storesignalhq/ats-job-boards, "Verified on 2026-12-05", 31,685 boards with ≥1 open job that day) makes no promise of future updates. The app must (a) load the list itself, (b) not depend on the dataset staying fresh, and (c) show the owner how healthy the list is.

## Behavior
1. **Automatic dataset import.** At the start of each run (before fetching), the worker downloads `ATS_DATASET_URL` if there are no dataset boards yet, or if the last check is older than `ATS_DATASET_REFRESH_DAYS` (default 30). Merge rules: insert new (ats, slug) pairs only; never delete; never modify `manual` or `discovered` rows; never reactivate a deactivated board. The content hash of the downloaded file is stored; "dataset last changed" is the last time that hash differed. An empty `ATS_DATASET_URL` disables this. A failed download (network, non-200, unparseable) never fails the run: it is logged and recorded in the run's `details.boards.dataset_error`; the existing list is kept.
2. **Discovery from other sources.** For every job fetched from non-ATS sources (Himalayas, Arbeitnow, HN, WWR), scan its URL and description for company-board links and add unknown boards with `origin='discovered'`:
   - Greenhouse: `boards.greenhouse.io/<slug>`, `job-boards.greenhouse.io/<slug>`, `boards-api.greenhouse.io/v1/boards/<slug>`, and embed links `…greenhouse.io/embed/job_app?for=<slug>` (skip path segments like `embed`).
   - Ashby: `jobs.ashbyhq.com/<slug>`.
   - Lever: `jobs.lever.co/<slug>` (host global), `jobs.eu.lever.co/<slug>` (host eu).
   Slugs are lowercased and must match `^[a-z0-9][a-z0-9._-]{0,99}$`. Discovered boards are fetched from the next run on. Dead ones are switched off by the existing 404/410 rule.
3. **Visibility.** `GET /api/admin/stats` gains `boards: {active, total, by_origin: {dataset, manual, discovered}, dataset_checked_at, dataset_changed_at, dataset_stale}` where `dataset_stale` = no observed change for > 90 days (or never imported while a URL is set). Admin → Runs shows a "Company boards" stat card ("9,412 active · 452 discovered · dataset changed Dec 5") with an amber note when stale. Each run's `details.boards` records `{dataset: "imported N new" | "unchanged" | "skipped (fresh)" | "disabled" | "error", dataset_error?, discovered: N}`, shown in the run's expanded row.
4. **Arbeitnow politeness.** ~1 s pause between page requests; on HTTP 429 honor `Retry-After` (capped at 30 s, default 5 s) and retry up to 3 times per page; after that, return an error batch that keeps the jobs fetched so far (existing behavior).
5. **Config/docs.** New env vars `ATS_DATASET_URL` (default `https://raw.githubusercontent.com/storesignalhq/ats-job-boards/main/boards.csv`) and `ATS_DATASET_REFRESH_DAYS` (default 30) in config, `.env.example` and README. README: the import step becomes optional ("happens automatically; `import-ats` forces a refresh"), and explains discovery and the dataset's lack of an update guarantee. CLI `import-ats` and `add-board` stay.

## Data model (new migration 0002 — 0001 is already applied on the owner's running DB, so do not edit 0001)
- `ats_boards.origin` CHECK gains `'discovered'` (SQLite: batch_alter_table recreate).
- New table `app_state(key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at <UTCDateTime> NOT NULL)` for `ats_dataset_checked_at`, `ats_dataset_changed_at`, `ats_dataset_hash`.

## Approaches considered
- Keep manual import (status quo): rejected — easy to forget; best sources silently missing.
- Bundle the CSV in the image: rejected — frozen at build time, bloats the image, still stale.
- Dataset + discovery (chosen): dataset is a head start; discovery keeps the list growing with companies actually hiring for users' roles, independent of the dataset's upkeep.

## Out of scope
Crawling the web for boards; other ATS vendors (Tier 2).
