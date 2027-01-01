import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { loginPath, returnTarget, safeReturnPath, startSessionKeepAlive } from "./session";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

test("keepalive calls once on mount and every 60s", async () => {
  const extend = vi.fn().mockResolvedValue(undefined);
  const stop = startSessionKeepAlive(extend);
  expect(extend).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(60_000);
  expect(extend).toHaveBeenCalledTimes(2);
  await vi.advanceTimersByTimeAsync(60_000);
  expect(extend).toHaveBeenCalledTimes(3);
  stop();
  await vi.advanceTimersByTimeAsync(180_000);
  expect(extend).toHaveBeenCalledTimes(3);
});

test("keepalive survives a rejected extend", async () => {
  const extend = vi.fn().mockRejectedValue(new Error("boom"));
  const stop = startSessionKeepAlive(extend);
  await vi.advanceTimersByTimeAsync(60_000);
  expect(extend).toHaveBeenCalledTimes(2);
  stop();
});

// ---- return after login ----

test("safeReturnPath keeps same-origin paths with their query", () => {
  expect(safeReturnPath("/settings")).toBe("/settings");
  expect(safeReturnPath("/?kind=remote&job=12")).toBe("/?kind=remote&job=12");
  expect(safeReturnPath("/admin#users")).toBe("/admin#users");
});

test("safeReturnPath refuses anything that could leave the site", () => {
  for (const raw of [
    null,
    undefined,
    "",
    "settings",
    "https://evil.example/",
    "//evil.example/x",
    "/\\evil.example",
    "\\\\evil.example",
    "/\t/evil.example",
    "javascript:alert(1)",
    " /settings",
  ]) {
    expect(safeReturnPath(raw)).toBeNull();
  }
});

test("safeReturnPath never returns to the login or register pages", () => {
  expect(safeReturnPath("/login")).toBeNull();
  expect(safeReturnPath("/login?next=%2Fsettings")).toBeNull();
  expect(safeReturnPath("/register")).toBeNull();
});

test("loginPath carries the page to return to and the expired flag", () => {
  expect(loginPath("/", false)).toBe("/login");
  expect(loginPath("/", true)).toBe("/login?expired=1");
  expect(loginPath("/settings", false)).toBe("/login?next=%2Fsettings");
  expect(loginPath("/?kind=remote&job=12", true)).toBe("/login?expired=1&next=%2F%3Fkind%3Dremote%26job%3D12");
  expect(loginPath("//evil.example", true)).toBe("/login?expired=1");
});

test("returnTarget reads ?next= safely, defaulting to the Jobs page", () => {
  expect(returnTarget("?expired=1&next=%2Fsettings%3Fx%3D1")).toBe("/settings?x=1");
  expect(returnTarget("?next=https%3A%2F%2Fevil.example")).toBe("/");
  expect(returnTarget("")).toBe("/");
  expect(returnTarget(loginPath("/?job=3", true).slice("/login".length))).toBe("/?job=3");
});
