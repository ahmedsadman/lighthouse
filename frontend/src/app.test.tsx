import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/preact";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { setAuthenticated } from "./api";
import { App } from "./app";

function mockFetch(handler: (method: string, path: string) => { status: number; body?: unknown }) {
  const fn = vi.fn(async (path: string, init?: RequestInit) => {
    const { status, body } = handler(init?.method ?? "GET", path);
    return new Response(status === 204 || body === undefined ? null : JSON.stringify(body), { status });
  });
  vi.stubGlobal("fetch", fn);
  return fn;
}

const ME = {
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

beforeEach(() => {
  history.replaceState({}, "", "/");
  setAuthenticated(false); // module state: a session established by an earlier test is not this one's
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("401 redirects to /login", async () => {
  mockFetch(() => ({ status: 401, body: { detail: "not authenticated" } }));
  render(<App />);
  await screen.findByRole("heading", { name: "Log in" });
  expect(location.pathname).toBe("/login");
});

test("register shows pending message", async () => {
  history.replaceState({}, "", "/register");
  mockFetch((method, path) => {
    if (path === "/api/me") return { status: 401 };
    if (method === "POST" && path === "/api/auth/register") return { status: 201, body: { status: "pending" } };
    return { status: 404 };
  });
  render(<App />);
  fireEvent.input(await screen.findByLabelText("Email"), { target: { value: "x@y.co" } });
  fireEvent.input(screen.getByLabelText("Password"), { target: { value: "password123" } });
  fireEvent.click(screen.getByRole("button", { name: "Create account" }));
  await screen.findByText(/your account is waiting for approval/);
  expect(screen.getByRole("link", { name: "Go to log in" })).toHaveAttribute("href", "/login");
});

test("403 for a suspended account says so, what to do, and offers Log out", async () => {
  mockFetch(() => ({ status: 403, body: { detail: "Account suspended" } }));
  render(<App />);
  await screen.findByRole("heading", { name: "Account suspended" });
  expect(screen.getByText(/Contact the admin of this Lighthouse/)).toBeInTheDocument();
  expect(screen.queryByText("Jobs")).toBeNull();
  expect(screen.getByRole("button", { name: "Log out" })).toBeInTheDocument();
  expect(document.title).toBe("Account suspended · Lighthouse");
});

test("403 for a rejected registration says it wasn't approved", async () => {
  mockFetch(() => ({ status: 403, body: { detail: "Account rejected" } }));
  render(<App />);
  await screen.findByRole("heading", { name: "Registration not approved" });
  expect(screen.getByText(/Contact the admin of this Lighthouse/)).toBeInTheDocument();
});

test("403 without a known reason still explains and offers Log out", async () => {
  mockFetch(() => ({ status: 403, body: { detail: "forbidden" } }));
  render(<App />);
  await screen.findByRole("heading", { name: "Account not active" });
  expect(screen.getByRole("button", { name: "Log out" })).toBeInTheDocument();
});

test("blocked screen: Log out returns to the login page without an expiry notice", async () => {
  mockFetch((method, path) =>
    path === "/api/me" ? { status: 403, body: { detail: "Account suspended" } } : { status: 204 },
  );
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Log out" }));
  await screen.findByRole("heading", { name: "Log in" });
  expect(screen.queryByText(/session expired/)).toBeNull();
});

test("logged-in user sees nav without Admin, and keepalive starts", async () => {
  const fn = mockFetch((_m, path) => (path === "/api/me" ? { status: 200, body: ME } : { status: 204 }));
  render(<App />);
  await screen.findAllByRole("link", { name: "Settings" });
  expect(screen.queryAllByRole("link", { name: /Admin/ })).toHaveLength(0);
  await waitFor(() =>
    expect(fn).toHaveBeenCalledWith("/api/session/extend", expect.objectContaining({ method: "POST" })),
  );
});

test("admin sees Admin link", async () => {
  mockFetch((_m, path) => (path === "/api/me" ? { status: 200, body: { ...ME, is_admin: true } } : { status: 204 }));
  render(<App />);
  expect(await screen.findAllByRole("link", { name: "Admin" })).toHaveLength(2);
});

const extendCalls = (fn: ReturnType<typeof mockFetch>) =>
  fn.mock.calls.filter((c) => c[0] === "/api/session/extend").length;

test("wrong password shows the error and keeps the typed email", async () => {
  history.replaceState({}, "", "/login");
  mockFetch((method, path) =>
    method === "POST" && path === "/api/auth/login" ? { status: 401, body: { detail: "bad" } } : { status: 401 },
  );
  render(<App />);
  fireEvent.input(await screen.findByLabelText("Email"), { target: { value: "x@y.co" } });
  fireEvent.input(screen.getByLabelText("Password"), { target: { value: "nope" } });
  fireEvent.click(screen.getByRole("button", { name: "Log in" }));
  await screen.findByText("Incorrect email or password.");
  expect(screen.getByLabelText("Email")).toHaveValue("x@y.co");
});

test("login success navigates to / and starts keep-alive", async () => {
  history.replaceState({}, "", "/login");
  let loggedIn = false;
  const fn = mockFetch((method, path) => {
    if (path === "/api/me") return loggedIn ? { status: 200, body: ME } : { status: 401 };
    if (path === "/api/auth/login") {
      loggedIn = true;
      return { status: 200, body: {} };
    }
    return { status: 204 };
  });
  render(<App />);
  fireEvent.input(await screen.findByLabelText("Email"), { target: { value: "a@b.co" } });
  fireEvent.input(screen.getByLabelText("Password"), { target: { value: "password123" } });
  expect(extendCalls(fn)).toBe(0);
  fireEvent.click(screen.getByRole("button", { name: "Log in" }));
  await screen.findAllByRole("link", { name: "Settings" });
  await waitFor(() => expect(location.pathname).toBe("/"));
  await waitFor(() => expect(extendCalls(fn)).toBe(1));
});

test("keep-alive does not start when /api/me fails", async () => {
  const fn = mockFetch(() => ({ status: 401 }));
  render(<App />);
  await screen.findByRole("heading", { name: "Log in" });
  expect(extendCalls(fn)).toBe(0);
});

test("keep-alive stops on logout", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const fn = mockFetch((_m, path) => (path === "/api/me" ? { status: 200, body: ME } : { status: 204 }));
    render(<App />);
    await screen.findAllByRole("link", { name: "Settings" });
    await waitFor(() => expect(extendCalls(fn)).toBe(1));
    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    await screen.findByRole("heading", { name: "Log in" });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(180_000);
    });
    expect(extendCalls(fn)).toBe(1);
  } finally {
    vi.useRealTimers();
  }
});

