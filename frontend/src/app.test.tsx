import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { App } from "./app";

function mockFetch(handler: (method: string, path: string) => { status: number; body?: unknown }) {
  const fn = vi.fn(async (path: string, init?: RequestInit) => {
    const { status, body } = handler(init?.method ?? "GET", path);
    return new Response(status === 204 || body === undefined ? null : JSON.stringify(body), { status });
  });
  vi.stubGlobal("fetch", fn);
  return fn;
}

const ME = { id: 1, email: "a@b.co", is_admin: false, status: "approved", residence_country: null, timezone: null, min_yoe: null, citizenships: [], next_run_at: null, last_updated_at: null };

beforeEach(() => history.replaceState({}, "", "/"));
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
  fireEvent.click(screen.getByRole("button", { name: "Register" }));
  await screen.findByText(/your account is waiting for approval/);
  expect(screen.getByRole("link", { name: "Go to log in" })).toHaveAttribute("href", "/login");
});

test("403 shows suspended notice only", async () => {
  mockFetch(() => ({ status: 403, body: { detail: "forbidden" } }));
  render(<App />);
  await screen.findByText(/suspended or rejected/);
  expect(screen.queryByText("Jobs")).toBeNull();
  expect(screen.getByRole("button", { name: "Log out" })).toBeInTheDocument();
});

test("logged-in user sees nav without Admin, and keepalive starts", async () => {
  const fn = mockFetch((_m, path) => (path === "/api/me" ? { status: 200, body: ME } : { status: 204 }));
  render(<App />);
  await screen.findByRole("link", { name: "Settings" });
  expect(screen.queryByRole("link", { name: "Admin" })).toBeNull();
  await waitFor(() => expect(fn).toHaveBeenCalledWith("/api/session/extend", expect.objectContaining({ method: "POST" })));
});

test("admin sees Admin link", async () => {
  mockFetch((_m, path) => (path === "/api/me" ? { status: 200, body: { ...ME, is_admin: true } } : { status: 204 }));
  render(<App />);
  expect(await screen.findByRole("link", { name: "Admin" })).toBeInTheDocument();
});

const extendCalls = (fn: ReturnType<typeof mockFetch>) => fn.mock.calls.filter((c) => c[0] === "/api/session/extend").length;

test("wrong password shows the error and keeps the typed email", async () => {
  history.replaceState({}, "", "/login");
  mockFetch((method, path) => (method === "POST" && path === "/api/auth/login" ? { status: 401, body: { detail: "bad" } } : { status: 401 }));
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
    if (path === "/api/auth/login") { loggedIn = true; return { status: 200, body: {} }; }
    return { status: 204 };
  });
  render(<App />);
  fireEvent.input(await screen.findByLabelText("Email"), { target: { value: "a@b.co" } });
  fireEvent.input(screen.getByLabelText("Password"), { target: { value: "password123" } });
  expect(extendCalls(fn)).toBe(0);
  fireEvent.click(screen.getByRole("button", { name: "Log in" }));
  await screen.findByRole("link", { name: "Settings" });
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
    await screen.findByRole("link", { name: "Settings" });
    await waitFor(() => expect(extendCalls(fn)).toBe(1));
    fireEvent.click(screen.getByRole("button", { name: "Account menu" }));
    fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    await screen.findByRole("heading", { name: "Log in" });
    await act(async () => { await vi.advanceTimersByTimeAsync(180_000); });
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
    await screen.findByRole("link", { name: "Settings" });
    expired = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    await screen.findByRole("heading", { name: "Log in" });
    const n = extendCalls(fn);
    await act(async () => { await vi.advanceTimersByTimeAsync(180_000); });
    expect(extendCalls(fn)).toBe(n);
  } finally {
    vi.useRealTimers();
  }
});

test("/about is reachable when anonymous", async () => {
  history.replaceState({}, "", "/about");
  mockFetch(() => ({ status: 401 }));
  render(<App />);
  await screen.findByRole("heading", { name: "About Lighthouse" });
  expect(location.pathname).toBe("/about");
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
