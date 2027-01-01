import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { Me, MeContext } from "../me";
import { Admin } from "./Admin";

const ME: Me = {
  id: 1,
  email: "root@x.io",
  is_admin: true,
  status: "approved",
  residence_country: null,
  timezone: null,
  min_yoe: null,
  focus: "both",
  citizenships: [],
  next_run_at: null,
  last_updated_at: null,
};
const user = (o: object) => ({
  id: 2,
  email: "u@x.io",
  status: "approved",
  is_admin: false,
  residence_country: "PK",
  created_at: "2026-12-20T00:00:00Z",
  last_active_at: null,
  online: false,
  title_count: 1,
  location_count: 1,
  ...o,
});
const BOARDS = {
  active: 9412,
  total: 9900,
  by_origin: { dataset: 9400, manual: 48, discovered: 452 },
  dataset_checked_at: "2026-12-28T09:00:00+00:00",
  dataset_changed_at: "2026-12-05T09:00:00+00:00",
  dataset_stale: false,
};
const LABELS = { greenhouse: "Greenhouse", ashby: "Ashby", wwr: "We Work Remotely", hn: "Hacker News" };
const STATS = {
  next_run_at: null,
  interval_hours: 48,
  spend_30d_usd: 0.41,
  runs_30d: 15,
  jobs_stored: 6812,
  boards: BOARDS,
  source_labels: LABELS,
};
const run = (o: object) => ({
  id: 10,
  trigger: "scheduled",
  status: "ok",
  queued_at: "2026-12-28T08:59:00Z",
  started_at: "2026-12-28T09:00:00Z",
  finished_at: null,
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

function media(matches: boolean) {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches, media: q, addEventListener() {}, removeEventListener() {} }));
}

const sent = (fn: ReturnType<typeof vi.fn>, path: string, method: string) =>
  fn.mock.calls.some(([p, i]) => p === path && ((i as RequestInit | undefined)?.method ?? "GET") === method);

beforeEach(() => window.history.replaceState(null, "", "/admin"));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

/* ---------- users ---------- */

test("pending users come first as a queue with Approve and Reject; approving moves them out", async () => {
  let approved = false;
  const fn = setup({
    users: () => [
      user({ id: 2, email: "new@x.io", status: approved ? "approved" : "pending" }),
      user({ id: 3, email: "old@x.io" }),
    ],
    routes: (m, p) => {
      if (m === "POST" && p === "/api/admin/users/2/approve") {
        approved = true;
        return new Response(null, { status: 204 });
      }
    },
  });
  expect(await screen.findByRole("tab", { name: /^Users\s*· 1 pending$/ })).toHaveTextContent("Users · 1 pending");
  expect(document.querySelector(".count")).toBeNull();
  const queue = within(screen.getByRole("region", { name: /Waiting for approval · 1/ }));
  expect(queue.getByText("new@x.io")).toBeInTheDocument();
  expect(queue.getByRole("button", { name: "Reject new@x.io" })).toBeVisible();
  expect(within(screen.getByRole("region", { name: /Other users · 1/ })).getByText("old@x.io")).toBeInTheDocument();
  fireEvent.click(queue.getByRole("button", { name: "Approve new@x.io" }));
  await waitFor(() => expect(screen.getByRole("tab", { name: "Users" })).toBeInTheDocument());
  expect(screen.queryByRole("region", { name: /Waiting for approval/ })).toBeNull();
  expect(screen.getAllByText("Approved")).toHaveLength(2);
  expect(sent(fn, "/api/admin/users/2/approve", "POST")).toBe(true);
});

test("countries read as names, never codes", async () => {
  setup({
    users: () => [
      user({ residence_country: "PK" }),
      user({ id: 3, email: "p@x.io", status: "pending", residence_country: "BD" }),
      user({ id: 4, email: "n@x.io", residence_country: null }),
    ],
  });
  expect(await screen.findByText(/lives in Pakistan/)).toBeInTheDocument();
  expect(screen.getByText(/lives in Bangladesh/)).toBeInTheDocument();
  expect(screen.getByText(/no country set/)).toBeInTheDocument();
  expect(screen.queryByText(/\bPK\b/)).toBeNull();
});