test("keep-alive stops and redirects when extend returns 401", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    let expired = false;
    const fn = mockFetch((_m, path) => {
      if (path === "/api/session/extend") return expired ? { status: 401 } : { status: 204 };
      return { status: 200, body: ME };
    });
    render(<App />);
    await screen.findAllByRole("link", { name: "Settings" });
    expired = true;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    await screen.findByRole("heading", { name: "Log in" });
    const n = extendCalls(fn);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(180_000);
    });
    expect(extendCalls(fn)).toBe(n);
  } finally {
    vi.useRealTimers();
  }
});

test("/about and /how-it-works are reachable when anonymous", async () => {
  for (const path of ["/about", "/how-it-works"]) {
    history.replaceState({}, "", path);
    mockFetch(() => ({ status: 401 }));
    render(<App />);
    await screen.findByRole("heading", { name: "How Lighthouse works", level: 1 });
    expect(location.pathname).toBe(path);
    expect(document.title).toBe("How it works · Lighthouse");
    cleanup();
  }
});

test("non-admin visiting /admin does not see admin content", async () => {
  history.replaceState({}, "", "/admin");
  mockFetch((_m, path) => (path === "/api/me" ? { status: 200, body: ME } : { status: 204 }));
  render(<App />);
  await screen.findByRole("heading", { name: "Jobs" });
  expect(screen.queryByRole("heading", { name: "Admin" })).toBeNull();
});

test("logged-in user visiting /login is redirected to /", async () => {
  history.replaceState({}, "", "/login");
  mockFetch((_m, path) => (path === "/api/me" ? { status: 200, body: ME } : { status: 204 }));
  render(<App />);
  await screen.findByRole("heading", { name: "Jobs" });
  expect(location.pathname).toBe("/");
});

