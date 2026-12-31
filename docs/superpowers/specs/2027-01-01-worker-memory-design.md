# Worker memory — Design

Date: 2027-01-01 · Status: approved by owner in conversation (fixes 1–4) · Target: a 1 GB VPS shared with other containers

## Why (measured, no paid calls)
A full pipeline run with a fake LLM against a copy of the live DB (2026-12-31):
- Baseline after imports and indexes: ~80 MB. Peak 695 MB in the first minute of fetching; ~490 MB held for the rest
  of the run and while idle between runs. `MALLOC_ARENA_MAX=2` made no difference (peak 721 MB).
- memray at the peak: 651 MB live, of which 318 MB raw response bodies (`httpx` `aread`) and 259 MB parsed JSON
  (`json.loads`). Greenhouse `?content=true` returns every job with full HTML: Anduril 47 MB, SpaceX 43 MB decoded
  (2.8 / 3.4 MB without content). One such board costs ~210 MB to read and parse.
- Finished `httpx.Response` objects sit in reference cycles: up to 3 big ones were alive at once until
  `gc.collect()`. After collection RSS stayed ~200 MB (CPython/glibc keep the peak).

## 1. Release each board before the next
After a board's batch is built, nothing may still reference its response or parsed body. Close the response, drop
references, and run `gc.collect()` after any board whose body exceeded 5 MB (cheap relative to fetching it). Applies to
every board source through the shared layer; no adapter changes.

## 2. Greenhouse: list first, descriptions only for matching jobs
- Greenhouse fetches `/v1/boards/{slug}/jobs` (no `content`) and returns `RawJob`s with `description=None`
  ("deferred") plus a listing fingerprint (`listing_hash`: hash of title, location, updated_at, first_published,
  absolute_url).
- Optional source capability (contract in `sources/base.py`): `async describe(ctx, job) -> str | None`, fetching
  `/v1/boards/{slug}/jobs/{id}` and returning the plain-text description (same `html_to_text(html.unescape(...))`).
- Pipeline (`_store_batch`), for deferred jobs only:
  - Title matching runs first (titles are in the list). Jobs no approved user wants: known → touched (kept open), as
    today for unchanged/unwanted; unknown → ignored. No description is fetched.
  - Wanted and known with the same stored `listing_hash` → unchanged (touch, `_refresh_known` path); no request.
  - Wanted and new, or known with a different/absent `listing_hash` → `describe`, then the existing flow (full
    `content_hash` comparison, upsert, candidate). A failed `describe` (non-200, timeout, error): known → touched,
    unknown → skipped this run (retried next run). Counted per source as `describe_errors`; requests go through the
    same paced client.
- Migration 0003 adds nullable `jobs.listing_hash`, written for deferred jobs only when the stored content is known
  to match that listing: on upsert after a `describe`, and on the touch of a described job found unchanged. Touches
  without a describe (unwanted, failed describe, changed but outside the lookback) keep the old value, so a stale
  snapshot is still detected once someone wants the job. Unwanted known jobs count as `unchanged` in the funnel.
  Full listings (other sources) leave it NULL. Existing rows have none, so the first run after deploy describes
  every wanted Greenhouse job once (~3,000 requests at the 0.5 s Greenhouse pacing ≈ 25 min); later runs only
  new/changed wanted jobs.
- Closure is unchanged: it depends on the list being complete, not on descriptions.
- Other sources keep returning full descriptions and never see `describe`.

## 3. Stream-parse board responses
- A shared `stream_board(...)` replaces `parse_board` for board sources: the response is read in chunks
  (`httpx` streaming under the same pacing/retry/limit rules) and parsed incrementally with `ijson` (C backend), so
  one job item at a time is materialised, converted to `RawJob` and dropped. The raw body and the full parsed tree
  never exist in memory.
- Adapters declare where the job array lives (an ijson prefix such as `"jobs.item"`) instead of an `extract`
  function. Same per-item error tolerance and `complete` semantics as `board_batch`: an unparseable item makes the
  batch incomplete; a malformed document (bad JSON, missing array) gives an incomplete batch with an error.
- Used by Greenhouse (list), Ashby and Lever. Himalayas, Arbeitnow, HN and WWR are small paginated feeds and stay as
  they are.

## 4. One child process per run
- The worker's scheduler loop stays in the parent. Each run executes in a fresh child process (`multiprocessing`,
  spawn context) that builds its own engine, HTTP clients, LLM client and sources, runs `execute_run`, and exits.
  All run memory returns to the OS when it exits; the parent idles at its import baseline.
- The parent waits for the child. Exit code ≠ 0 or death by signal (e.g. the kernel OOM killer) → the parent marks the
  run failed with a clear error (`run process exited with code N` / `killed by signal N`) unless the child already
  wrote a final status. Heartbeats are written by the child; the existing stale-heartbeat recovery remains the
  safety net. SIGTERM/SIGINT to the parent is forwarded to the child, which stops like today.
- Tests may run the run in-process (injectable runner) so the suite stays fast and network-free; one test covers the
  real child process with a trivial fake run.

## Verification
Re-run the fake-LLM memory harness (full run) on a fresh DB copy after the changes; target peak ≤ ~150–200 MB and
idle parent ≤ ~80 MB. Also report run duration and the number of describe requests.

## Out of scope
`describe` for Lever/Ashby; trimming descriptions (rejected by owner).
