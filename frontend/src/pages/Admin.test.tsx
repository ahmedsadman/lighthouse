import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { Me, MeContext } from "../me";
import { Admin } from "./Admin";

const ME: Me = { id: 1, email: "root@x.io", is_admin: true, status: "approved", residence_country: null, timezone: null, min_yoe: null, focus: "both", citizenships: [], next_run_at: null, last_updated_at: null };
const user = (o: object) => ({ id: 2, email: "u@x.io", status: "approved", is_admin: false, residence_country: "PK", created_at: "2026-12-20T00:00:00Z", last_active_at: null, online: false, title_count: 1, location_count: 1, ...o });
const BOARDS = { active: 9412, total: 9900, by_origin: { dataset: 9400, manual: 48, discovered: 452 }, dataset_checked_at: "2026-12-28T09:00:00+00:00", dataset_changed_at: "2026-12-05T09:00:00+00:00", dataset_stale: false };
const STATS = { next_run_at: null, interval_hours: 48, spend_30d_usd: 0.41, runs_30d: 15, jobs_stored: 6812, boards: BOARDS };
const run = (o: object) => ({ id: 10, trigger: "scheduled", status: "ok", queued_at: "2026-12-28T08:59:00Z", started_at: "2026-12-28T09:00:00Z", finished_at: null, duration_seconds: 862, jobs_fetched: 241388, jobs_classified: 214, tokens_in: 512000, tokens_out: 48000, cost_usd: 0.071, details: null, error_summary: null, ...o });
const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status });

interface Opts {
  users?: () => unknown[];
  runs?: () => unknown[];
  stats?: object;
  routes?: (method: string, path: string) => Response | undefined;
}
function setup(o: Opts = {}) {
  const fn = vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const custom = o.routes?.(method, path);
    if (custom) return custom;
    if (path === "/api/admin/users") return json(o.users?.() ?? []);
    if (path.startsWith("/api/admin/runs") && method === "GET") return json(o.runs?.() ?? []);
    if (path === "/api/admin/stats") return json(o.stats ?? STATS);
    return new Response(null, { status: 204 });
  });
  vi.stubGlobal("fetch", fn);
  render(
    <MeContext.Provider value={{ me: ME, refresh: async () => {}, logout: async () => {} }}>
      <Admin />
    </MeContext.Provider>,
  );
  return fn;
}

beforeEach(() => window.history.replaceState(null, "", "/admin"));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

test("approve moves user out of pending", async () => {
  let approved = false;
  const fn = setup({
    users: () => [user({ id: 2, email: "new@x.io", status: approved ? "approved" : "pending" })],
    routes: (m, p) => {
      if (m === "POST" && p === "/api/admin/users/2/approve") {
        approved = true;
        return new Response(null, { status: 204 });
      }
    },
  });
  expect(await screen.findByText("1 pending")).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
  await waitFor(() => expect(screen.queryByText("1 pending")).toBeNull());
  expect(screen.getByText("Approved")).toBeInTheDocument();
  expect(fn).toHaveBeenCalledWith("/api/admin/users/2/approve", expect.objectContaining({ method: "POST" }));
});

