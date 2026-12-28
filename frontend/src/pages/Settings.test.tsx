import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, expect, test, vi } from "vitest";
import { Me, MeContext } from "../me";
import { Settings } from "./Settings";

const ME: Me = { id: 1, email: "a@b.co", is_admin: false, status: "approved", residence_country: null, timezone: null, min_yoe: null, citizenships: [], next_run_at: null, last_updated_at: null };
const COUNTRIES = [{ code: "DE", name: "Germany" }, { code: "PK", name: "Pakistan" }];

interface Opts {
  me?: Me;
  locations?: unknown[];
  titles?: unknown[];
  post?: (path: string, body: any) => Response;
}

function setup(o: Opts = {}) {
  const me = o.me ?? ME;
  const logout = vi.fn(async () => {});
  const refresh = vi.fn(async () => {});
  const fn = vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (method === "GET" && path === "/api/countries") return new Response(JSON.stringify(COUNTRIES), { status: 200 });
    if (method === "GET" && path === "/api/me/locations") return new Response(JSON.stringify(o.locations ?? []), { status: 200 });
    if (method === "GET" && path === "/api/me/titles") return new Response(JSON.stringify(o.titles ?? []), { status: 200 });
    if (method === "POST" && o.post) return o.post(path, JSON.parse(String(init?.body)));
    return new Response(method === "PUT" ? JSON.stringify(me) : null, { status: method === "PUT" ? 200 : 204 });
  });
  vi.stubGlobal("fetch", fn);
  render(
    <MeContext.Provider value={{ me, refresh, logout }}>
      <Settings />
    </MeContext.Provider>,
  );
  return { fn, logout, refresh };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

test("adding a title posts and shows chip without variants", async () => {
  const { fn } = setup({ post: (_p, b) => new Response(JSON.stringify({ id: 5, title: b.title }), { status: 201 }) });
  const input = await screen.findByLabelText("Job title");
  fireEvent.input(input, { target: { value: "Data Engineer" } });
  fireEvent.keyDown(input, { key: "Enter" });
  expect(await screen.findByRole("button", { name: "Remove title Data Engineer" })).toBeInTheDocument();
  expect(fn).toHaveBeenCalledWith("/api/me/titles", expect.objectContaining({ method: "POST", body: JSON.stringify({ title: "Data Engineer" }) }));
  expect(screen.queryByText(/developer/i, { selector: ".chip" })).toBeNull();
  expect(screen.getByText("Not seeing a role you expected? Add it as its own title.")).toBeInTheDocument();
});

test("duplicate title shows Already added", async () => {
  setup({ post: () => new Response(JSON.stringify({ detail: "Title already added" }), { status: 409 }) });
  const input = await screen.findByLabelText("Job title");
  fireEvent.input(input, { target: { value: "Data Engineer" } });
  fireEvent.click(screen.getByRole("button", { name: "Add title" }));
  expect(await screen.findByText("Already added")).toBeInTheDocument();
});

test("removing a location calls DELETE", async () => {
  const { fn } = setup({ locations: [{ id: 7, country: "DE", city: "Berlin" }] });
  fireEvent.click(await screen.findByRole("button", { name: /Remove location/ }));
  await waitFor(() => expect(fn).toHaveBeenCalledWith("/api/me/locations/7", expect.objectContaining({ method: "DELETE" })));
  await waitFor(() => expect(screen.queryByRole("button", { name: /Remove location/ })).toBeNull());
});

test("timezone defaults to browser zone when unset and is saved with the profile", async () => {
  vi.spyOn(Intl, "DateTimeFormat").mockImplementation((() => ({ resolvedOptions: () => ({ timeZone: "Asia/Dhaka" }) })) as any);
  const { fn } = setup({ me: { ...ME, residence_country: "PK" } });
  expect((screen.getByLabelText("Time zone") as HTMLSelectElement).value).toBe("Asia/Dhaka");
  await waitFor(() =>
    expect(fn).toHaveBeenCalledWith("/api/me/profile", expect.objectContaining({ method: "PUT", body: JSON.stringify({ residence_country: "PK", timezone: "Asia/Dhaka", citizenships: [] }) })),
  );
  vi.restoreAllMocks();
});

test("next-update notice shows hours from me.next_run_at", async () => {
  setup({ me: { ...ME, next_run_at: new Date(Date.now() + 39 * 3600000 + 600000).toISOString() } });
  expect(await screen.findByText(/in 39h/)).toBeInTheDocument();
  expect(screen.getByText(/Jobs already in your list stay/)).toBeInTheDocument();
});

test("notice without next_run_at", async () => {
  setup();
  expect(await screen.findByText(/Changes apply from the next update\./)).toBeInTheDocument();
});

test("profile changes autosave after debounce", async () => {
  const { fn } = setup({ me: { ...ME, residence_country: "PK", timezone: "UTC" } });
  const sel = (await screen.findByLabelText("Citizenship(s)")) as HTMLSelectElement;
  await screen.findAllByText(/Germany/);
  vi.useFakeTimers();
  fireEvent.change(sel, { target: { value: "DE" } });
  expect(fn.mock.calls.some(([p]) => p === "/api/me/profile")).toBe(false);
  await vi.advanceTimersByTimeAsync(600);
  expect(fn).toHaveBeenCalledWith("/api/me/profile", expect.objectContaining({ body: JSON.stringify({ residence_country: "PK", timezone: "UTC", citizenships: ["DE"] }) }));
});

test("log out button and email", async () => {
  const { logout } = setup();
  expect(screen.getByTestId("account-email")).toHaveTextContent("a@b.co");
  fireEvent.click(screen.getByRole("button", { name: "Log out" }));
  expect(logout).toHaveBeenCalled();
});

test("min yoe stepper saves and shows instant hint", async () => {
  const { fn } = setup();
  expect(screen.getByText(/Applies instantly/)).toBeInTheDocument();
  vi.useFakeTimers();
  fireEvent.click(screen.getByRole("button", { name: "Increase min YoE" }));
  await vi.advanceTimersByTimeAsync(600);
  expect(fn).toHaveBeenCalledWith("/api/me/min-yoe", expect.objectContaining({ method: "PUT", body: JSON.stringify({ min_yoe: 1 }) }));
});