test("account menu closes on Escape", async () => {
  mockFetch((_m, path) => (path === "/api/me" ? { status: 200, body: ME } : { status: 204 }));
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Account menu" }));
  expect(screen.getByRole("button", { name: "Log out" })).toBeInTheDocument();
  fireEvent.keyDown(document, { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("button", { name: "Log out" })).toBeNull());
});

test("logout survives a network failure", async () => {
  mockFetch((method, path) => {
    if (path === "/api/me") return { status: 200, body: ME };
    if (path === "/api/auth/logout") throw new Error("network");
    return { status: 204 };
  });
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Account menu" }));
  fireEvent.click(screen.getByRole("button", { name: "Log out" }));
  await screen.findByRole("heading", { name: "Log in" });
});

// ---- app shell ----

const signedIn = (me: object = ME) =>
  mockFetch((_m, path) => {
    if (path === "/api/me") return { status: 200, body: me };
    if (path.startsWith("/api/jobs")) return { status: 200, body: { items: [], total: 0 } };
    if (path === "/api/session/extend") return { status: 204 };
    return { status: 200, body: [] };
  });

test("shell: top tabs and bottom tabs both carry Jobs and Settings, marking the current page", async () => {
  signedIn();
  render(<App />);
  const navs = await screen.findAllByRole("navigation", { name: "Main" });
  expect(navs).toHaveLength(2);
  for (const nav of navs) {
    const links = within(nav).getAllByRole("link");
    expect(links.map((l) => l.textContent)).toEqual(["Jobs", "Settings"]);
    expect(within(nav).getByRole("link", { name: "Jobs" })).toHaveAttribute("aria-current", "page");
    expect(within(nav).getByRole("link", { name: "Settings" })).not.toHaveAttribute("aria-current");
  }
  expect(document.querySelector(".tabbar")).not.toBeNull();
});

test("shell: admins get an Admin tab with the pending approvals count", async () => {
  signedIn({ ...ME, is_admin: true, pending_approvals: 2 });
  render(<App />);
  const links = await screen.findAllByRole("link", { name: "Admin, 2 pending approvals" });
  expect(links).toHaveLength(2);
  expect(links[0]).toHaveAttribute("href", "/admin");
  // the count is text after the label, never a filled disc
  for (const l of links) expect(l).toHaveTextContent("Admin · 2");
  expect(document.querySelector(".count")).toBeNull();
});

test("shell: no count when nobody is waiting", async () => {
  signedIn({ ...ME, is_admin: true, pending_approvals: 0 });
  render(<App />);
  expect(await screen.findAllByRole("link", { name: "Admin" })).toHaveLength(2);
});

test("shell: run status from the last and next update", async () => {
  const now = Date.now();
  signedIn({
    ...ME,
    last_updated_at: new Date(now - 14 * 3600000 - 60000).toISOString(),
    next_run_at: new Date(now + 32 * 3600000 + 60000).toISOString(),
  });
  render(<App />);
  const status = await screen.findByTestId("run-status");
  expect(status.textContent).toBe("Updated 14h ago · next in 32h");
});

test("shell: account menu shows the email, How it works and Log out", async () => {
  signedIn();
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Account menu" }));
  expect(screen.getByText("a@b.co")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "How it works" })).toHaveAttribute("href", "/how-it-works");
  expect(screen.getByRole("button", { name: "Log out" })).toBeInTheDocument();
  expect(document.querySelector("footer")).toBeNull();
});

test("shell: boot shows the top bar and a busy skeleton, not a blank page", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => new Promise(() => {})),
  );
  render(<App />);
  expect(screen.getByRole("banner")).toHaveTextContent("Lighthouse");
  expect(screen.getByRole("main")).toHaveAttribute("aria-busy", "true");
  expect(screen.getByText("Loading…")).toBeInTheDocument();
});

test("shell: every page sets its document title", async () => {
  signedIn();
  render(<App />);
  await waitFor(() => expect(document.title).toBe("Jobs · Lighthouse"));
  fireEvent.click(
    within(screen.getAllByRole("navigation", { name: "Main" })[0]).getByRole("link", { name: "Settings" }),
  );
  await waitFor(() => expect(document.title).toBe("Settings · Lighthouse"));
});

