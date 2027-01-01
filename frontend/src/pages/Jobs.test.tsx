import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { LocationProvider } from "preact-iso";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { JobDetail, JobRow } from "../jobs/model";
import { Me, MeContext } from "../me";
import { Jobs } from "./Jobs";

const ME: Me = {
  id: 1,
  email: "a@b.co",
  is_admin: false,
  status: "approved",
  residence_country: "BD",
  timezone: null,
  min_yoe: null,
  focus: "both",
  citizenships: [],
  next_run_at: null,
  last_updated_at: null,
};

function job(over: Partial<JobRow> = {}): JobRow {
  return {
    id: 1,
    url: "https://example.com/j1",
    posted_at: new Date(Date.now() - 60000).toISOString(),
    posted_at_approx: false,
    title: "Backend Engineer",
    extra_roles: 0,
    company: "Acme",
    location: "Berlin, DE",
    match_kind: "relocation",
    badge: "relocation_visa",
    remote_label: null,
    requirements: ["Python"],
    yoe_min: 3,
    yoe_max: 5,
    source: "greenhouse",
    source_label: "Greenhouse",
    viewed: false,
    closed: false,
    new: false,
    place: { city: "Berlin", country: "DE" },
    locations_count: 1,
    work_mode: "hybrid",
    remote_scope_type: null,
    remote_scope_count: 0,
    ...over,
  };
}

function detailOf(j: JobRow, over: Partial<JobDetail> = {}): JobDetail {
  return {
    id: j.id,
    url: j.url,
    titles: [j.title],
    company: j.company,
    locations: j.place ? [j.place] : [],
    location_raw: null,
    work_mode: j.work_mode,
    remote_scope_type: j.remote_scope_type,
    remote_scope_values: [],
    evidence: { relocation: null, visa: "We sponsor visas for this role" },
    visa_sponsorship: "yes",
    relocation_support: true,
    requirements: j.requirements,
    yoe_min: j.yoe_min,
    yoe_max: j.yoe_max,
    source: j.source,
    source_label: j.source_label,
    posted_at: j.posted_at,
    posted_at_approx: j.posted_at_approx,
    match_kind: j.match_kind,
    badge: j.badge,
    remote_label: j.remote_label,
    viewed: j.viewed,
    closed: j.closed,
    new: j.new,
    ...over,
  };
}

interface Opts {
  me?: Me;
  total?: number;
  newCount?: number;
  newSince?: string | null;
  url?: string;
  wide?: boolean;
  details?: Record<number, Partial<JobDetail>>;
  refresh?: () => Promise<void>;
  /** Override any response: return undefined to fall through. */
  handle?: (method: string, path: string, init?: RequestInit) => Response | undefined | Promise<Response | undefined>;
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function setup(items: JobRow[], o: Opts = {}) {
  if (o.url) history.replaceState({}, "", o.url);
  if (o.wide) media(true);
  const fn = vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const custom = await o.handle?.(method, path, init);
    if (custom) return custom;
    const detail = path.match(/^\/api\/jobs\/(\d+)$/);
    if (method === "GET" && detail) {
      const j = items.find((x) => x.id === Number(detail[1]));
      return j ? json(detailOf(j, o.details?.[j.id])) : json({ detail: "Job not found" }, 404);
    }
    if (method === "GET" && path.startsWith("/api/jobs")) {
      return json({ items, total: o.total ?? items.length, new_count: o.newCount ?? 0, new_since: o.newSince ?? null });
    }
    return new Response(null, { status: 204 });
  });
  vi.stubGlobal("fetch", fn);
  const refresh = vi.fn(o.refresh ?? (async () => {}));
  render(
    <LocationProvider>
      <MeContext.Provider value={{ me: o.me ?? ME, refresh, logout: async () => {} }}>
        <Jobs />
      </MeContext.Provider>
    </LocationProvider>,
  );
  return { fn, refresh };
}

const calls = (fn: ReturnType<typeof vi.fn>, method = "GET") =>
  fn.mock.calls.filter(([, i]) => ((i as RequestInit | undefined)?.method ?? "GET") === method).map(([p]) => String(p));

/** jsdom evaluates media queries against a 1024px window: default the tests to a phone. */
function media(matches: boolean) {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches, media: q, addEventListener() {}, removeEventListener() {} }));
}

