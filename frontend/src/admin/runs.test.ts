import { describe, expect, test } from "vitest";
import { Run, costText, funnelSteps, runHealth, runProblems, sourceName, trendRuns } from "./runs";

const run = (o: Partial<Run> = {}): Run => ({
  id: 10,
  trigger: "scheduled",
  status: "ok",
  queued_at: "2026-12-28T08:59:00Z",
  started_at: "2026-12-28T09:00:00Z",
  duration_seconds: 4740,
  jobs_fetched: 241388,
  jobs_classified: 214,
  tokens_in: 512000,
  tokens_out: 48000,
  cost_usd: 0.071,
  details: null,
  error_summary: null,
  ...o,
});
const LABELS = { greenhouse: "Greenhouse", lever: "Lever", hn: "Hacker News" };

describe("run health", () => {
  test("a clean run is OK", () => {
    expect(runHealth(run())).toEqual({ label: "OK", tone: "ok", errors: 0 });
  });
  test("fetch errors make an OK run a warning, with the count in the words", () => {
    const r = run({ details: { sources: { greenhouse: { errors: 220 }, lever: { errors: 9 }, hn: { errors: 0 } } } });
    expect(runHealth(r)).toEqual({ label: "OK · 229 fetch errors", tone: "warn", errors: 229 });
    expect(runHealth(run({ details: { sources: { lever: { errors: 1 } } } })).label).toBe("OK · 1 fetch error");
  });
  test("partial is a warning, failed is bad, queued and running are busy", () => {
    expect(runHealth(run({ status: "partial" }))).toMatchObject({ label: "Partial", tone: "warn" });
    expect(runHealth(run({ status: "failed" }))).toMatchObject({ label: "Failed", tone: "bad" });
    expect(runHealth(run({ status: "running" }))).toMatchObject({ label: "Running", tone: "busy" });
    expect(runHealth(run({ status: "queued" }))).toMatchObject({ label: "Queued", tone: "busy" });
  });
});

describe("run problems in plain words", () => {
  test("summary first, then per-source fetch and description errors, then the dataset", () => {
    const r = run({
      status: "partial",
      error_summary: "LLM stopped: key limit; 30 jobs left pending",
      details: {
        sources: {
          greenhouse: { errors: 220, rate_limited: 210, describe_errors: 5 },
          lever: { errors: 9, rate_limited: 0 },
          hn: { errors: 0 },
        },
        boards: { dataset: "error", dataset_error: "HTTP 503" },
      },
    });
    expect(runProblems(r, LABELS)).toEqual([
      "LLM stopped: key limit; 30 jobs left pending",
      "Greenhouse: 220 fetch errors, 210 still rate-limited after retries",
      "Greenhouse: 5 job descriptions couldn't be fetched",
      "Lever: 9 fetch errors",
      "Company boards dataset: HTTP 503",
    ]);
  });
  test("an OK run's summary is not repeated; a clean run has none", () => {
    expect(runProblems(run({ error_summary: "ignored" }), LABELS)).toEqual([]);
  });
});

test("source names use the shared labels and fall back to the key", () => {
  expect(sourceName("hn", LABELS)).toBe("Hacker News");
  expect(sourceName("newboard", LABELS)).toBe("newboard");
  expect(sourceName("hn", undefined)).toBe("hn");
});

test("cost reads in dollars with enough digits for small runs", () => {
  expect(costText(0.071)).toBe("$0.071");
  expect(costText(0.41)).toBe("$0.41");
  expect(costText(1.5)).toBe("$1.50");
  expect(costText(12.345)).toBe("$12.35");
  expect(costText(0)).toBe("$0.00");
  expect(costText(null)).toBe("—");
});

describe("funnel", () => {
  test("main stages in order with side counters where they apply", () => {
    const f = {
      fetched: 241388,
      unchanged: 240267,
      new_or_changed: 1121,
      title_match: 402,
      retried: 12,
      gate_passed: 230,
      classified: 214,
      dup_reused: 16,
      new_user_rows: 57,
      users_with_new: 3,
    };
    expect(funnelSteps(f)).toEqual([
      { key: "fetched", label: "fetched", value: 241388, side: null },
      { key: "new_or_changed", label: "new or changed", value: 1121, side: "240,267 unchanged, skipped" },
      { key: "title_match", label: "title match", value: 402, side: "+12 retried from earlier runs" },
      { key: "gate_passed", label: "passed keyword gate", value: 230, side: null },
      { key: "classified", label: "classified", value: 214, side: "16 duplicates reused" },
      { key: "new_user_rows", label: "new for users", value: 57, side: "for 3 users" },
    ]);
  });
  test("zero side counters are left out and missing stages skipped", () => {
    expect(funnelSteps({ fetched: 5, unchanged: 0, retried: 0, new_user_rows: 1, users_with_new: 1 })).toEqual([
      { key: "fetched", label: "fetched", value: 5, side: null },
      { key: "new_user_rows", label: "new for users", value: 1, side: "for 1 user" },
    ]);
    expect(funnelSteps(undefined)).toEqual([]);
  });
});

test("trend: finished runs, oldest first, at most n", () => {
  const runs = [
    run({ id: 5, status: "running", cost_usd: null }),
    run({ id: 4, cost_usd: 0.08, details: { funnel: { new_user_rows: 9 } } }),
    run({ id: 3, status: "failed", cost_usd: 0 }),
    run({ id: 2, status: "partial", cost_usd: 0.05 }),
    run({ id: 1, cost_usd: 0.06 }),
  ];
  expect(trendRuns(runs, 3).map((r) => [r.id, r.cost, r.newJobs])).toEqual([
    [2, 0.05, null],
    [3, 0, null],
    [4, 0.08, 9],
  ]);
});