test("shell: signed-out pages set their titles too", async () => {
  history.replaceState({}, "", "/login");
  mockFetch(() => ({ status: 401 }));
  render(<App />);
  await screen.findByRole("heading", { name: "Log in" });
  expect(document.title).toBe("Log in · Lighthouse");
  expect(screen.queryAllByRole("navigation", { name: "Main" })).toHaveLength(0);
});

test("shell: the page container wraps every page in one main landmark", async () => {
  signedIn();
  render(<App />);
  await screen.findByRole("heading", { name: "Jobs" });
  expect(screen.getAllByRole("main")).toHaveLength(1);
  expect(screen.getByRole("main")).toHaveClass("page");
});

// ---- session states ----

test("session expiry: login says so and returns to the page and query the person was on", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    history.replaceState({}, "", "/settings?from=test");
    let expired = false;
    let loggedIn = true;
    mockFetch((method, path) => {
      if (path === "/api/session/extend") return expired ? { status: 401 } : { status: 204 };
      if (path === "/api/me") return loggedIn ? { status: 200, body: ME } : { status: 401 };
      if (method === "POST" && path === "/api/auth/login") {
        loggedIn = true;
        return { status: 200, body: {} };
      }
      return { status: 200, body: [] };
    });
    render(<App />);
    await screen.findAllByRole("link", { name: "Settings" });
    expired = true;
    loggedIn = false;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000);
    });
    await screen.findByRole("heading", { name: "Log in" });
    expect(location.pathname).toBe("/login");
    expect(screen.getByText("Your session expired. Log in again to continue.")).toBeInTheDocument();
    expired = false;
    fireEvent.input(screen.getByLabelText("Email"), { target: { value: "a@b.co" } });
    fireEvent.input(screen.getByLabelText("Password"), { target: { value: "password123" } });
    fireEvent.click(screen.getByRole("button", { name: "Log in" }));
    await waitFor(() => expect(location.pathname + location.search).toBe("/settings?from=test"));
  } finally {
    vi.useRealTimers();
  }
});

test("a first visit to a deep link goes to login without the expiry notice, then back to the link", async () => {
  history.replaceState({}, "", "/settings");
  let loggedIn = false;
  mockFetch((method, path) => {
    if (path === "/api/me") return loggedIn ? { status: 200, body: ME } : { status: 401 };
    if (method === "POST" && path === "/api/auth/login") {
      loggedIn = true;
      return { status: 200, body: {} };
    }
    return { status: 200, body: [] };
  });
  render(<App />);
  await screen.findByRole("heading", { name: "Log in" });
  expect(screen.queryByText(/session expired/)).toBeNull();
  fireEvent.input(screen.getByLabelText("Email"), { target: { value: "a@b.co" } });
  fireEvent.input(screen.getByLabelText("Password"), { target: { value: "password123" } });
  fireEvent.click(screen.getByRole("button", { name: "Log in" }));
  await waitFor(() => expect(location.pathname).toBe("/settings"));
});

test("logging out does not show the expiry notice", async () => {
  mockFetch((_m, path) => (path === "/api/me" ? { status: 200, body: ME } : { status: 204 }));
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Account menu" }));
  fireEvent.click(screen.getByRole("button", { name: "Log out" }));
  await screen.findByRole("heading", { name: "Log in" });
  expect(location.search).toBe("");
  expect(screen.queryByText(/session expired/)).toBeNull();
});

test("login ignores a return target on another site", async () => {
  history.replaceState({}, "", "/login?next=%2F%2Fevil.example%2Fx");
  let loggedIn = false;
  mockFetch((method, path) => {
    if (path === "/api/me") return loggedIn ? { status: 200, body: ME } : { status: 401 };
    if (method === "POST" && path === "/api/auth/login") {
      loggedIn = true;
      return { status: 200, body: {} };
    }
    return { status: 200, body: [] };
  });
  render(<App />);
  fireEvent.input(await screen.findByLabelText("Email"), { target: { value: "a@b.co" } });
  fireEvent.input(screen.getByLabelText("Password"), { target: { value: "password123" } });
  fireEvent.click(screen.getByRole("button", { name: "Log in" }));
  await waitFor(() => expect(location.pathname + location.search).toBe("/"));
});