beforeEach(() => {
  history.replaceState({}, "", "/");
  media(false);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

// ─── entries ──

test("an entry has three lines: title and company, the verdict in its colour, and the meta line", async () => {
  setup([job({ requirements: ["Python", "PyTorch", "Go", "Rust"] })]);
  const link = (await screen.findByText("Backend Engineer")).closest("a")!;
  expect(link).toHaveTextContent("Acme");
  const verdict = within(link).getByText("Visa sponsored · Berlin, Germany");
  expect(verdict).toHaveClass("v-visa");
  expect(link.querySelector(".job-meta")).toHaveTextContent(
    "3–5 yrs · Today · Greenhouse · Python · PyTorch · +2 skills",
  );
  expect(document.querySelector(".badge, .chip")).toBeNull();
});

test("verdict wording per kind", async () => {
  setup([
    job({ id: 1, badge: "relocation", title: "A" }),
    job({ id: 2, match_kind: "remote", badge: "worldwide", remote_label: "worldwide", title: "B" }),
    job({
      id: 3,
      match_kind: "remote",
      badge: "your_region",
      remote_label: "your_region",
      remote_scope_type: "countries",
      remote_scope_count: 42,
      title: "C",
    }),
    job({ id: 4, match_kind: "remote", badge: "unspecified", remote_label: "unspecified", title: "D" }),
  ]);
  expect(await screen.findByText("Relocation support · Berlin, Germany")).toHaveClass("v-reloc");
  expect(screen.getByText("Remote · worldwide")).toHaveClass("v-remote");
  expect(screen.getByText("Remote · 42 countries incl. Bangladesh")).toHaveClass("v-remote");
  expect(screen.getByText("Remote · where not stated")).toHaveClass("v-unknown");
});

test("new entries carry a marker; seen entries stay readable and say Seen", async () => {
  setup([
    job({ id: 1, new: true, title: "Fresh" }),
    job({ id: 2, viewed: true, title: "Opened" }),
    job({ id: 3, closed: true, title: "Gone" }),
  ]);
  const fresh = (await screen.findByText("Fresh")).closest("a")!;
  expect(fresh.querySelector(".new-dot")).not.toBeNull();
  expect(fresh).toHaveTextContent("New:");
  const opened = screen.getByText("Opened").closest("a")!;
  expect(opened).toHaveClass("seen");
  expect(opened.querySelector(".new-dot")).toBeNull();
  expect(opened.querySelector(".job-meta")!.textContent).toMatch(/^Seen · /);
  expect(screen.getByText("Gone").closest("a")!.querySelector(".job-meta")).toHaveTextContent(/Closed/);
});

test("approximate and old dates", async () => {
  setup([
    job({ id: 1, posted_at_approx: true, title: "A" }),
    job({ id: 2, posted_at: "2026-12-01T10:00:00Z", title: "B" }),
  ]);
  expect((await screen.findByText("A")).closest("a")).toHaveTextContent("Found today");
  expect(screen.getByText("B").closest("a")).toHaveTextContent("Dec 1");
});

test("a 1,100-character location list never reaches the list", async () => {
  const raw = Array.from({ length: 60 }, (_, i) => `Country number ${i}`)
    .join(", ")
    .padEnd(1100, "x");
  setup([
    job({
      match_kind: "remote",
      badge: "your_region",
      remote_label: "your_region",
      remote_scope_type: "countries",
      remote_scope_count: 58,
      location: raw,
      place: { city: null, country: "US" },
      locations_count: 58,
    }),
  ]);
  await screen.findByText("Remote · 58 countries incl. Bangladesh");
  expect(document.body.textContent).not.toContain("Country number 10");
});

// ─── header, counts, end states ──

test("header says what is new since the last run; the tab title counts it", async () => {
  const since = new Date(Date.now() - 3 * 24 * 3600000).toISOString();
  const weekday = new Date(since).toLocaleDateString("en-US", { weekday: "short" });
  setup([job({ new: true })], { newCount: 8, newSince: since });
  await screen.findByRole("heading", { name: `New since ${weekday} · 8` });
  expect(document.title).toBe("(8) Jobs · Lighthouse");
});

test("nothing new", async () => {
  setup([job()], { newCount: 0, newSince: new Date().toISOString() });
  await screen.findByRole("heading", { name: "Nothing new since today" });
  expect(document.title).toBe("Jobs · Lighthouse");
  expect(screen.queryByRole("button", { name: "Mark all seen" })).toBeNull();
});

test("showing N of M, load more appends, then the end", async () => {
  const fn = vi.fn(async (path: string) => {
    const off = new URL(path, "http://x").searchParams.get("offset");
    const items = off === "0" ? [job({ id: 1, title: "First" })] : [job({ id: 2, title: "Second" })];
    return json({ items, total: 2, new_count: 0, new_since: null });
  });
  vi.stubGlobal("fetch", fn);
  render(
    <LocationProvider>
      <MeContext.Provider value={{ me: ME, refresh: async () => {}, logout: async () => {} }}>
        <Jobs />
      </MeContext.Provider>
    </LocationProvider>,
  );
  await screen.findByText("First");
  expect(screen.getByText("Showing 1 of 2")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Load more" }));
  await screen.findByText("Second");
  expect(screen.getByText("First")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  expect(screen.getByText("That's all 2 jobs.")).toBeInTheDocument();
});

test("caught up when everything is loaded and seen", async () => {
  const next = new Date(Date.now() + 32 * 3600000).toISOString();
  setup([job({ viewed: true })], { me: { ...ME, next_run_at: next } });
  await screen.findByText("You're caught up");
  expect(screen.getByText(/next update, in 32h/)).toBeInTheDocument();
});

test("load more failure keeps rows and retry uses the same offset", async () => {
  let fail = true;
  const fn = vi.fn(async (path: string) => {
    const off = new URL(path, "http://x").searchParams.get("offset");
    if (off === "0") return json({ items: [job({ id: 1, title: "First" })], total: 2, new_count: 0, new_since: null });
    if (fail) return json({ detail: "boom" }, 500);
    return json({ items: [job({ id: 2, title: "Second" })], total: 2, new_count: 0, new_since: null });
  });
  vi.stubGlobal("fetch", fn);
  render(
    <LocationProvider>
      <MeContext.Provider value={{ me: ME, refresh: async () => {}, logout: async () => {} }}>
        <Jobs />
      </MeContext.Provider>
    </LocationProvider>,
  );
  await screen.findByText("First");
  fireEvent.click(screen.getByRole("button", { name: "Load more" }));
  await screen.findByText(/Couldn't load more jobs: something went wrong on the server/);
  expect(screen.getByText("First")).toBeInTheDocument();
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByText("Second");
  expect(String(fn.mock.calls.at(-1)![0])).toContain("offset=1");
});

// ─── empty and error states ──

test("no matches yet, with the next update", async () => {
  const next = new Date(Date.now() + 3 * 3600000).toISOString();
  setup([], { me: { ...ME, next_run_at: next } });
  await screen.findByText("No matches yet");
  expect(screen.getByText(/the next update is in 3h/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Check your search in Settings" })).toHaveAttribute("href", "/settings");
});

test("no results for filters offers to clear them", async () => {
  setup([], { url: "/?kind=remote&q=zzz" });
  await screen.findByText("No jobs match these filters");
  fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
  await waitFor(() => expect(location.search).toBe(""));
});

test("hide seen with nothing left is caught up", async () => {
  setup([], { url: "/?seen=hide" });
  await screen.findByText("You're caught up");
  fireEvent.click(screen.getByRole("button", { name: "Show seen jobs" }));
  await waitFor(() => expect(location.search).toBe(""));
});

test("hide seen with nothing left is caught up when the kind comes from the focus", async () => {
  setup([], { me: { ...ME, focus: "remote" }, url: "/?seen=hide" });
  await screen.findByText("You're caught up");
  expect(screen.getByText(/Every remote job in your list is seen/)).toBeInTheDocument();
  expect(screen.queryByText("No jobs match these filters")).toBeNull();
});

test("a load error says what happened and retries", async () => {
  let fail = true;
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      fail
        ? json({ detail: "Internal Server Error" }, 500)
        : json({ items: [job()], total: 1, new_count: 0, new_since: null }),
    ),
  );
  render(
    <LocationProvider>
      <MeContext.Provider value={{ me: ME, refresh: async () => {}, logout: async () => {} }}>
        <Jobs />
      </MeContext.Provider>
    </LocationProvider>,
  );
  await screen.findByText("Couldn't load your jobs");
  expect(screen.getByText("Something went wrong on the server. Try again in a minute.")).toBeInTheDocument();
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByText("Backend Engineer");
});

test("a connection error is worded as one", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => {
      throw new TypeError("Failed to fetch");
    }),
  );
  render(
    <LocationProvider>
      <MeContext.Provider value={{ me: ME, refresh: async () => {}, logout: async () => {} }}>
        <Jobs />
      </MeContext.Provider>
    </LocationProvider>,
  );
  await screen.findByText("Couldn't load your jobs");
  expect(screen.getByText("Check your connection and try again.")).toBeInTheDocument();
});

test("first load shows skeleton entries", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => new Promise(() => {})),
  );
  render(
    <LocationProvider>
      <MeContext.Provider value={{ me: ME, refresh: async () => {}, logout: async () => {} }}>
        <Jobs />
      </MeContext.Provider>
    </LocationProvider>,
  );
  expect(document.querySelectorAll(".job-sk")).toHaveLength(5);
  expect(screen.getByRole("status")).toHaveTextContent("Updating jobs…");
});

