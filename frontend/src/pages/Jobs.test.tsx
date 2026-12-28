import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { Me, MeContext } from "../me";
import { Jobs } from "./Jobs";

const ME: Me = { id: 1, email: "a@b.co", is_admin: false, status: "approved", residence_country: null, timezone: null, min_yoe: null, citizenships: [], next_run_at: null, last_updated_at: null };

function job(over: Record<string, unknown> = {}) {
  return {
    id: 1, url: "https://example.com/j1", posted_at: new Date(Date.now() - 2 * 3600000).toISOString(), posted_at_approx: false,
    title: "Backend Engineer", extra_roles: 0, company: "Acme", location: "Berlin, Germany", match_kind: "relocation",
    badge: "relocation_visa", remote_label: null, requirements: ["Python"], yoe_min: 3, yoe_max: 5, source: "greenhouse",
    source_label: "Greenhouse", viewed: false, closed: false, new: false, ...over,
  };
}

function setup(items: unknown[], me: Me = ME, refresh = vi.fn(async () => {})) {
  const fn = vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (method === "GET" && path.startsWith("/api/jobs")) return new Response(JSON.stringify({ items, total: items.length }), { status: 200 });
    return new Response(null, { status: 204 });
  });
  vi.stubGlobal("fetch", fn);
  render(
    <MeContext.Provider value={{ me, refresh, logout: async () => {} }}>
      <Jobs />
    </MeContext.Provider>,
  );
  return { fn, refresh };
}

beforeEach(() => history.replaceState({}, "", "/"));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

test("clicking title opens url in new tab and marks viewed", async () => {
  const open = vi.spyOn(window, "open").mockReturnValue(null);
  const { fn } = setup([job()]);
  fireEvent.click(await screen.findByText("Backend Engineer"));
  expect(open).toHaveBeenCalledWith("https://example.com/j1", "_blank", "noopener");
  await waitFor(() => expect(fn).toHaveBeenCalledWith("/api/jobs/1/view", expect.objectContaining({ method: "POST" })));
  expect(await screen.findByRole("button", { name: "Mark as not viewed" })).toBeInTheDocument();
});

test("eye toggles unview", async () => {
  const { fn } = setup([job({ viewed: true })]);
  fireEvent.click(await screen.findByRole("button", { name: "Mark as not viewed" }));
  await waitFor(() => expect(fn).toHaveBeenCalledWith("/api/jobs/1/view", expect.objectContaining({ method: "DELETE" })));
  await screen.findByRole("button", { name: "Mark as viewed" });
});

test("hide viewed refetches with hide_viewed=true", async () => {
  const { fn } = setup([job()]);
  await screen.findByText("Backend Engineer");
  fireEvent.click(screen.getByLabelText("Hide viewed"));
  await waitFor(() => expect(fn.mock.calls.some(([p]) => String(p).includes("hide_viewed=true") && String(p).includes("offset=0"))).toBe(true));
});

test("renders badge text per badge value", async () => {
  setup([
    job({ id: 1, badge: "relocation_visa" }),
    job({ id: 2, badge: "relocation" }),
    job({ id: 3, badge: "worldwide" }),
    job({ id: 4, badge: "your_region" }),
    job({ id: 5, badge: "unspecified" }),
  ]);
  for (const t of ["Relocation + visa", "Relocation", "Worldwide", "Your region", "Unspecified"]) {
    expect(await screen.findByText(t, { selector: ".badge" })).toBeInTheDocument();
  }
});

test("approx date rendered with tilde", async () => {
  // a job without a source date: the API sends its first-seen date as posted_at, flagged approximate
  setup([job({ posted_at_approx: true })]);
  const cell = await screen.findByText(/^~2h ago$/);
  expect(cell).toHaveClass("approx");
});

test("missing date renders a dash without tilde", async () => {
  setup([job({ posted_at: null, posted_at_approx: true, yoe_min: 1, yoe_max: 2 })]);
  await screen.findByText("Backend Engineer");
  const cell = document.querySelector("td.when");
  expect(cell).toHaveTextContent(/^—$/);
});

test("yoe cell formats", async () => {
  setup([
    job({ id: 1, yoe_min: 5, yoe_max: null }),
    job({ id: 2, yoe_min: null, yoe_max: null }),
    job({ id: 3 }),
    job({ id: 4, yoe_min: null, yoe_max: 3 }),
  ]);
  await screen.findByText("5+");
  expect(screen.getByText("—")).toBeInTheDocument();
  expect(screen.getByText("3–5")).toBeInTheDocument();
  expect(screen.getByText("≤3")).toBeInTheDocument();
});