test("own row shows no actions and delete asks for confirmation", async () => {
  vi.spyOn(window, "confirm").mockReturnValue(false);
  const fn = setup({ users: () => [user({ id: 1, email: "root@x.io", is_admin: true }), user({ id: 3, email: "bad@x.io", status: "rejected" })] });
  await screen.findByText("bad@x.io");
  expect(screen.queryByRole("button", { name: "Suspend" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Delete" }));
  expect(window.confirm).toHaveBeenCalled();
  expect(fn).not.toHaveBeenCalledWith("/api/admin/users/3", expect.anything());
});

test("variants drawer lists chips and regenerate posts", async () => {
  const fn = setup({
    users: () => [user({ id: 2 })],
    routes: (m, p) => (p === "/api/admin/users/2/variants" ? json([{ title_id: 9, title: "Data Engineer", chips: [{ chip: "ETL Developer", origin: "llm" }, { chip: "Data Engineer", origin: "builtin" }] }]) : undefined),
  });
  fireEvent.click(await screen.findByRole("button", { name: "Variants" }));
  expect(await screen.findByText("ETL Developer")).toHaveClass("llm");
  expect(screen.getByText("Variants will be regenerated on the next run.")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Regenerate Data Engineer" }));
  await waitFor(() => expect(fn).toHaveBeenCalledWith("/api/admin/titles/9/regenerate", expect.objectContaining({ method: "POST" })));
});

async function openRuns() {
  fireEvent.click(await screen.findByRole("tab", { name: /Runs/ }));
}

test("tab is kept in the URL hash", async () => {
  setup();
  await openRuns();
  expect(window.location.hash).toBe("#runs");
});

test("run now disabled while running (409 shows Run in progress)", async () => {
  const fn = setup({
    runs: () => [run({ id: 1 })],
    routes: (m) => (m === "POST" ? json({ detail: "A run is already queued or running" }, 409) : undefined),
  });
  await openRuns();
  const btn = await screen.findByRole("button", { name: /Run now/ });
  fireEvent.click(btn);
  const busy = await screen.findByRole("button", { name: "Run in progress" });
  expect(busy).toBeDisabled();
  expect(fn).toHaveBeenCalledWith("/api/admin/runs", expect.objectContaining({ method: "POST" }));
});

test("run now is disabled when a listed run is running, and polls every 10s until it finishes", async () => {
  const timers: { cb: () => void; cleared: boolean }[] = [];
  const realSet = globalThis.setInterval;
  const realClear = globalThis.clearInterval;
  vi.spyOn(globalThis, "setInterval").mockImplementation(((cb: () => void, ms: number) => {
    if (ms !== 10_000) return realSet(cb, ms);
    timers.push({ cb, cleared: false });
    return -timers.length; // negative ids mark our fake timers
  }) as any);
  vi.spyOn(globalThis, "clearInterval").mockImplementation(((id: number) => {
    if (id < 0) timers[-id - 1].cleared = true;
    else realClear(id);
  }) as any);
  let status = "running";
  const fn = setup({ runs: () => [run({ id: 1, status, started_at: null })] });
  await openRuns();
  expect(await screen.findByRole("button", { name: "Run in progress" })).toBeDisabled();
  expect(screen.getByText("Queued", { selector: "td" })).toBeInTheDocument();
  await waitFor(() => expect(timers.some((t) => !t.cleared)).toBe(true));
  const poll = timers[0];
  const calls = () => fn.mock.calls.filter(([p]) => String(p).startsWith("/api/admin/runs")).length;
  const before = calls();
  status = "ok";
  poll.cb();
  await waitFor(() => expect(calls()).toBe(before + 1));
  expect(await screen.findByRole("button", { name: /Run now/ })).toBeEnabled();
  await waitFor(() => expect(poll.cleared).toBe(true));
});

test("expanding run shows funnel numbers from details", async () => {
  setup({
    runs: () => [run({ details: { funnel: { fetched: 241388, new_user_rows: 57, classified: 214 }, sources: { greenhouse: { fetched: 162904, new_or_changed: 1121, matched: 402, errors: 38, seconds: 490 } } } })],
  });
  await openRuns();
  expect(await screen.findByText("512k / 48k")).toBeInTheDocument();
  expect(screen.getByText("$0.071")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Expand run 10" }));
  const d = within(document.querySelector("tr.detail") as HTMLElement);
  expect(d.getByText("241,388")).toBeInTheDocument();
  expect(d.getByText("57")).toBeInTheDocument();
  expect(d.getByText("greenhouse")).toBeInTheDocument();
  expect(d.getByText("162,904")).toBeInTheDocument();
});

test("per-source table shows rate-limited board counts", async () => {
  setup({
    runs: () => [
      run({
        details: {
          sources: {
            greenhouse: { fetched: 900, new_or_changed: 10, matched: 2, errors: 3420, rate_limited: 3413, seconds: 4000 },
            wwr: { fetched: 50, new_or_changed: 1, matched: 0, errors: 0, rate_limited: 0, seconds: 3 },
          },
        },
      }),
    ],
  });
  await openRuns();
  fireEvent.click(await screen.findByRole("button", { name: "Expand run 10" }));
  const table = within(document.querySelector("tr.detail table.mini") as HTMLElement);
  expect(table.getByRole("columnheader", { name: "Rate-limited" })).toBeInTheDocument();
  const gh = within(table.getByText("greenhouse").closest("tr") as HTMLElement);
  expect(gh.getByText("3,413")).toBeInTheDocument();
  const wwr = within(table.getByText("wwr").closest("tr") as HTMLElement);
  expect(wwr.getAllByText("—").length).toBe(3); // no errors, no rate limits, no on-demand descriptions
});

test("per-source table shows on-demand description counts", async () => {
  setup({
    runs: () => [
      run({
        details: {
          sources: {
            greenhouse: { fetched: 900, new_or_changed: 10, matched: 2, errors: 0, rate_limited: 0, seconds: 40, described: 1234, describe_errors: 5 },
            ashby: { fetched: 90, new_or_changed: 1, matched: 0, errors: 0, rate_limited: 0, seconds: 3, described: 7, describe_errors: 0 },
          },
        },
      }),
    ],
  });
  await openRuns();
  fireEvent.click(await screen.findByRole("button", { name: "Expand run 10" }));
  const table = within(document.querySelector("tr.detail table.mini") as HTMLElement);
  expect(table.getByRole("columnheader", { name: "Described" })).toBeInTheDocument();
  const gh = within(table.getByText("greenhouse").closest("tr") as HTMLElement);
  expect(gh.getByText("1,234 (5 failed)")).toBeInTheDocument();
  const ashby = within(table.getByText("ashby").closest("tr") as HTMLElement);
  expect(ashby.getByText("7")).toBeInTheDocument();
});

test("company boards card shows active, discovered and the dataset change date", async () => {
  setup();
  await openRuns();
  const card = within((await screen.findByText("Company boards")).closest(".stat") as HTMLElement);
  expect(await card.findByText("9,412 active")).toBeInTheDocument();
  expect(card.getByText("452 discovered · dataset changed Dec 5")).toBeInTheDocument();
  expect(card.queryByRole("note")).toBeNull();
});

test("company boards card warns when the dataset has not changed for 90+ days", async () => {
  setup({ stats: { ...STATS, boards: { ...BOARDS, dataset_stale: true, dataset_changed_at: "2026-09-01T00:00:00+00:00" } } });
  await openRuns();
  const card = within((await screen.findByText("Company boards")).closest(".stat") as HTMLElement);
  expect(await card.findByText("452 discovered · dataset changed Sep 1")).toBeInTheDocument();
  expect(card.getByRole("note")).toHaveTextContent(/no change in 90\+ days/);
  expect(card.getByRole("note")).toHaveClass("amber");
});

test("company boards card warns when the dataset was never imported", async () => {
  setup({ stats: { ...STATS, boards: { ...BOARDS, dataset_stale: true, dataset_changed_at: null, active: 0, by_origin: { dataset: 0, manual: 0, discovered: 0 } } } });
  await openRuns();
  const card = within((await screen.findByText("Company boards")).closest(".stat") as HTMLElement);
  expect(await card.findByText("0 active")).toBeInTheDocument();
  expect(card.getByText("0 discovered · dataset not imported yet")).toBeInTheDocument();
  expect(card.getByRole("note")).toHaveTextContent(/not imported yet/);
});

test("stats without boards (older server) leave the card empty", async () => {
  const { boards: _omit, ...old } = STATS;
  setup({ stats: old });
  await openRuns();
  await waitFor(() => expect(screen.getByText("6,812")).toBeInTheDocument()); // stats loaded
  const card = within(screen.getByText("Company boards").closest(".stat") as HTMLElement);
  expect(card.getByText("—")).toBeInTheDocument();
});

test("expanded run shows the company boards outcome", async () => {
  setup({
    runs: () => [
      run({ id: 10, details: { funnel: { fetched: 5 }, boards: { dataset: "imported 12 new", discovered: 3 } } }),
      run({ id: 11, details: { boards: { dataset: "error", dataset_error: "HTTP 503", discovered: 0 } } }),
    ],
  });
  await openRuns();
  fireEvent.click(await screen.findByRole("button", { name: "Expand run 10" }));
  fireEvent.click(screen.getByRole("button", { name: "Expand run 11" }));
  const [ok, failed] = Array.from(document.querySelectorAll("tr.detail")).map((el) => within(el as HTMLElement));
  expect(ok.getByText("Company boards:")).toBeInTheDocument();
  expect(ok.getByText(/dataset imported 12 new · 3 discovered/)).toBeInTheDocument();
  expect(failed.getByText(/dataset error: HTTP 503 · 0 discovered/)).toBeInTheDocument();
});

test("expanded run shows the LLM breakdown; older runs without it show nothing extra", async () => {
  setup({
    runs: () => [
      run({ id: 10, details: { funnel: { fetched: 5 }, llm: { calls: 1203, tokens_reasoning: 0, tokens_cached: 0, providers: { PrimaLabs: 13, Baidu: 1190 } } } }),
      run({ id: 11, details: { funnel: { fetched: 5 } } }),
      run({ id: 12, details: { llm: { calls: 0, tokens_reasoning: 0, tokens_cached: 0, providers: {} } } }),
    ],
  });
  await openRuns();
  fireEvent.click(await screen.findByRole("button", { name: "Expand run 10" }));
  fireEvent.click(screen.getByRole("button", { name: "Expand run 11" }));
  fireEvent.click(screen.getByRole("button", { name: "Expand run 12" }));
  const [withLlm, old, none] = Array.from(document.querySelectorAll("tr.detail")) as HTMLElement[];
  expect(within(withLlm).getByText("LLM:").closest("p")).toHaveTextContent(
    "LLM: 1,203 calls · 0 reasoning · 0 cached tokens · Baidu 1,190, PrimaLabs 13",
  );
  expect(within(old).queryByText("LLM:")).toBeNull();
  expect(within(none).getByText("LLM:").closest("p")).toHaveTextContent(/^LLM: 0 calls · 0 reasoning · 0 cached tokens$/);
  expect(within(none).queryByText("No details recorded for this run.")).toBeNull();
});

test("run without details expands gracefully", async () => {
  setup({ runs: () => [run({ details: null })] });
  await openRuns();
  fireEvent.click(await screen.findByRole("button", { name: "Expand run 10" }));
  expect(screen.getByText("No details recorded for this run.")).toBeInTheDocument();
});

test("partial run shows error_summary", async () => {
  setup({ runs: () => [run({ status: "partial", error_summary: "OpenRouter key limit reached" })] });
  await openRuns();
  expect(await screen.findByText(/OpenRouter key limit reached/)).toHaveClass("err");
  expect(screen.getByText("Partial")).toBeInTheDocument();
});

test.each([
  ["pending", "Reject", "reject", "POST", "/api/admin/users/2/reject"],
  ["approved", "Suspend", "suspend", "POST", "/api/admin/users/2/suspend"],
  ["rejected", "Delete", "delete", "DELETE", "/api/admin/users/2"],
])("%s user: %s asks for confirmation (cancel sends nothing, accept sends request)", async (status, label, _a, method, path) => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  const fn = setup({ users: () => [user({ id: 2, status })] });
  const btn = await screen.findByRole("button", { name: label });
  fireEvent.click(btn);
  expect(confirm).toHaveBeenCalledTimes(1);
  expect(fn).not.toHaveBeenCalledWith(path, expect.objectContaining({ method }));
  confirm.mockReturnValue(true);
  fireEvent.click(btn);
  await waitFor(() => expect(fn).toHaveBeenCalledWith(path, expect.objectContaining({ method })));
});

test("a failed user action shows the error", async () => {
  setup({
    users: () => [user({ id: 2, status: "pending" })],
    routes: (m) => (m === "POST" ? json({ detail: "boom" }, 500) : undefined),
  });
  fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("boom");
});

test("variants load failure shows an error", async () => {
  setup({ users: () => [user({ id: 2 })], routes: (_m, p) => (p === "/api/admin/users/2/variants" ? json({}, 500) : undefined) });
  fireEvent.click(await screen.findByRole("button", { name: "Variants" }));
  expect(await screen.findByText("Couldn't load variants.")).toBeInTheDocument();
});

test("regenerate shows a note and survives a failed reload", async () => {
  let posted = false;
  setup({
    users: () => [user({ id: 2 })],
    routes: (m, p) => {
      if (m === "POST" && p === "/api/admin/titles/9/regenerate") {
        posted = true;
        return new Response(null, { status: 204 });
      }
      if (p === "/api/admin/users/2/variants") return posted ? json({}, 500) : json([{ title_id: 9, title: "Data Engineer", chips: [] }]);
    },
  });
  fireEvent.click(await screen.findByRole("button", { name: "Variants" }));
  fireEvent.click(await screen.findByRole("button", { name: "Regenerate Data Engineer" }));
  expect(await screen.findByText(/couldn't be refreshed/)).toBeInTheDocument();
  expect(screen.getByText("Data Engineer", { selector: "b" })).toBeInTheDocument();
});

test("registered shows a plain date", async () => {
  setup({ users: () => [user({ created_at: "2026-12-20T10:00:00Z" })] });
  expect(await screen.findByText("Dec 20, 2026")).toBeInTheDocument();
});

test("run start failure stays visible after the reload and can be dismissed", async () => {
  setup({ routes: (m) => (m === "POST" ? json({ detail: "db down" }, 500) : undefined) });
  await openRuns();
  fireEvent.click(await screen.findByRole("button", { name: /Run now/ }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("db down");
  await new Promise((r) => setTimeout(r, 50));
  expect(screen.getByRole("alert")).toHaveTextContent("db down");
  fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
  expect(screen.queryByRole("alert")).toBeNull();
});

test("admin sits in the shared page container and sets the document title", async () => {
  setup();
  await screen.findByRole("heading", { name: "Admin" });
  expect(screen.getByRole("main")).toHaveClass("page");
  expect(document.title).toBe("Admin · Lighthouse");
});

test("the top bar's pending count is refreshed when this list disagrees with it", async () => {
  vi.stubGlobal("fetch", vi.fn(async (path: string) => json(path === "/api/admin/users" ? [user({ status: "pending" })] : path === "/api/admin/stats" ? STATS : [])));
  const refresh = vi.fn(async () => {});
  render(
    <MeContext.Provider value={{ me: { ...ME, pending_approvals: 2 }, refresh, logout: async () => {} }}>
      <Admin />
    </MeContext.Provider>,
  );
  await screen.findByText("1 pending");
  await waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
});

test("no refresh when the pending counts agree", async () => {
  vi.stubGlobal("fetch", vi.fn(async (path: string) => json(path === "/api/admin/users" ? [user({ status: "pending" })] : path === "/api/admin/stats" ? STATS : [])));
  const refresh = vi.fn(async () => {});
  render(
    <MeContext.Provider value={{ me: { ...ME, pending_approvals: 1 }, refresh, logout: async () => {} }}>
      <Admin />
    </MeContext.Provider>,
  );
  await screen.findByText("1 pending");
  await new Promise((r) => setTimeout(r, 20));
  expect(refresh).not.toHaveBeenCalled();
});
