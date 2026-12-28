import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { startSessionKeepAlive } from "./session";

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