test("pending user sees the approval notice", async () => {
  const { fn } = setup([], { me: { ...ME, status: "pending" } });
  await screen.findByText(/waiting for approval/);
  expect(screen.getByRole("link", { name: "Set up my search" })).toHaveAttribute("href", "/settings");
  expect(fn).not.toHaveBeenCalled();
});

test("invalid dates render empty, not NaN", async () => {
  setup([job({ posted_at: "garbage" })], { newSince: "garbage" });
  await screen.findByText("Backend Engineer");
  expect(document.body.textContent).not.toContain("NaN");
});

// ─── filters in the URL ──

test("kind switch writes the URL and requests that kind", async () => {
  const { fn } = setup([job()]);
  await screen.findByText("Backend Engineer");
  fireEvent.click(screen.getByRole("button", { name: "Move abroad" }));
  await waitFor(() => expect(location.search).toBe("?kind=abroad"));
  await waitFor(() => expect(calls(fn).some((p) => p.includes("kind=relocation"))).toBe(true));
  expect(screen.getByRole("button", { name: "Move abroad" })).toHaveAttribute("aria-pressed", "true");
});

test("without a kind in the URL the list follows the focus from Settings", async () => {
  const { fn } = setup([job()], { me: { ...ME, focus: "remote" } });
  await screen.findByText("Backend Engineer");
  expect(new URL(calls(fn)[0], "http://x").searchParams.get("kind")).toBe("remote");
  expect(screen.getByRole("button", { name: "Remote" })).toHaveAttribute("aria-pressed", "true");
  expect(location.search).toBe("");
});

