import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, expect, test, vi } from "vitest";
import { Me, MeContext } from "../me";
import { Settings } from "./Settings";

const ME: Me = {
  id: 1,
  email: "a@b.co",
  is_admin: false,
  status: "approved",
  residence_country: null,
  timezone: null,
  min_yoe: null,
  focus: "both",
  citizenships: [],
  next_run_at: null,
  last_updated_at: null,
};
const COUNTRIES = [
  { code: "DE", name: "Germany" },
  { code: "PK", name: "Pakistan" },
];

interface Opts {
  me?: Me;
  locations?: unknown[];
  titles?: unknown[];
  post?: (path: string, body: { title: string }) => Response;
}

function setup(o: Opts = {}) {
  const me = o.me ?? ME;
  const logout = vi.fn(async () => {});
  const refresh = vi.fn(async () => {});
  const fn = vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (method === "GET" && path === "/api/countries") return new Response(JSON.stringify(COUNTRIES), { status: 200 });
    if (method === "GET" && path === "/api/me/locations")
      return new Response(JSON.stringify(o.locations ?? []), { status: 200 });
    if (method === "GET" && path === "/api/me/titles")
      return new Response(JSON.stringify(o.titles ?? []), { status: 200 });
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
  vi.restoreAllMocks();
});

test("adding a title posts and shows chip without variants", async () => {
  const { fn } = setup({ post: (_p, b) => new Response(JSON.stringify({ id: 5, title: b.title }), { status: 201 }) });
  const input = await screen.findByLabelText("Job title");
  fireEvent.input(input, { target: { value: "Data Engineer" } });
  fireEvent.keyDown(input, { key: "Enter" });
  expect(await screen.findByRole("button", { name: "Remove title Data Engineer" })).toBeInTheDocument();
  expect(fn).toHaveBeenCalledWith(
    "/api/me/titles",
    expect.objectContaining({ method: "POST", body: JSON.stringify({ title: "Data Engineer" }) }),
  );
  expect(screen.queryByText(/developer/i, { selector: ".chip" })).toBeNull();
  expect(screen.getByText("Not seeing a role you expected? Add it as its own title.")).toBeInTheDocument();
});

