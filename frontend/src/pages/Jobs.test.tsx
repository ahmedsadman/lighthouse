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
  setup([job({ posted_at_approx: true })]);
  const cell = await screen.findByText(/^~2h ago$/);
  expect(cell).toHaveClass("approx");
});

test("yoe cell formats", async () => {
  setup([job({ id: 1, yoe_min: 5, yoe_max: null }), job({ id: 2, yoe_min: null, yoe_max: null }), job({ id: 3 })]);
  await screen.findByText("5+");
  expect(screen.getByText("—")).toBeInTheDocument();
  expect(screen.getByText("3–5")).toBeInTheDocument();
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

test("empty approved state shows next update; error shows retry", async () => {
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