test("with a focus, choosing All writes it to the URL", async () => {
  const { fn } = setup([job()], { me: { ...ME, focus: "relocation" } });
  await screen.findByText("Backend Engineer");
  expect(screen.getByRole("button", { name: "Move abroad" })).toHaveAttribute("aria-pressed", "true");
  fireEvent.click(screen.getByRole("button", { name: "All" }));
  await waitFor(() => expect(location.search).toBe("?kind=all"));
  await waitFor(() => expect(calls(fn).some((p) => p.includes("kind=all"))).toBe(true));
  fireEvent.click(screen.getByRole("button", { name: "Move abroad" }));
  await waitFor(() => expect(location.search).toBe(""));
});

test("filters come from the URL", async () => {
  const { fn } = setup([job()], { url: "/?kind=remote&seen=hide&q=python" });
  await screen.findByText("Backend Engineer");
  const p = new URL(calls(fn)[0], "http://x").searchParams;
  expect([p.get("kind"), p.get("hide_viewed"), p.get("q")]).toEqual(["remote", "true", "python"]);
  expect(screen.getByText(/Results for “python”/)).toBeInTheDocument();
  const filters = screen.getByRole("button", { name: "Filters, 2 on" });
  expect(filters).toHaveTextContent("Filters · 2");
  expect(filters.querySelector(".count")).toBeNull();
});

test("hide seen in the filter sheet writes the URL", async () => {
  const { fn } = setup([job()]);
  await screen.findByText("Backend Engineer");
  fireEvent.click(screen.getByRole("button", { name: /Filters/ }));
  const sheet = screen.getByRole("dialog", { name: "Filters" });
  fireEvent.click(within(sheet).getByLabelText("Hide seen jobs"));
  await waitFor(() => expect(location.search).toBe("?seen=hide"));
  await waitFor(() => expect(calls(fn).some((p) => p.includes("hide_viewed=true"))).toBe(true));
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("search is debounced into the URL and the request", async () => {
  const { fn } = setup([job()], { wide: true });
  await screen.findAllByText("Backend Engineer");
  vi.useFakeTimers();
  fireEvent.input(screen.getByPlaceholderText("Search title or company"), { target: { value: "Data eng" } });
  expect(
    calls(fn)
      .filter((p) => p.startsWith("/api/jobs?"))
      .some((p) => p.includes("q=")),
  ).toBe(false);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(350);
  });
  expect(location.search).toBe("?q=Data+eng");
  expect(calls(fn).some((p) => p.includes("q=Data+eng"))).toBe(true);
});

