import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/preact";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { setAuthenticated } from "../api";
import { App } from "../app";

type Reply = { status: number; body?: unknown } | "network";
type Handler = (method: string, path: string, body: unknown) => Reply;
type Extra = (method: string, path: string, body: unknown) => Reply | undefined;

function mockFetch(handler: Handler) {
  const fn = vi.fn(async (path: string, init?: RequestInit) => {
    const res = handler(init?.method ?? "GET", path, init?.body ? JSON.parse(String(init.body)) : undefined);
    if (res === "network") throw new TypeError("Failed to fetch");
    return new Response(res.status === 204 || res.body === undefined ? null : JSON.stringify(res.body), {
      status: res.status,
    });
  });
  vi.stubGlobal("fetch", fn);
  return fn;
}

const posts = (fn: ReturnType<typeof mockFetch>, path: string) =>
  fn.mock.calls.filter((c) => c[0] === path && c[1]?.method === "POST").length;

const anon = (extra?: Extra) =>
  mockFetch((method, path, body) => {
    if (path === "/api/me") return { status: 401 };
    return extra?.(method, path, body) ?? { status: 404 };
  });

beforeEach(() => {
  history.replaceState({}, "", "/login");
  setAuthenticated(false);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// ---- login ----

test("login says what Lighthouse is", async () => {
  anon();
  render(<App />);
  await screen.findByRole("heading", { name: "Log in" });
  const main = screen.getByRole("main");
  expect(main).toHaveTextContent("Lighthouse");
  expect(main).toHaveTextContent(
    "Finds jobs abroad with visa or relocation support, and remote jobs open to where you live.",
  );
  expect(screen.getByRole("link", { name: "Create an account" })).toHaveAttribute("href", "/register");
  expect(screen.getByRole("link", { name: "How it works" })).toHaveAttribute("href", "/how-it-works");
  expect(screen.queryByText(/session expired/)).toBeNull();
  expect(screen.queryByRole("banner")).toBeNull(); // the card's title block carries the wordmark instead of the bar
});

test("login: empty fields get errors under them and nothing is sent", async () => {
  const fn = anon();
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Log in" }));
  const email = screen.getByLabelText("Email");
  expect(email).toHaveAttribute("aria-invalid", "true");
  expect(document.getElementById(email.getAttribute("aria-describedby")!.split(" ").pop()!)).toHaveTextContent(
    "Enter your email.",
  );
  expect(screen.getByLabelText("Password")).toHaveAttribute("aria-invalid", "true");
  expect(screen.getAllByRole("alert").map((a) => a.textContent)).toEqual(["Enter your email.", "Enter your password."]);
  expect(document.activeElement).toBe(email);
  expect(posts(fn, "/api/auth/login")).toBe(0);
});

test("login: a connection failure says so plainly", async () => {
  anon((method, path) => (method === "POST" && path === "/api/auth/login" ? "network" : undefined));
  render(<App />);
  fireEvent.input(await screen.findByLabelText("Email"), { target: { value: "a@b.co" } });
  fireEvent.input(screen.getByLabelText("Password"), { target: { value: "password123" } });
  fireEvent.click(screen.getByRole("button", { name: "Log in" }));
  await screen.findByText("Couldn't log you in. Check your connection and try again.");
});

test("login: too many attempts shows the server's words", async () => {
  anon((method, path) =>
    method === "POST" && path === "/api/auth/login"
      ? { status: 429, body: { detail: "Too many attempts, try again later" } }
      : undefined,
  );
  render(<App />);
  fireEvent.input(await screen.findByLabelText("Email"), { target: { value: "a@b.co" } });
  fireEvent.input(screen.getByLabelText("Password"), { target: { value: "password123" } });
  fireEvent.click(screen.getByRole("button", { name: "Log in" }));
  await screen.findByText("Couldn't log you in: Too many attempts, try again later");
});

test("login with ?expired=1 says the session expired", async () => {
  history.replaceState({}, "", "/login?expired=1&next=%2Fsettings");
  anon();
  render(<App />);
  await screen.findByText("Your session expired. Log in again to continue.");
});

// ---- register ----

test("register says what Lighthouse is, that accounts are approved, and the password rule up front", async () => {
  history.replaceState({}, "", "/register");
  anon();
  render(<App />);
  await screen.findByRole("heading", { name: "Create account" });
  const main = screen.getByRole("main");
  expect(main).toHaveTextContent(
    "Finds jobs abroad with visa or relocation support, and remote jobs open to where you live.",
  );
  expect(main).toHaveTextContent("New accounts are approved by the admin before you can see jobs.");
  const password = screen.getByLabelText("Password");
  const hint = document.getElementById(password.getAttribute("aria-describedby")!.split(" ")[0])!;
  expect(hint).toHaveTextContent("At least 8 characters");
  expect(password).not.toHaveAttribute("aria-invalid");
});

test("register: a short password is flagged on blur and cleared once long enough", async () => {
  history.replaceState({}, "", "/register");
  anon();
  render(<App />);
  const password = await screen.findByLabelText("Password");
  fireEvent.input(password, { target: { value: "short" } });
  expect(screen.queryByRole("alert")).toBeNull(); // not while first typing
  fireEvent.blur(password);
  expect(await screen.findByRole("alert")).toHaveTextContent("Use at least 8 characters (5 so far).");
  expect(password).toHaveAttribute("aria-invalid", "true");
  expect(password.getAttribute("aria-describedby")).toContain("password-err");
  fireEvent.input(password, { target: { value: "longenough" } });
  await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  expect(password).not.toHaveAttribute("aria-invalid");
});

test("register: an invalid email is flagged under the email field", async () => {
  history.replaceState({}, "", "/register");
  anon();
  render(<App />);
  const email = await screen.findByLabelText("Email");
  fireEvent.input(email, { target: { value: "not-an-email" } });
  fireEvent.blur(email);
  expect(await screen.findByRole("alert")).toHaveTextContent("Enter an email address like name@example.com.");
  expect(email).toHaveAttribute("aria-invalid", "true");
});

test("register: submit with problems sends nothing and focuses the first one", async () => {
  history.replaceState({}, "", "/register");
  const fn = anon();
  render(<App />);
  fireEvent.input(await screen.findByLabelText("Email"), { target: { value: "x@y.co" } });
  fireEvent.input(screen.getByLabelText("Password"), { target: { value: "short" } });
  fireEvent.click(screen.getByRole("button", { name: "Create account" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Use at least 8 characters (5 so far).");
  expect(document.activeElement).toBe(screen.getByLabelText("Password"));
  expect(posts(fn, "/api/auth/register")).toBe(0);
});

test("register: an email already in use is reported under the email field", async () => {
  history.replaceState({}, "", "/register");
  anon((method, path) =>
    method === "POST" && path === "/api/auth/register"
      ? { status: 409, body: { detail: "Email already registered" } }
      : undefined,
  );
  render(<App />);
  fireEvent.input(await screen.findByLabelText("Email"), { target: { value: "x@y.co" } });
  fireEvent.input(screen.getByLabelText("Password"), { target: { value: "password123" } });
  fireEvent.click(screen.getByRole("button", { name: "Create account" }));
  const err = await screen.findByRole("alert");
  expect(err).toHaveTextContent("An account with this email already exists. Log in instead.");
  expect(err.id).toBe("email-err");
  expect(screen.getByLabelText("Email")).toHaveAttribute("aria-invalid", "true");
});

test("register: a server fault says so without a status code", async () => {
  history.replaceState({}, "", "/register");
  anon((method, path) => (method === "POST" && path === "/api/auth/register" ? { status: 500 } : undefined));
  render(<App />);
  fireEvent.input(await screen.findByLabelText("Email"), { target: { value: "x@y.co" } });
  fireEvent.input(screen.getByLabelText("Password"), { target: { value: "password123" } });
  fireEvent.click(screen.getByRole("button", { name: "Create account" }));
  await screen.findByText("Couldn't create your account: something went wrong on the server. Try again in a minute.");
});

test("register success explains the approval wait", async () => {
  history.replaceState({}, "", "/register");
  anon((method, path, body) => {
    if (method === "POST" && path === "/api/auth/register") {
      expect(body).toEqual({ email: "x@y.co", password: "password123" });
      return { status: 201, body: { status: "pending" } };
    }
    return undefined;
  });
  render(<App />);
  fireEvent.input(await screen.findByLabelText("Email"), { target: { value: "x@y.co" } });
  fireEvent.input(screen.getByLabelText("Password"), { target: { value: "password123" } });
  fireEvent.click(screen.getByRole("button", { name: "Create account" }));
  await screen.findByText(/your account is waiting for approval/);
  expect(screen.getByRole("link", { name: "Go to log in" })).toHaveAttribute("href", "/login");
});