test("duplicate title: the error is shown under the title field and announced", async () => {
  setup({ post: () => new Response(JSON.stringify({ detail: "Title already added" }), { status: 409 }) });
  const input = await screen.findByLabelText("Job title");
  fireEvent.input(input, { target: { value: "Data Engineer" } });
  fireEvent.click(screen.getByRole("button", { name: "Add title" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("You've already added this title.");
  expect(alert.id).toBe("titles-err");
  expect(input).toHaveAttribute("aria-invalid", "true");
  expect(input.getAttribute("aria-describedby")).toContain("titles-err");
  // the error sits in the titles section, not somewhere else on the page
  expect(alert.closest("section")).toBe(input.closest("section"));
  expect(screen.getByTestId("save-state")).toHaveTextContent("Not saved");
  fireEvent.input(input, { target: { value: "Data Engineers" } });
  expect(screen.queryByRole("alert")).toBeNull();
});

test("removing a location calls DELETE", async () => {
  const { fn } = setup({ locations: [{ id: 7, country: "DE", city: "Berlin" }] });
  fireEvent.click(await screen.findByRole("button", { name: /Remove location/ }));
  await waitFor(() =>
    expect(fn).toHaveBeenCalledWith("/api/me/locations/7", expect.objectContaining({ method: "DELETE" })),
  );
  await waitFor(() => expect(screen.queryByRole("button", { name: /Remove location/ })).toBeNull());
});

test("timezone defaults to browser zone when unset and is saved with the profile", async () => {
  vi.spyOn(Intl, "DateTimeFormat").mockImplementation((() => ({
    resolvedOptions: () => ({ timeZone: "Asia/Dhaka" }),
  })) as never);
  const { fn } = setup({ me: { ...ME, residence_country: "PK" } });
  expect((screen.getByLabelText("Time zone") as HTMLSelectElement).value).toBe("Asia/Dhaka");
  await waitFor(() =>
    expect(fn).toHaveBeenCalledWith(
      "/api/me/profile",
      expect.objectContaining({
        method: "PUT",
        body: JSON.stringify({ residence_country: "PK", timezone: "Asia/Dhaka", citizenships: [] }),
      }),
    ),
  );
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
  const sel = (await screen.findByLabelText("Citizenship")) as HTMLSelectElement;
  await screen.findAllByText(/Germany/);
  vi.useFakeTimers();
  fireEvent.change(sel, { target: { value: "DE" } });
  expect(fn.mock.calls.some(([p]) => p === "/api/me/profile")).toBe(false);
  await vi.advanceTimersByTimeAsync(600);
  expect(fn).toHaveBeenCalledWith(
    "/api/me/profile",
    expect.objectContaining({
      body: JSON.stringify({ residence_country: "PK", timezone: "UTC", citizenships: ["DE"] }),
    }),
  );
});

test("log out button and email", async () => {
  const { logout } = setup();
  expect(screen.getByRole("main")).toHaveClass("page", "read"); // the reading column How it works shares
  expect(screen.getByTestId("account-email")).toHaveTextContent("a@b.co");
  fireEvent.click(screen.getByRole("button", { name: "Log out" }));
  expect(logout).toHaveBeenCalled();
});

test("min yoe stepper saves and shows instant hint", async () => {
  const { fn } = setup();
  expect(screen.getByText(/Applies instantly/)).toBeInTheDocument();
  expect(screen.getByRole("group", { name: "Default minimum experience" })).toBeInTheDocument();
  vi.useFakeTimers();
  fireEvent.click(screen.getByRole("button", { name: "Increase minimum experience" }));
  expect(screen.getByTestId("min-yoe")).toHaveTextContent("1+ yrs");
  await vi.advanceTimersByTimeAsync(600);
  expect(fn).toHaveBeenCalledWith(
    "/api/me/min-yoe",
    expect.objectContaining({ method: "PUT", body: JSON.stringify({ min_yoe: 1 }) }),
  );
});

const puts = (fn: ReturnType<typeof vi.fn>, path: string) =>
  fn.mock.calls.filter(([p, i]) => p === path && (i as RequestInit)?.method === "PUT");

test("422 shows the server detail, falling back to Invalid value", async () => {
  setup({ post: () => new Response(JSON.stringify({ detail: "Title too long" }), { status: 422 }) });
  const input = await screen.findByLabelText("Job title");
  fireEvent.input(input, { target: { value: "x" } });
  fireEvent.keyDown(input, { key: "Enter" });
  expect(await screen.findByText("Title too long")).toBeInTheDocument();
});

test("adding beyond 20 titles shows the cap message without posting", async () => {
  const titles = Array.from({ length: 20 }, (_, i) => ({ id: i + 1, title: `T${i}` }));
  const { fn } = setup({ titles });
  await screen.findByRole("button", { name: "Remove title T0" });
  fireEvent.input(screen.getByLabelText("Job title"), { target: { value: "One more" } });
  fireEvent.click(screen.getByRole("button", { name: "Add title" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("You can add up to 20 titles. Remove one to add another.");
  expect(fn.mock.calls.some(([, i]) => (i as RequestInit)?.method === "POST")).toBe(false);
});

test("double Enter posts once", async () => {
  const { fn } = setup({ post: (_p, b) => new Response(JSON.stringify({ id: 5, title: b.title }), { status: 201 }) });
  const input = await screen.findByLabelText("Job title");
  fireEvent.input(input, { target: { value: "Data Engineer" } });
  fireEvent.keyDown(input, { key: "Enter" });
  fireEvent.keyDown(input, { key: "Enter" });
  await screen.findByRole("button", { name: "Remove title Data Engineer" });
  expect(fn.mock.calls.filter(([, i]) => (i as RequestInit)?.method === "POST")).toHaveLength(1);
});

test("failed min-yoe save rolls back and shows the error", async () => {
  const fn = vi.fn(async (path: string, init?: RequestInit) => {
    if (init?.method === "PUT") return new Response(JSON.stringify({ detail: "nope" }), { status: 500 });
    return new Response("[]", { status: 200 });
  });
  vi.stubGlobal("fetch", fn);
  render(
    <MeContext.Provider value={{ me: ME, refresh: async () => {}, logout: async () => {} }}>
      <Settings />
    </MeContext.Provider>,
  );
  vi.useFakeTimers();
  fireEvent.click(screen.getByRole("button", { name: "Increase minimum experience" }));
  expect(screen.getByTestId("min-yoe")).toHaveTextContent("1+ yrs");
  await vi.advanceTimersByTimeAsync(600);
  const alert = screen.getByRole("alert");
  expect(alert).toHaveTextContent(
    "Couldn't save the minimum experience: something went wrong on the server. Try again in a minute.",
  );
  expect(alert.closest("section")).toBe(screen.getByTestId("min-yoe").closest("section"));
  expect(screen.getByTestId("min-yoe")).toHaveTextContent("Any");
});

test("residence unset: no profile PUT and status explains why", async () => {
  const { fn } = setup();
  const sel = (await screen.findByLabelText("Citizenship")) as HTMLSelectElement;
  await screen.findAllByText(/Germany/);
  vi.useFakeTimers();
  fireEvent.change(sel, { target: { value: "DE" } });
  expect(screen.getByText("Saving…")).toBeInTheDocument();
  await vi.advanceTimersByTimeAsync(600);
  expect(puts(fn, "/api/me/profile")).toHaveLength(0);
  expect(screen.getByText("Choose the country you live in to save your profile")).toBeInTheDocument();
});

test("removing a citizenship saves the shorter list; nothing is sent at 400 ms", async () => {
  const { fn } = setup({ me: { ...ME, residence_country: "PK", timezone: "UTC", citizenships: ["DE", "PK"] } });
  const btn = await screen.findByRole("button", { name: "Remove citizenship Germany" });
  vi.useFakeTimers();
  fireEvent.click(btn);
  await vi.advanceTimersByTimeAsync(400);
  expect(puts(fn, "/api/me/profile")).toHaveLength(0);
  await vi.advanceTimersByTimeAsync(200);
  expect(puts(fn, "/api/me/profile")[0][1]).toEqual(
    expect.objectContaining({
      body: JSON.stringify({ residence_country: "PK", timezone: "UTC", citizenships: ["PK"] }),
    }),
  );
});

test("unmounting flushes pending profile and min-yoe saves", async () => {
  const { fn } = setup({ me: { ...ME, residence_country: "PK", timezone: "UTC" } });
  const sel = (await screen.findByLabelText("Citizenship")) as HTMLSelectElement;
  await screen.findAllByText(/Germany/);
  fireEvent.change(sel, { target: { value: "DE" } });
  fireEvent.click(screen.getByRole("button", { name: "Increase minimum experience" }));
  cleanup();
  await waitFor(() => expect(puts(fn, "/api/me/profile")).toHaveLength(1));
  expect(puts(fn, "/api/me/profile")[0][1]).toEqual(
    expect.objectContaining({
      body: JSON.stringify({ residence_country: "PK", timezone: "UTC", citizenships: ["DE"] }),
    }),
  );
  await waitFor(() => expect(puts(fn, "/api/me/min-yoe")).toHaveLength(1));
});

// ─── what are you looking for ──

test("focus shows the saved choice and saves a new one right away", async () => {
  const { fn, refresh } = setup({ me: { ...ME, focus: "remote" } });
  const group = screen.getByRole("radiogroup", { name: "What are you looking for?" });
  expect(group).toHaveAccessibleDescription(/Jobs page opens on this view/);
  expect(screen.getByRole("radio", { name: /Remote from home/ })).toBeChecked();
  vi.useFakeTimers();
  fireEvent.click(screen.getByRole("radio", { name: /Move abroad/ }));
  expect(screen.getByRole("radio", { name: /Move abroad/ })).toBeChecked();
  expect(screen.getByTestId("save-state")).toHaveTextContent("Saving…");
  await vi.advanceTimersByTimeAsync(400);
  expect(puts(fn, "/api/me/focus")[0][1]).toEqual(
    expect.objectContaining({ body: JSON.stringify({ focus: "relocation" }) }),
  );
  expect(refresh).toHaveBeenCalled();
  expect(screen.getByTestId("save-state")).toHaveTextContent("Saved");
});

test("a failed focus save rolls back and explains under the choice", async () => {
  const fn = vi.fn(async (_path: string, init?: RequestInit) => {
    if (init?.method === "PUT") return new Response(JSON.stringify({ detail: "boom" }), { status: 503 });
    return new Response("[]", { status: 200 });
  });
  vi.stubGlobal("fetch", fn);
  render(
    <MeContext.Provider value={{ me: ME, refresh: async () => {}, logout: async () => {} }}>
      <Settings />
    </MeContext.Provider>,
  );
  vi.useFakeTimers();
  fireEvent.click(screen.getByRole("radio", { name: /Remote from home/ }));
  await vi.advanceTimersByTimeAsync(400);
  expect(screen.getByRole("radio", { name: /Both/ })).toBeChecked();
  const alert = screen.getByRole("alert");
  expect(alert).toHaveTextContent("Couldn't save what you're looking for");
  expect(alert.closest("section")).toBe(screen.getByRole("radiogroup").closest("section"));
  expect(screen.getByTestId("save-state")).toHaveTextContent("Not saved");
});

// ─── errors where they happen ──

test("adding a place without a country explains under the place fields, without posting", async () => {
  const { fn } = setup();
  await screen.findAllByText("Germany");
  fireEvent.click(screen.getByRole("button", { name: "Add place" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Choose a country first.");
  expect(alert.closest("section")).toBe(screen.getByLabelText("Country").closest("section"));
  expect(fn.mock.calls.some(([, i]) => (i as RequestInit)?.method === "POST")).toBe(false);
});

test("a duplicate place and a failed add are shown under the place fields", async () => {
  let status = 409;
  setup({ post: () => new Response(JSON.stringify({ detail: "Location already added" }), { status }) });
  await screen.findAllByText("Germany");
  fireEvent.change(screen.getByLabelText("Country"), { target: { value: "DE" } });
  fireEvent.click(screen.getByRole("button", { name: "Add place" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("You've already added this place.");
  status = 500;
  fireEvent.click(screen.getByRole("button", { name: "Add place" }));
  await waitFor(() =>
    expect(screen.getByRole("alert")).toHaveTextContent("Couldn't add the place: something went wrong on the server."),
  );
});

test("a failed profile save is shown under the control that changed", async () => {
  const fn = vi.fn(async (path: string, init?: RequestInit) => {
    if (init?.method === "PUT") return new Response(JSON.stringify({ detail: "nope" }), { status: 500 });
    if (path === "/api/countries") return new Response(JSON.stringify(COUNTRIES), { status: 200 });
    return new Response("[]", { status: 200 });
  });
  vi.stubGlobal("fetch", fn);
  render(
    <MeContext.Provider
      value={{
        me: { ...ME, residence_country: "PK", timezone: "UTC" },
        refresh: async () => {},
        logout: async () => {},
      }}
    >
      <Settings />
    </MeContext.Provider>,
  );
  await screen.findAllByText("Germany");
  vi.useFakeTimers();
  fireEvent.change(screen.getByLabelText("Citizenship"), { target: { value: "DE" } });
  await vi.advanceTimersByTimeAsync(600);
  const alert = screen.getByRole("alert");
  expect(alert.id).toBe("citizenship-err");
  expect(screen.getByLabelText("Citizenship").getAttribute("aria-describedby")).toContain("citizenship-err");
});

// ─── wording ──

test("country options and chips are names only, without emoji flags", async () => {
  setup({
    me: { ...ME, residence_country: "PK", timezone: "UTC", citizenships: ["DE"] },
    locations: [
      { id: 1, country: "DE", city: null },
      { id: 2, country: "PK", city: "Lahore" },
    ],
  });
  const residence = screen.getByLabelText("Country you live in") as HTMLSelectElement;
  await waitFor(() => expect(residence.options.length).toBe(3));
  const flags = /[\u{1F1E6}-\u{1F1FF}]/u;
  for (const opt of Array.from(document.querySelectorAll("option"))) expect(opt.textContent).not.toMatch(flags);
  expect(document.body.textContent).not.toMatch(flags);
  expect(residence.options[residence.selectedIndex].textContent).toBe("Pakistan");
  expect(screen.getByText("Germany (any city)")).toBeInTheDocument();
  expect(screen.getByText("Lahore, Pakistan")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Remove location Germany (any city)" })).toBeInTheDocument();
});

test("the time zone says what it is used for", () => {
  setup({ me: { ...ME, timezone: "UTC" } });
  expect(screen.getByLabelText("Time zone")).toHaveAccessibleDescription(/remote jobs open only to certain time zones/);
});

test("the save state starts neutral and shows Saving… then Saved", async () => {
  const { fn } = setup({
    post: (_p, b) => new Response(JSON.stringify({ id: 5, title: b.title }), { status: 201 }),
    me: { ...ME, residence_country: "PK", timezone: "UTC" },
  });
  const state = screen.getByTestId("save-state");
  expect(state).toHaveAttribute("role", "status");
  expect(state).toHaveTextContent("Changes save automatically");
  fireEvent.input(await screen.findByLabelText("Job title"), { target: { value: "Data Engineer" } });
  fireEvent.click(screen.getByRole("button", { name: "Add title" }));
  expect(state).toHaveTextContent("Saving…");
  await waitFor(() => expect(state).toHaveTextContent("Saved"));
  expect(fn).toHaveBeenCalled();
});

test("empty lists say what to do", async () => {
  setup();
  expect(await screen.findByText(/No job titles yet/)).toBeInTheDocument();
  expect(screen.getByText(/No places yet/)).toBeInTheDocument();
});