// ─── phone detail ──

test("phone: tapping an entry opens its detail with the evidence; Back returns to the list", async () => {
  const { fn } = setup([job({ id: 7 })]);
  fireEvent.click(await screen.findByText("Backend Engineer"));
  await waitFor(() => expect(location.search).toBe("?job=7"));
  await screen.findByText("“We sponsor visas for this role”");
  expect(calls(fn)).toContain("/api/jobs/7");
  expect(screen.getByRole("heading", { level: 1, name: "Backend Engineer" })).toBeInTheDocument();
  expect(screen.getByText("Visa sponsored · Berlin, Germany", { selector: ".jd-verdict" })).toHaveClass("v-visa");
  expect(document.querySelector(".jd-where")).toHaveTextContent("Acme · Berlin, Germany · Hybrid");
  fireEvent.click(screen.getByRole("button", { name: "Jobs" }));
  await waitFor(() => expect(location.search).toBe(""));
  expect(document.querySelector(".jobs")).not.toHaveClass("detail-open");
});

test("open posting opens the link and marks the job seen", async () => {
  const { fn } = setup([job()], { url: "/?job=1" });
  const open = await screen.findByRole("link", { name: /Open posting/ });
  expect(open).toHaveAttribute("href", "https://example.com/j1");
  expect(open).toHaveAttribute("target", "_blank");
  fireEvent.click(open);
  await waitFor(() => expect(fn).toHaveBeenCalledWith("/api/jobs/1/view", expect.objectContaining({ method: "POST" })));
  expect(await screen.findByRole("button", { name: "Mark unseen" })).toBeInTheDocument();
});

test("mark seen and unseen from the detail", async () => {
  const { fn } = setup([job({ viewed: true })], { url: "/?job=1" });
  fireEvent.click(await screen.findByRole("button", { name: "Mark unseen" }));
  await waitFor(() =>
    expect(fn).toHaveBeenCalledWith("/api/jobs/1/view", expect.objectContaining({ method: "DELETE" })),
  );
  fireEvent.click(await screen.findByRole("button", { name: "Mark seen" }));
  await waitFor(() => expect(fn).toHaveBeenCalledWith("/api/jobs/1/view", expect.objectContaining({ method: "POST" })));
});