test("own row has no more menu", async () => {
  setup({
    users: () => [
      user({ id: 1, email: "root@x.io", is_admin: true }),
      user({ id: 3, email: "bad@x.io", status: "rejected" }),
    ],
  });
  await screen.findByText("bad@x.io");
  expect(screen.queryByRole("button", { name: "More actions for root@x.io" })).toBeNull();
  expect(screen.getByRole("button", { name: "More actions for bad@x.io" })).toBeInTheDocument();
});

test("make admin sits in the more menu and asks first", async () => {
  const fn = setup({ users: () => [user({ id: 2, email: "u@x.io" })] });
  expect(screen.queryByRole("button", { name: "Make admin" })).toBeNull();
  const more = await screen.findByRole("button", { name: "More actions for u@x.io" });
  fireEvent.click(more);
  expect(more).toHaveAttribute("aria-expanded", "true");
  const menu = within(screen.getByRole("menu"));
  expect(menu.getAllByRole("menuitem").map((b) => b.textContent)).toEqual(["Make admin", "Suspend"]);
  fireEvent.click(menu.getByRole("menuitem", { name: "Make admin" }));
  const dialog = within(screen.getByRole("dialog", { name: "Make u@x.io an admin?" }));
  expect(dialog.getByText(/start runs that spend OpenRouter credit/)).toBeInTheDocument();
  fireEvent.click(dialog.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(sent(fn, "/api/admin/users/2/make-admin", "POST")).toBe(false);
  fireEvent.click(more);
  fireEvent.click(screen.getByRole("menuitem", { name: "Make admin" }));
  fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Make admin" }));
  await waitFor(() => expect(sent(fn, "/api/admin/users/2/make-admin", "POST")).toBe(true));
});

test("the more menu works from the keyboard and Escape returns focus", async () => {
  setup({ users: () => [user({ id: 2 })] });
  const more = await screen.findByRole("button", { name: "More actions for u@x.io" });
  fireEvent.click(more);
  const items = screen.getAllByRole("menuitem");
  await waitFor(() => expect(items[0]).toHaveFocus());
  fireEvent.keyDown(items[0], { key: "ArrowDown" });
  expect(items[1]).toHaveFocus();
  fireEvent.keyDown(items[1], { key: "ArrowDown" });
  expect(items[0]).toHaveFocus();
  fireEvent.keyDown(items[0], { key: "Escape" });
  expect(screen.queryByRole("menu")).toBeNull();
  expect(more).toHaveFocus();
});

test.each([
  ["pending", null, "Reject u@x.io", "Reject", "POST", "/api/admin/users/2/reject"],
  ["approved", "Suspend", null, "Suspend", "POST", "/api/admin/users/2/suspend"],
  ["rejected", "Delete", null, "Delete", "DELETE", "/api/admin/users/2"],
])(
  "%s user: %s%s asks for confirmation (cancel sends nothing, accept sends request)",
  async (status, menuItem, button, confirmLabel, method, path) => {
    const fn = setup({ users: () => [user({ id: 2, status })] });
    const open = async () => {
      if (menuItem) {
        fireEvent.click(await screen.findByRole("button", { name: "More actions for u@x.io" }));
        fireEvent.click(screen.getByRole("menuitem", { name: menuItem }));
      } else fireEvent.click(await screen.findByRole("button", { name: button! }));
      return screen.getByRole("dialog");
    };
    fireEvent.keyDown(await open(), { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(sent(fn, path, method)).toBe(false);
    fireEvent.click(within(await open()).getByRole("button", { name: confirmLabel }));
    await waitFor(() => expect(sent(fn, path, method)).toBe(true));
    expect(screen.queryByRole("dialog")).toBeNull();
  },
);

test("a failed user action shows the error in plain words", async () => {
  setup({
    users: () => [user({ id: 2, status: "pending" })],
    routes: (m) => (m === "POST" ? json({ detail: "boom" }, 500) : undefined),
  });
  fireEvent.click(await screen.findByRole("button", { name: "Approve u@x.io" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Couldn't approve u@x.io: something went wrong on the server",
  );
});

test("variants drawer: legend, chips, and a status only after Regenerate, per title", async () => {
  const fn = setup({
    users: () => [user({ id: 2 })],
    routes: (m, p) =>
      p === "/api/admin/users/2/variants"
        ? json([
            {
              title_id: 9,
              title: "Data Engineer",
              chips: [
                { chip: "ETL Developer", origin: "llm" },
                { chip: "Data Engineer", origin: "builtin" },
              ],
            },
            { title_id: 8, title: "Analyst", chips: [] },
          ])
        : undefined,
  });
  fireEvent.click(await screen.findByRole("button", { name: "Title variants" }));
  expect((await screen.findByText("ETL Developer")).closest(".chip")).toHaveClass("llm");
  expect(screen.getByText("Built-in", { selector: ".variants-legend .chip" })).toBeInTheDocument();
  expect(screen.getByText("Generated", { selector: ".variants-legend .chip" })).toBeInTheDocument();
  expect(screen.queryByText(/next run/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Regenerate Data Engineer" }));
  await waitFor(() => expect(sent(fn, "/api/admin/titles/9/regenerate", "POST")).toBe(true));
  const row = within(screen.getByText("Data Engineer", { selector: "b" }).closest("li") as HTMLElement);
  expect(await row.findByRole("status")).toHaveTextContent("new ones are made on the next run");
  const other = within(screen.getByText("Analyst", { selector: "b" }).closest("li") as HTMLElement);
  expect(other.queryByRole("status")).toBeNull();
});

test("variants load failure shows an error", async () => {
  setup({
    users: () => [user({ id: 2 })],
    routes: (_m, p) => (p === "/api/admin/users/2/variants" ? json({}, 500) : undefined),
  });
  fireEvent.click(await screen.findByRole("button", { name: "Title variants" }));
  expect(await screen.findByText("Couldn't load variants.")).toBeInTheDocument();
});

test("regenerate survives a failed reload", async () => {
  let posted = false;
  setup({
    users: () => [user({ id: 2 })],
    routes: (m, p) => {
      if (m === "POST" && p === "/api/admin/titles/9/regenerate") {
        posted = true;
        return new Response(null, { status: 204 });
      }
      if (p === "/api/admin/users/2/variants")
        return posted ? json({}, 500) : json([{ title_id: 9, title: "Data Engineer", chips: [] }]);
    },
  });
  fireEvent.click(await screen.findByRole("button", { name: "Title variants" }));
  fireEvent.click(await screen.findByRole("button", { name: "Regenerate Data Engineer" }));
  expect(await screen.findByText(/couldn't be refreshed/)).toBeInTheDocument();
  expect(screen.getByText("Data Engineer", { selector: "b" })).toBeInTheDocument();
});

test("registered shows a plain date and last active reads in words", async () => {
  setup({
    users: () => [
      user({ created_at: "2026-12-20T10:00:00Z", last_active_at: null }),
      user({ id: 3, email: "o@x.io", online: true }),
    ],
  });
  expect(await screen.findAllByText("Dec 20, 2026")).toHaveLength(2);
  expect(screen.getByText("Never active")).toBeInTheDocument();
  // a filled dot like the other status words, not the hollow "in progress" ring
  expect(screen.getByText("Online now")).toHaveClass("st", "live");
  expect(screen.getByText("Online now")).not.toHaveClass("busy");
});

test("phone: users are stacked cards with their actions visible, no table", async () => {
  media(true);
  setup({ users: () => [user({ id: 2 }), user({ id: 3, email: "p@x.io", status: "pending" })] });
  const card = (await screen.findByText("u@x.io")).closest("li") as HTMLElement;
  expect(card).toHaveClass("user-card");
  expect(within(card).getByRole("button", { name: "Title variants" })).toBeInTheDocument();
  expect(within(card).getByRole("button", { name: "More actions for u@x.io" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Approve p@x.io" })).toBeInTheDocument();
  expect(screen.queryByRole("table")).toBeNull();
});

/* ---------- tabs ---------- */

async function openRuns() {
  fireEvent.click(await screen.findByRole("tab", { name: /Runs/ }));
}

/** The Run now button once the runs have loaded (it stays disabled until then). */
async function runNowButton() {
  const btn = await screen.findByRole("button", { name: "Run now" });
  await waitFor(() => expect(btn).toBeEnabled());
  return btn;
}

test("tabs follow the ARIA tabs pattern and keep the tab in the URL hash", async () => {
  setup();
  const users = await screen.findByRole("tab", { name: /Users/ });
  const runs = screen.getByRole("tab", { name: /Runs/ });
  expect(users).toHaveAttribute("aria-selected", "true");
  expect(users).toHaveAttribute("aria-controls", "panel-users");
  expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", "tab-users");
  expect(runs).toHaveAttribute("tabindex", "-1");
  fireEvent.keyDown(users, { key: "ArrowRight" });
  expect(runs).toHaveAttribute("aria-selected", "true");
  expect(runs).toHaveFocus();
  expect(window.location.hash).toBe("#runs");
  expect(screen.getByRole("tabpanel")).toHaveAttribute("id", "panel-runs");
  fireEvent.keyDown(runs, { key: "ArrowLeft" });
  expect(users).toHaveFocus();
  expect(window.location.hash).toBe("#users");
});

test("a #runs deep link opens the runs tab", async () => {
  window.history.replaceState(null, "", "/admin#runs");
  setup({ runs: () => [run({})] });
  expect(await screen.findByRole("tab", { name: /Runs/ })).toHaveAttribute("aria-selected", "true");
  expect(await screen.findByRole("button", { name: "Run now" })).toBeInTheDocument();
});

/* ---------- runs ---------- */

test("run now asks first, with the last run's cost and duration, the run length and the credit it spends", async () => {
  const fn = setup({ runs: () => [run({ id: 1 })] });
  await openRuns();
  fireEvent.click(await runNowButton());
  const dialog = within(screen.getByRole("dialog", { name: "Start a run now?" }));
  expect(dialog.getByText("A run takes about 80–95 minutes and spends OpenRouter credit.")).toBeInTheDocument();
  expect(dialog.getByText("The last run cost $0.071 and took 1h 19m.")).toBeInTheDocument();
  expect(dialog.getByRole("button", { name: "Cancel" })).toHaveFocus();
  fireEvent.click(dialog.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(sent(fn, "/api/admin/runs", "POST")).toBe(false);
});

test("run now disabled while running (409 shows Run in progress)", async () => {
  const fn = setup({
    runs: () => [run({ id: 1 })],
    routes: (m) => (m === "POST" ? json({ detail: "A run is already queued or running" }, 409) : undefined),
  });
  await openRuns();
  fireEvent.click(await runNowButton());
  fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Start run" }));
  const busy = await screen.findByRole("button", { name: "Run in progress" });
  expect(busy).toBeDisabled();
  expect(sent(fn, "/api/admin/runs", "POST")).toBe(true);
});

test("run now is disabled when a listed run is running, and polls every 10s until it finishes", async () => {
  const timers: { cb: () => void; cleared: boolean }[] = [];
  const realSet = globalThis.setInterval;
  const realClear = globalThis.clearInterval;
  vi.spyOn(globalThis, "setInterval").mockImplementation(((cb: () => void, ms: number) => {
    if (ms !== 10_000) return realSet(cb, ms);
    timers.push({ cb, cleared: false });
    return -timers.length; // negative ids mark our fake timers
  }) as never);
  vi.spyOn(globalThis, "clearInterval").mockImplementation(((id: number) => {
    if (id < 0) timers[-id - 1].cleared = true;
    else realClear(id);
  }) as never);
  let status = "running";
  const fn = setup({ runs: () => [run({ id: 1, status, started_at: null })] });
  await openRuns();
  expect(await screen.findByRole("button", { name: "Run in progress" })).toBeDisabled();
  expect(screen.getByText("Queued", { selector: "td b" })).toBeInTheDocument();
  await waitFor(() => expect(timers.some((t) => !t.cleared)).toBe(true));
  const poll = timers[0];
  const calls = () => fn.mock.calls.filter(([p]) => String(p).startsWith("/api/admin/runs")).length;
  const before = calls();
  status = "ok";
  poll.cb();
  await waitFor(() => expect(calls()).toBe(before + 1));
  expect(await screen.findByRole("button", { name: "Run now" })).toBeEnabled();
  await waitFor(() => expect(poll.cleared).toBe(true));
});

test("the schedule says every 48 h, never an environment variable", async () => {
  const next = new Date(Date.now() + 31 * 3600000 + 60000).toISOString();
  setup({ stats: { ...STATS, next_run_at: next } });
  await openRuns();
  expect(await screen.findByText(/Next run in 31 h .* · every 48 h/)).toBeInTheDocument();
  expect(screen.queryByText(/POLL_INTERVAL_HOURS/)).toBeNull();
});

test("last run: a run with fetch errors is not just OK; the errors are listed by source name", async () => {
  setup({
    runs: () => [
      run({ id: 12, status: "running", cost_usd: null }),
      run({
        id: 11,
        details: {
          funnel: { new_user_rows: 57 },
          sources: { greenhouse: { errors: 220, rate_limited: 210 }, wwr: { errors: 9 }, hn: { errors: 0 } },
        },
      }),
    ],
  });
  await openRuns();
  const card = within((await screen.findByRole("region", { name: "Last run" })) as HTMLElement);
  expect(card.getByText("OK · 229 fetch errors")).toHaveClass("warn");
  expect(card.getByText("$0.071")).toBeInTheDocument();
  expect(card.getByText("57")).toBeInTheDocument();
  expect(card.getByText("214")).toBeInTheDocument();
  expect(card.getByText("1h 19m")).toBeInTheDocument();
  const problems = within(card.getByRole("list", { name: "Problems in the last run" }));
  expect(problems.getByText("Greenhouse: 220 fetch errors, 210 still rate-limited after retries")).toBeInTheDocument();
  expect(problems.getByText("We Work Remotely: 9 fetch errors")).toBeInTheDocument();
});

test("last run: under five finished runs the trend is lines of text, newest first", async () => {
  setup({
    runs: () => [
      run({ id: 3, started_at: "2026-12-31T09:00:00Z", cost_usd: 0.02, details: { funnel: { new_user_rows: 27 } } }),
      run({ id: 2, started_at: "2026-12-29T09:00:00Z", cost_usd: 0.05, details: null }),
    ],
  });
  await openRuns();
  expect(await screen.findByText("Last 2 runs")).toBeInTheDocument();
  const rows = [...document.querySelectorAll(".trend-rows li")].map((li) => li.textContent);
  expect(rows).toEqual(["Dec 31 · $0.020 · 27 new", "Dec 29 · $0.050 · — new"]);
  expect(document.querySelector(".trend-bars")).toBeNull();
});

test("last run: five or more runs show bars, each labelled with its date and value, never under 4px", async () => {
  const costs = [0.0005, 0.05, 0.06, 0.04, 0.071];
  setup({
    runs: () =>
      costs
        .map((c, i) =>
          run({
            id: i + 1,
            started_at: `2026-12-${20 + 2 * i}T09:00:00Z`,
            cost_usd: c,
            details: { funnel: { new_user_rows: 10 + i } },
          }),
        )
        .reverse(),
  });
  await openRuns();
  expect(await screen.findByText("Last 5 runs")).toBeInTheDocument();
  const cost = within(screen.getByRole("list", { name: "Cost per run, oldest to newest" }));
  const items = cost.getAllByRole("listitem");
  expect(items.map((li) => li.textContent)).toEqual([
    "$0.001Dec 20",
    "$0.050Dec 22",
    "$0.060Dec 24",
    "$0.040Dec 26",
    "$0.071Dec 28",
  ]);
  expect(items[4]).toHaveClass("last");
  const heights = items.map((li) => parseFloat((li.querySelector(".trend-bar") as HTMLElement).style.height));
  expect(Math.min(...heights)).toBe(4);
  expect(Math.max(...heights)).toBe(44);
  const fresh = within(screen.getByRole("list", { name: "New for users, oldest to newest" }));
  expect(fresh.getAllByRole("listitem")[0]).toHaveTextContent("10Dec 20");
  expect(document.querySelector(".trend-rows")).toBeNull();
});

test("runs table: labelled token columns, h/m durations, right-aligned numbers", async () => {
  setup({ runs: () => [run({ duration_seconds: 862 })] });
  await openRuns();
  const table = within(await screen.findByRole("table"));
  expect(table.getByRole("columnheader", { name: "Tokens in / out" })).toHaveClass("n");
  expect(table.getByText("512k / 48k")).toHaveClass("n");
  expect(table.getByText("14m")).toHaveClass("n");
  expect(table.getByText("$0.071")).toHaveClass("n");
  expect(table.getByText("241,388")).toHaveClass("n");
  expect(table.getByText("Scheduled")).toBeInTheDocument();
});

test("expanding a run shows a true funnel with side counters and the per-source table with shared labels", async () => {
  setup({
    runs: () => [
      run({
        details: {
          funnel: {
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
          },
          sources: {
            greenhouse: {
              fetched: 162904,
              new_or_changed: 1121,
              matched: 402,
              errors: 38,
              rate_limited: 30,
              seconds: 490,
              described: 1234,
              describe_errors: 5,
            },
            wwr: { fetched: 50, new_or_changed: 1, matched: 0, errors: 0, rate_limited: 0, seconds: 3 },
          },
        },
      }),
    ],
  });
  await openRuns();
  const toggle = await screen.findByRole("button", { name: "Details of run 10" });
  fireEvent.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  const d = within(document.getElementById("run-10-detail")!);
  const steps = within(d.getByRole("list", { name: "Funnel" })).getAllByRole("listitem");
  expect(steps.map((s) => s.querySelector("span")!.textContent)).toEqual([
    "fetched",
    "new or changed",
    "title match",
    "passed keyword gate",
    "classified",
    "new for users",
  ]);
  expect(d.getByText("240,267 unchanged, skipped")).toBeInTheDocument();
  expect(d.getByText("+12 retried from earlier runs")).toBeInTheDocument();
  expect(d.getByText("16 duplicates reused")).toBeInTheDocument();
  expect(d.getByText("for 3 users")).toBeInTheDocument();
  const table = within(d.getByRole("table"));
  const gh = within(table.getByRole("rowheader", { name: "Greenhouse" }).closest("tr") as HTMLElement);
  expect(gh.getByText("38")).toHaveClass("cell-bad");
  expect(gh.getByText("30")).toHaveClass("cell-warn");
  expect(gh.getByText("1,234 (5 failed)")).toBeInTheDocument();
  expect(gh.getByText("8m")).toBeInTheDocument();
  const wwr = within(table.getByRole("rowheader", { name: "We Work Remotely" }).closest("tr") as HTMLElement);
  expect(wwr.getAllByText("—").length).toBe(3); // no errors, no rate limits, no on-demand descriptions
  expect(wwr.getByText("3s")).toBeInTheDocument();
});

test("company boards sit on a sub-line with active, discovered and the dataset change date", async () => {
  setup();
  await openRuns();
  const line = (await screen.findByText("Company boards", { selector: ".boards-stat .caps" })).closest(
    "p",
  ) as HTMLElement;
  expect(line).toHaveTextContent("Company boards 9,412 active · 452 discovered · dataset changed Dec 5");
  expect(screen.queryByRole("note")).toBeNull();
  expect(screen.getByText(/\$0\.41 over 15 runs · 6,812 jobs stored/)).toBeInTheDocument();
});

test("company boards warn when the dataset has not changed for 90+ days", async () => {
  setup({
    stats: { ...STATS, boards: { ...BOARDS, dataset_stale: true, dataset_changed_at: "2026-09-01T00:00:00+00:00" } },
  });
  await openRuns();
  expect(await screen.findByText(/dataset changed Sep 1/)).toBeInTheDocument();
  expect(screen.getByRole("note")).toHaveTextContent(/hasn't changed in 90\+ days/);
});

test("company boards warn when the dataset was never imported", async () => {
  setup({
    stats: {
      ...STATS,
      boards: {
        ...BOARDS,
        dataset_stale: true,
        dataset_changed_at: null,
        active: 0,
        by_origin: { dataset: 0, manual: 0, discovered: 0 },
      },
    },
  });
  await openRuns();
  expect(await screen.findByText(/0 active · 0 discovered · dataset not imported yet/)).toBeInTheDocument();
  expect(screen.getByRole("note")).toHaveTextContent(/hasn't been imported yet/);
});

test("stats without boards or labels (older server) still render", async () => {
  // eslint-disable-next-line @typescript-eslint/no-unused-vars -- destructured only to drop them
  const { boards: _b, source_labels: _l, ...old } = STATS;
  setup({ stats: old, runs: () => [run({ details: { sources: { greenhouse: { fetched: 1 } } } })] });
  await openRuns();
  const line = (await screen.findByText("Company boards", { selector: ".boards-stat .caps" })).closest(
    "p",
  ) as HTMLElement;
  expect(line).toHaveTextContent("Company boards —");
  fireEvent.click(screen.getByRole("button", { name: "Details of run 10" }));
  expect(screen.getByRole("rowheader", { name: "greenhouse" })).toBeInTheDocument();
});

test("expanded run shows the company boards outcome", async () => {
  setup({
    runs: () => [
      run({ id: 10, details: { funnel: { fetched: 5 }, boards: { dataset: "imported 12 new", discovered: 3 } } }),
      run({ id: 11, details: { boards: { dataset: "error", dataset_error: "HTTP 503", discovered: 0 } } }),
    ],
  });
  await openRuns();
  fireEvent.click(await screen.findByRole("button", { name: "Details of run 10" }));
  fireEvent.click(screen.getByRole("button", { name: "Details of run 11" }));
  const ok = within(document.getElementById("run-10-detail")!);
  const failed = within(document.getElementById("run-11-detail")!);
  expect(ok.getByText("dataset imported 12 new · 3 discovered")).toBeInTheDocument();
  expect(failed.getByText("dataset error: HTTP 503 · 0 discovered")).toBeInTheDocument();
});

test("expanded run shows the LLM breakdown; older runs without it show nothing extra", async () => {
  setup({
    runs: () => [
      run({
        id: 10,
        details: {
          funnel: { fetched: 5 },
          llm: { calls: 1203, tokens_reasoning: 0, tokens_cached: 0, providers: { PrimaLabs: 13, Baidu: 1190 } },
        },
      }),
      run({ id: 11, details: { funnel: { fetched: 5 } } }),
      run({ id: 12, details: { llm: { calls: 0, tokens_reasoning: 0, tokens_cached: 0, providers: {} } } }),
    ],
  });
  await openRuns();
  for (const id of [10, 11, 12]) fireEvent.click(await screen.findByRole("button", { name: `Details of run ${id}` }));
  const [withLlm, old, none] = [10, 11, 12].map((id) => document.getElementById(`run-${id}-detail`)!);
  expect(within(withLlm).getByText("LLM").nextElementSibling).toHaveTextContent(
    "1,203 calls · 0 reasoning · 0 cached tokens · Baidu 1,190, PrimaLabs 13",
  );
  expect(within(old).queryByText("LLM")).toBeNull();
  expect(within(none).getByText("LLM").nextElementSibling).toHaveTextContent(
    /^0 calls · 0 reasoning · 0 cached tokens$/,
  );
  expect(within(none).queryByText("No details recorded for this run.")).toBeNull();
});

test("run without details expands gracefully", async () => {
  setup({ runs: () => [run({ details: null })] });
  await openRuns();
  fireEvent.click(await screen.findByRole("button", { name: "Details of run 10" }));
  expect(screen.getByText("No details recorded for this run.")).toBeInTheDocument();
});

test("partial run shows its error summary", async () => {
  setup({ runs: () => [run({ status: "partial", error_summary: "OpenRouter key limit reached" })] });
  await openRuns();
  const summary = await screen.findAllByText("OpenRouter key limit reached");
  expect(summary.some((el) => el.classList.contains("err"))).toBe(true);
  expect(screen.getByText("Partial", { selector: "td .st" })).toBeInTheDocument();
});

test("run start failure stays visible after the reload and can be dismissed", async () => {
  setup({ routes: (m) => (m === "POST" ? json({ detail: "db down" }, 500) : undefined) });
  await openRuns();
  fireEvent.click(await runNowButton());
  fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Start run" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Couldn't start a run: something went wrong on the server");
  await new Promise((r) => setTimeout(r, 50));
  expect(screen.getByRole("alert")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
  expect(screen.queryByRole("alert")).toBeNull();
});

test("phone: runs are stacked cards with a details toggle, no table", async () => {
  media(true);
  setup({ runs: () => [run({ details: { funnel: { fetched: 5 }, sources: { wwr: { fetched: 5, errors: 2 } } } })] });
  await openRuns();
  const toggle = await screen.findByRole("button", { name: "Details" });
  expect(toggle.closest("li")).toHaveClass("run-card");
  expect(screen.queryByRole("table")).toBeNull();
  fireEvent.click(toggle);
  const d = within(document.getElementById("run-10-detail")!);
  expect(d.getByText("We Work Remotely")).toBeInTheDocument();
  expect(d.getByText("2 fetch errors")).toBeInTheDocument();
});

/* ---------- page ---------- */

test("admin sits in the shared page container and sets the document title", async () => {
  setup();
  await screen.findByRole("heading", { name: "Admin" });
  expect(screen.getByRole("main")).toHaveClass("page");
  expect(document.title).toBe("Admin · Lighthouse");
});

test("the top bar's pending count is refreshed when this list disagrees with it", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) =>
      json(path === "/api/admin/users" ? [user({ status: "pending" })] : path === "/api/admin/stats" ? STATS : []),
    ),
  );
  const refresh = vi.fn(async () => {});
  render(
    <MeContext.Provider value={{ me: { ...ME, pending_approvals: 2 }, refresh, logout: async () => {} }}>
      <Admin />
    </MeContext.Provider>,
  );
  await screen.findByRole("tab", { name: /1 pending/ });
  await waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
});

test("no refresh when the pending counts agree", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) =>
      json(path === "/api/admin/users" ? [user({ status: "pending" })] : path === "/api/admin/stats" ? STATS : []),
    ),
  );
  const refresh = vi.fn(async () => {});
  render(
    <MeContext.Provider value={{ me: { ...ME, pending_approvals: 1 }, refresh, logout: async () => {} }}>
      <Admin />
    </MeContext.Provider>,
  );
  await screen.findByRole("tab", { name: /1 pending/ });
  await new Promise((r) => setTimeout(r, 20));
  expect(refresh).not.toHaveBeenCalled();
});
