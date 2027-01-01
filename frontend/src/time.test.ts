import { expect, test } from "vitest";
import { runStatus } from "./time";

const NOW = Date.parse("2027-01-01T12:00:00Z");
const h = (n: number) => new Date(NOW + n * 3600000).toISOString();

test("run status: last update and next update", () => {
  expect(runStatus(h(-14), h(32), NOW)).toEqual(["Updated 14h ago", "next in 32h"]);
});

test("run status: days once past a day", () => {
  expect(runStatus(h(-50), h(2), NOW)).toEqual(["Updated 2d ago", "next in 2h"]);
});

test("run status: just now under a minute", () => {
  expect(runStatus(new Date(NOW - 20000).toISOString(), null, NOW)).toEqual(["Updated just now"]);
});

test("run status: never updated", () => {
  expect(runStatus(null, h(5), NOW)).toEqual(["Next update in 5h"]);
});

test("run status: nothing known or invalid dates", () => {
  expect(runStatus(null, null, NOW)).toEqual([]);
  expect(runStatus("nope", "nope", NOW)).toEqual([]);
});

test("run status: an overdue next run reads as under an hour", () => {
  expect(runStatus(h(-49), h(-1), NOW)).toEqual(["Updated 2d ago", "next in <1h"]);
});

test("durations read as hours and minutes", async () => {
  const { formatDuration } = await import("./time");
  expect(formatDuration(4740)).toBe("1h 19m");
  expect(formatDuration(3600)).toBe("1h 0m");
  expect(formatDuration(3599)).toBe("1h 0m");
  expect(formatDuration(862)).toBe("14m");
  expect(formatDuration(85)).toBe("1m");
  expect(formatDuration(42)).toBe("42s");
  expect(formatDuration(0.4)).toBe("0s");
  expect(formatDuration(null)).toBe("—");
});