test("a failed seen toggle rolls back and explains", async () => {
  setup([job()], { url: "/?job=1", handle: (m) => (m === "POST" ? json({ detail: "x" }, 500) : undefined) });
  fireEvent.click(await screen.findByRole("button", { name: "Mark seen" }));
  await screen.findByText(/Couldn't mark the job seen/);
  expect(screen.getByRole("button", { name: "Mark seen" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
  expect(screen.queryByText(/Couldn't mark/)).toBeNull();
});

test("detail: long location lists fold, other titles and the raw location show", async () => {
  const many = Array.from({ length: 42 }, (_, i) => ({ city: null, country: i ? "DE" : "BD" }));
  const raw = "Remote - " + Array.from({ length: 80 }, (_, i) => `Place ${i}`).join(", ");
  setup(
    [
      job({
        match_kind: "remote",
        badge: "your_region",
        remote_label: "your_region",
        remote_scope_type: "countries",
        remote_scope_count: 42,
      }),
    ],
    {
      url: "/?job=1",
      details: {
        1: {
          work_mode: "remote",
          titles: ["Backend Engineer", "Platform Engineer"],
          locations: many,
          location_raw: raw,
          remote_scope_type: "countries",
          remote_scope_values: many.map((p) => p.country),
          evidence: { relocation: null, visa: null },
        },
      },
    },
  );
  await screen.findByText("Also listed as Platform Engineer");
  // the countries list shows once (as "Remote from"), folded after six
  expect(screen.getByText("Remote from")).toBeInTheDocument();
  expect(screen.queryByText("Locations (42)")).toBeNull();
  expect(screen.getAllByText("and 36 more")).toHaveLength(1);
  // the raw location is the posting's evidence for a remote verdict, shown once (no separate "As posted" row)
  expect(screen.getByText("From the posting")).toBeInTheDocument();
  expect(screen.getByText(`“${raw}”`)).toHaveClass("clamp");
  expect(screen.queryByText("As posted")).toBeNull();
  expect(document.querySelector(".jd-where")).toHaveTextContent("Acme · 42 countries · Remote");
});

test("detail: a remote job's posted location is the evidence, clamped with Show all when it runs long", async () => {
  vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockImplementation(function (this: HTMLElement) {
    return this.classList.contains("clamp") ? 200 : 66;
  });
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(66);
  const raw = "Remote - " + Array.from({ length: 40 }, (_, i) => `Country ${i}`).join(", ");
  setup([job({ match_kind: "remote", badge: "worldwide", remote_label: "worldwide" })], {
    url: "/?job=1",
    details: {
      1: {
        work_mode: "remote",
        location_raw: raw,
        remote_scope_type: "worldwide",
        evidence: { relocation: null, visa: null },
      },
    },
  });
  const quote = await screen.findByText(`“${raw}”`);
  expect(quote.closest(".jd-ev")).toHaveTextContent("From the posting");
  expect(quote).toHaveClass("clamp");
  const more = screen.getByRole("button", { name: "Show all" });
  expect(more).toHaveAttribute("aria-expanded", "false");
  expect(more).toHaveAttribute("aria-controls", quote.id);
  fireEvent.click(more);
  expect(quote).not.toHaveClass("clamp");
  expect(screen.getByRole("button", { name: "Show less" })).toHaveAttribute("aria-expanded", "true");
  expect(screen.queryByText("As posted")).toBeNull();
});

test("detail: the Remote from row is hidden when the quoted posting already lists the same countries", async () => {
  const codes = ["AL", "AD", "AT", "BD", "BY", "BE", "BA", "BG"];
  const raw = "Albania; Andorra; Austria; Bangladesh; Belarus; Belgium; Bosnia and Herzegovina; Bulgaria";
  setup(
    [
      job({
        match_kind: "remote",
        badge: "your_region",
        remote_label: "your_region",
        remote_scope_type: "countries",
        remote_scope_count: 8,
      }),
    ],
    {
      url: "/?job=1",
      details: {
        1: {
          work_mode: "remote",
          locations: [],
          location_raw: raw,
          remote_scope_type: "countries",
          remote_scope_values: codes,
          evidence: { relocation: null, visa: null },
        },
      },
    },
  );
  await screen.findByText(`“${raw}”`);
  expect(screen.queryByText("Remote from")).toBeNull();
});

test("detail: a short posted location needs no Show all", async () => {
  setup([job({ match_kind: "remote", badge: "worldwide", remote_label: "worldwide" })], {
    url: "/?job=1",
    details: {
      1: {
        work_mode: "remote",
        location_raw: "Remote, worldwide",
        remote_scope_type: "worldwide",
        evidence: { relocation: null, visa: null },
      },
    },
  });
  await screen.findByText("“Remote, worldwide”");
  expect(screen.queryByRole("button", { name: "Show all" })).toBeNull();
});

test("detail: a missing evidence sentence is said plainly, for relocation and remote jobs alike", async () => {
  setup(
    [
      job(),
      job({ id: 2, title: "Remote Engineer", match_kind: "remote", badge: "worldwide", remote_label: "worldwide" }),
    ],
    {
      url: "/?job=1",
      details: {
        1: { evidence: { relocation: null, visa: null } },
        2: { location_raw: null, evidence: { relocation: null, visa: null } },
      },
    },
  );
  const note = await screen.findByText("The posting's wording wasn't captured.");
  expect(note.closest(".jd-ev")).toHaveTextContent("From the posting");
  fireEvent.click(screen.getByRole("button", { name: "Jobs" }));
  fireEvent.click(await screen.findByText("Remote Engineer"));
  await waitFor(() => expect(location.search).toBe("?job=2"));
  expect(await screen.findByText("The posting's wording wasn't captured.")).toBeInTheDocument();
});

test("detail: a visa verdict from the source's own tag says where it comes from", async () => {
  setup([job({ badge: "relocation_visa", source: "arbeitnow", source_label: "Arbeitnow" })], {
    url: "/?job=1",
    details: { 1: { evidence: { relocation: null, visa: null, listed_with_visa: true } } },
  });
  const note = await screen.findByText(/lists this job with visa sponsorship/);
  expect(note.closest(".jd-ev")).toHaveTextContent("From Arbeitnow");
  expect(note.closest(".jd-ev")).not.toHaveTextContent("From the posting");
  expect(screen.queryByText("The posting's wording wasn't captured.")).not.toBeInTheDocument();
});

test("detail: many office locations fold after six", async () => {
  const cities = ["London", "Paris", "Berlin", "Madrid", "Rome", "Lisbon", "Vienna", "Prague"].map((city) => ({
    city,
    country: "GB",
  }));
  setup([job()], { url: "/?job=1", details: { 1: { locations: cities } } });
  await screen.findByText("Locations (8)");
  expect(screen.getByText("and 2 more")).toBeInTheDocument();
  expect(document.querySelector(".jd-where")).toHaveTextContent("London, United Kingdom +7 more · Hybrid");
});

test("unknown remote scope says so in the detail", async () => {
  setup([job({ match_kind: "remote", badge: "unspecified", remote_label: "unspecified" })], {
    url: "/?job=1",
    details: { 1: { evidence: { relocation: null, visa: null } } },
  });
  await screen.findByText(/doesn't say where you can work from/);
});

// ─── wide: list + detail and keys ──

test("wide: the first job is selected; j/k move, v toggles seen, o opens", async () => {
  const open = vi.spyOn(window, "open").mockReturnValue(null);
  const { fn } = setup(
    [job({ id: 1, title: "First" }), job({ id: 2, title: "Second", url: "https://example.com/j2" })],
    { wide: true },
  );
  await screen.findByRole("heading", { level: 1, name: "First" });
  expect(screen.getByText("First", { selector: ".t" }).closest("a")).toHaveAttribute("aria-current", "true");
  expect(screen.getByText(/Keys:/)).toBeInTheDocument();
  fireEvent.keyDown(document.body, { key: "j" });
  await waitFor(() => expect(location.search).toBe("?job=2"));
  await screen.findByRole("heading", { level: 1, name: "Second" });
  fireEvent.keyDown(document, { key: "v" });
  await waitFor(() => expect(fn).toHaveBeenCalledWith("/api/jobs/2/view", expect.objectContaining({ method: "POST" })));
  fireEvent.keyDown(document, { key: "o" });
  expect(open).toHaveBeenCalledWith("https://example.com/j2", "_blank", "noopener");
  fireEvent.keyDown(document, { key: "k" });
  await waitFor(() => expect(location.search).toBe("?job=1"));
});

test("wide: keys are ignored while typing in the search box", async () => {
  setup([job({ id: 1, title: "First" }), job({ id: 2, title: "Second" })], { wide: true });
  await screen.findByRole("heading", { level: 1, name: "First" });
  fireEvent.keyDown(screen.getByPlaceholderText("Search title or company"), { key: "j" });
  expect(location.search).toBe("");
});

test("wide: clicking an entry selects it without a new history entry", async () => {
  setup([job({ id: 1, title: "First" }), job({ id: 2, title: "Second" })], { wide: true });
  await screen.findByRole("heading", { level: 1, name: "First" });
  const before = history.length;
  fireEvent.click(screen.getByText("Second", { selector: ".t" }));
  await screen.findByRole("heading", { level: 1, name: "Second" });
  expect(history.length).toBe(before);
});

// ─── mark all seen ──

test("mark all seen marks the new jobs under the filters, with undo", async () => {
  const { fn } = setup([job({ id: 1, new: true, title: "A" }), job({ id: 2, new: true, title: "B" })], {
    url: "/?kind=remote",
    newCount: 2,
    newSince: new Date().toISOString(),
    handle: (m, p) => (m === "POST" && p.startsWith("/api/jobs/view-new") ? json({ job_ids: [1, 2] }) : undefined),
  });
  fireEvent.click(await screen.findByRole("button", { name: "Mark all seen" }));
  await screen.findByText("Marked 2 new jobs seen.");
  expect(calls(fn, "POST")).toContain("/api/jobs/view-new?kind=remote");
  expect(screen.getByRole("heading", { name: "Nothing new since today" })).toBeInTheDocument();
  expect(screen.getByText("A").closest("a")).toHaveClass("seen");
  fireEvent.click(screen.getByRole("button", { name: "Undo" }));
  await screen.findByRole("heading", { name: "New since today · 2" });
  const undo = fn.mock.calls.find(([p]) => p === "/api/jobs/unview")!;
  expect(JSON.parse(String((undo[1] as RequestInit).body))).toEqual({ job_ids: [1, 2] });
  expect(screen.getByText("A").closest("a")).not.toHaveClass("seen");
});

// ─── minimum experience: a saved default ──

async function openSheet() {
  fireEvent.click(screen.getByRole("button", { name: /Filters/ }));
  return screen.getByRole("dialog", { name: "Filters" });
}

test("min experience is labelled as a saved default; changes are debounced, saved, then refresh", async () => {
  const { fn, refresh } = setup([job()]);
  await screen.findByText("Backend Engineer");
  const sheet = await openSheet();
  expect(within(sheet).getByText(/Saved as your default/)).toBeInTheDocument();
  vi.useFakeTimers();
  fireEvent.click(within(sheet).getByRole("button", { name: "Increase minimum experience" }));
  fireEvent.click(within(sheet).getByRole("button", { name: "Increase minimum experience" }));
  await act(async () => {
    await vi.advanceTimersByTimeAsync(450);
  });
  const puts = fn.mock.calls.filter(([, i]) => (i as RequestInit | undefined)?.method === "PUT");
  expect(puts).toHaveLength(1);
  expect(JSON.parse(String((puts[0][1] as RequestInit).body))).toEqual({ min_yoe: 2 });
  expect(refresh).toHaveBeenCalled();
});

test("overlapping min experience saves are serialized; the latest value wins", async () => {
  const order: string[] = [];
  let releaseFirst: () => void = () => {};
  let puts = 0;
  setup([job()], {
    refresh: async () => {
      order.push("refresh");
    },
    handle: async (m, _p, init) => {
      if (m !== "PUT") return undefined;
      const v = JSON.parse(String(init!.body)).min_yoe;
      puts++;
      if (puts === 1) await new Promise<void>((r) => (releaseFirst = r));
      order.push(`put${v}`);
      return new Response(null, { status: 204 });
    },
  });
  await screen.findByText("Backend Engineer");
  const sheet = await openSheet();
  vi.useFakeTimers();
  fireEvent.click(within(sheet).getByRole("button", { name: "Increase minimum experience" }));
  await act(async () => {
    await vi.advanceTimersByTimeAsync(450);
  });
  fireEvent.click(within(sheet).getByRole("button", { name: "Increase minimum experience" }));
  await act(async () => {
    await vi.advanceTimersByTimeAsync(450);
  });
  expect(puts).toBe(1);
  await act(async () => {
    releaseFirst();
    await vi.advanceTimersByTimeAsync(10);
  });
  expect(order).toEqual(["put1", "put2", "refresh"]);
  expect(screen.getByTestId("min-yoe")).toHaveTextContent("2+ yrs");
});

test("a failed min experience save rolls back and explains", async () => {
  setup([job()], {
    me: { ...ME, min_yoe: 3 },
    handle: (m) => (m === "PUT" ? json({ detail: "nope" }, 500) : undefined),
  });
  await screen.findByText("Backend Engineer");
  const sheet = await openSheet();
  vi.useFakeTimers();
  fireEvent.click(within(sheet).getByRole("button", { name: "Increase minimum experience" }));
  expect(screen.getByTestId("min-yoe")).toHaveTextContent("4+ yrs");
  await act(async () => {
    await vi.advanceTimersByTimeAsync(500);
  });
  expect(screen.getByTestId("min-yoe")).toHaveTextContent("3+ yrs");
  expect(screen.getByText(/Couldn't save your minimum experience/)).toBeInTheDocument();
});

test("switching kind inside the min experience debounce window: the last list request uses the new kind", async () => {
  const { fn } = setup([job()]);
  await screen.findByText("Backend Engineer");
  const sheet = await openSheet();
  vi.useFakeTimers();
  fireEvent.click(within(sheet).getByRole("button", { name: "Increase minimum experience" }));
  fireEvent.keyDown(document, { key: "Escape" });
  fireEvent.click(screen.getByRole("button", { name: "Remote" }));
  await act(async () => {
    await vi.advanceTimersByTimeAsync(500);
  });
  const gets = calls(fn).filter((p) => p.startsWith("/api/jobs?"));
  expect(gets.at(-1)).toContain("kind=remote");
});
