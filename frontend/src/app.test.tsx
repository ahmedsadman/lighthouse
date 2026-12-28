import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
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
