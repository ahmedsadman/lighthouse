import { expect, test } from "vitest";
import { ApiError, humanError } from "./api";

test("human error messages never show raw status text", () => {
  expect(humanError(new TypeError("Failed to fetch"), "load your jobs")).toBe(
    "Couldn't load your jobs. Check your connection and try again.",
  );
  expect(humanError(new ApiError(500, "Internal Server Error"), "load your jobs")).toBe(
    "Couldn't load your jobs: something went wrong on the server. Try again in a minute.",
  );
  expect(humanError(new ApiError(404, "Job not found"), "load this job")).toBe(
    "Couldn't load this job: it's no longer in your list.",
  );
  expect(humanError(new ApiError(422, "min_yoe too large"), "save")).toBe("Couldn't save: min_yoe too large");
  expect(humanError(new ApiError(400, "Bad Request"), "save")).toBe("Couldn't save. Try again.");
});