test("pending user sees approval notice", async () => {
  const { fn } = setup([], { ...ME, status: "pending" });
  await screen.findByText(/waiting for approval/);
  expect(screen.getByRole("link", { name: "Set up my search" })).toHaveAttribute("href", "/settings");
  expect(fn).not.toHaveBeenCalled();
});

test("min yoe change is debounced, saved, then refreshes", async () => {
  const { fn, refresh } = setup([job()]);
  await screen.findByText("Backend Engineer");
  vi.useFakeTimers();
  fireEvent.click(screen.getByRole("button", { name: "Increase min YoE" }));
  fireEvent.click(screen.getByRole("button", { name: "Increase min YoE" }));
  await act(async () => { await vi.advanceTimersByTimeAsync(450); });
  const puts = fn.mock.calls.filter(([, i]) => i?.method === "PUT");
  expect(puts).toHaveLength(1);
  expect(JSON.parse(String(puts[0][1]?.body))).toEqual({ min_yoe: 2 });
  expect(refresh).toHaveBeenCalled();
});

test("empty approved state shows next update", async () => {
  const next = new Date(Date.now() + 3 * 3600000).toISOString();
  setup([], { ...ME, next_run_at: next });
  await screen.findByText(/No jobs yet — the next update is in 3h/);
});

test("load error shows retry notice", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "boom" }), { status: 500 })));
  render(
    <MeContext.Provider value={{ me: ME, refresh: async () => {}, logout: async () => {} }}>
      <Jobs />
    </MeContext.Provider>,
  );
  await screen.findByText("boom");
  expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
});

test("closed, viewed rows get classes; new dot and Closed tag render", async () => {
  setup([job({ id: 1, closed: true, title: "Gone" }), job({ id: 2, viewed: true, title: "Seen" }), job({ id: 3, new: true, title: "Fresh" })]);
  const gone = (await screen.findByText("Gone")).closest("tr")!;
  expect(gone).toHaveClass("closed");
  expect(gone).toHaveTextContent("Closed");
  expect(screen.getByText("Seen").closest("tr")).toHaveClass("viewed");
  expect(screen.getByText("Fresh").closest("tr")!.querySelector(".new-dot")).not.toBeNull();
});

test("date beyond 7 days renders as month and day", async () => {
  setup([job({ posted_at: "2026-12-01T10:00:00Z" })]);
  await screen.findByText("Dec 1");
});

test("kind filter requests that kind", async () => {
  const { fn } = setup([job()]);
  await screen.findByText("Backend Engineer");
  fireEvent.click(screen.getByRole("button", { name: "Remote" }));
  await waitFor(() => expect(fn.mock.calls.some(([p]) => String(p).includes("kind=remote"))).toBe(true));
});

