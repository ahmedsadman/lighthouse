# Cheaper classification and location-aware filtering — Plan

Spec: `docs/superpowers/specs/2026-12-29-cost-and-location-design.md` (section numbers below refer to it).
Branch: `feat/lighthouse-v1`. Baseline: 602 backend tests (`uv run pytest -q`), 77 frontend tests
(`cd frontend && npx vitest run`, `npx tsc --noEmit`; Node is at `~/.nvm/versions/node/v26.14.0/bin`).

Rules for every task: TDD (failing test first), tests never read `.env` or touch the network, never `git add -f`,
commit messages without any co-author/AI attribution lines, conventional commit prefixes as in `git log`.

## Task 1 — Model routing and token breakdown (§1, §2)
Files: `src/lighthouse/config.py`, `src/lighthouse/pipeline/llm.py`, `src/lighthouse/pipeline/run_stages.py`
(RunContext), `src/lighthouse/pipeline/run.py` (details.llm), `src/lighthouse/worker.py` or wherever
`LLMClient` is built, `scripts/benchmark_models.py`, `frontend/src/pages/AdminRuns.tsx`, tests.
- Settings: model default, `openrouter_reasoning` (validated), `openrouter_provider_sort` (validated).
- `LLMClient(api_key, model, http, *, reasoning="off", provider_sort="price")` builds the extra payload keys.
- `LLMUsage` new fields with defaults; `_usage` parses them defensively.
- RunContext keeps `llm_calls`, `tokens_reasoning`, `tokens_cached`, `providers` Counter; `details.llm`.
- Benchmark flags `--reasoning`, `--provider-sort`.
- AdminRuns: one "LLM:" line in the expanded row when `details.llm` exists (older runs: nothing).

## Task 2 — Compact answers and requirement tags (§3)
Files: `src/lighthouse/pipeline/llm.py`, `src/lighthouse/pipeline/run_stages.py` (`_classification_values`),
benchmark fixtures if they construct Classification, tests.

## Task 3 — GeoNames city data and `location_countries` (§4)
Files: `scripts/build_cities.py` (new), `src/lighthouse/matching/data/cities.tsv.gz` (generated, committed),
`src/lighthouse/matching/data/subdivisions.json` (new) or a Python table, `src/lighthouse/matching/geo.py`,
`tests/matching/test_geo.py`, `README.md` (attribution, how to regenerate), packaging check that data files ship
in the wheel/image (see `tests/test_packaging.py`).

## Task 4 — Location pre-filter and post-classification rule (§5, §6)
Files: `src/lighthouse/pipeline/eligibility.py`, `src/lighthouse/pipeline/run_stages.py` (`gate_candidates`),
`src/lighthouse/pipeline/gate.py` if the phrase regexes fit there, tests.

## Task 5 — Rate-limit leftovers (§7)
Files: `src/lighthouse/sources/http.py`, `src/lighthouse/pipeline/boards.py`, `src/lighthouse/sources/base.py`,
tests.

## Task 6 — Docs and config
`README.md` (model choice + benchmark table, new env vars), `.env.example`, main spec §11 note pointing to the new
spec. Owner's `.env`: set `OPENROUTER_MODEL` to the new default (done by the controller, never printed).

## Task 7 — Verification
Full test suites; code review of the batch; offline replay of the location filter against a copy of the real DB
(how many run-2 classifications it would have skipped, and that no delivered relocation row would be lost).