test("load more appends rows", async () => {
  const fn = vi.fn(async (path: string) => {
    const off = new URL(path, "http://x").searchParams.get("offset");
    const items = off === "0" ? [job({ id: 1, title: "First" })] : [job({ id: 2, title: "Second" })];
    return new Response(JSON.stringify({ items, total: 2 }), { status: 200 });
  });
  vi.stubGlobal("fetch", fn);
  render(<MeContext.Provider value={{ me: ME, refresh: async () => {}, logout: async () => {} }}><Jobs /></MeContext.Provider>);
  await screen.findByText("First");
  fireEvent.click(screen.getByRole("button", { name: "Load more" }));
  await screen.findByText("Second");
  expect(screen.getByText("First")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
});

test("load more failure keeps rows and retry uses same offset", async () => {
  let fail = true;
  const fn = vi.fn(async (path: string) => {
    const off = new URL(path, "http://x").searchParams.get("offset");
    if (off === "0") return new Response(JSON.stringify({ items: [job({ id: 1, title: "First" })], total: 2 }), { status: 200 });
    if (fail) return new Response(JSON.stringify({ detail: "boom" }), { status: 500 });
    return new Response(JSON.stringify({ items: [job({ id: 2, title: "Second" })], total: 2 }), { status: 200 });
  });
  vi.stubGlobal("fetch", fn);
  render(<MeContext.Provider value={{ me: ME, refresh: async () => {}, logout: async () => {} }}><Jobs /></MeContext.Provider>);
  await screen.findByText("First");
  fireEvent.click(screen.getByRole("button", { name: "Load more" }));
  await screen.findByText("boom");
  expect(screen.getByText("First")).toBeInTheDocument();
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByText("Second");
  expect(fn.mock.calls.at(-1)![0]).toContain("offset=1");
});

test("failed view rolls back and shows a dismissible error", async () => {
  vi.spyOn(window, "open").mockReturnValue(null);
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    if ((init?.method ?? "GET") === "GET") return new Response(JSON.stringify({ items: [job()], total: 1 }), { status: 200 });
    return new Response(JSON.stringify({ detail: "x" }), { status: 500 });
  }));
  render(<MeContext.Provider value={{ me: ME, refresh: async () => {}, logout: async () => {} }}><Jobs /></MeContext.Provider>);
  fireEvent.click(await screen.findByRole("button", { name: "Mark as viewed" }));
  await screen.findByText(/Couldn't update the viewed state/);
  expect(screen.getByRole("button", { name: "Mark as viewed" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
  expect(screen.queryByText(/Couldn't update/)).toBeNull();
});

test("switching kind within min-yoe debounce window: final list request uses new kind", async () => {
  const { fn } = setup([job()]);
  await screen.findByText("Backend Engineer");
  vi.useFakeTimers();
  fireEvent.click(screen.getByRole("button", { name: "Increase min YoE" }));
  fireEvent.click(screen.getByRole("button", { name: "Remote" }));
  await act(async () => { await vi.advanceTimersByTimeAsync(500); });
  const gets = fn.mock.calls.filter(([p]) => String(p).startsWith("/api/jobs"));
  expect(String(gets.at(-1)![0])).toContain("kind=remote");
});

test("overlapping min-yoe saves are serialized; latest value wins", async () => {
  const order: string[] = [];
  let releaseFirst: () => void = () => {};
  let puts = 0;
  const fn = vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (method === "PUT") {
      const v = JSON.parse(String(init!.body)).min_yoe;
      puts++;
      if (puts === 1) await new Promise<void>((r) => (releaseFirst = r));
      order.push(`put${v}`);
      return new Response(null, { status: 204 });
    }
    return new Response(JSON.stringify({ items: [job()], total: 1 }), { status: 200 });
  });
  vi.stubGlobal("fetch", fn);
  const refresh = vi.fn(async () => { order.push("refresh"); });
  render(<MeContext.Provider value={{ me: ME, refresh, logout: async () => {} }}><Jobs /></MeContext.Provider>);
  await screen.findByText("Backend Engineer");
  vi.useFakeTimers();
  fireEvent.click(screen.getByRole("button", { name: "Increase min YoE" }));
  await act(async () => { await vi.advanceTimersByTimeAsync(450); });
  fireEvent.click(screen.getByRole("button", { name: "Increase min YoE" }));
  await act(async () => { await vi.advanceTimersByTimeAsync(450); });
  expect(puts).toBe(1); // second waits behind the first
  await act(async () => { releaseFirst(); await vi.advanceTimersByTimeAsync(10); });
  expect(order).toEqual(["put1", "put2", "refresh"]);
  expect(screen.getByTestId("min-yoe")).toHaveTextContent("2");
});

test("failed min-yoe save rolls back to committed value", async () => {
  vi.stubGlobal("fetch", vi.fn(async (_p: string, init?: RequestInit) => {
    if (init?.method === "PUT") return new Response(JSON.stringify({ detail: "nope" }), { status: 500 });
    return new Response(JSON.stringify({ items: [job()], total: 1 }), { status: 200 });
  }));
  render(<MeContext.Provider value={{ me: { ...ME, min_yoe: 3 }, refresh: async () => {}, logout: async () => {} }}><Jobs /></MeContext.Provider>);
  await screen.findByText("Backend Engineer");
  vi.useFakeTimers();
  fireEvent.click(screen.getByRole("button", { name: "Increase min YoE" }));
  expect(screen.getByTestId("min-yoe")).toHaveTextContent("4");
  await act(async () => { await vi.advanceTimersByTimeAsync(500); });
  expect(screen.getByTestId("min-yoe")).toHaveTextContent("3");
  expect(screen.getByText("nope")).toBeInTheDocument();
});

test("invalid dates render empty, not NaN", async () => {
  setup([job({ posted_at: "garbage" })], { ...ME, last_updated_at: "garbage" });
  await screen.findByText("Backend Engineer");
  expect(document.body.textContent).not.toContain("NaN");
});
