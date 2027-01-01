import { describe, expect, test } from "vitest";
import {
  JobRow,
  countryName,
  emptyListState,
  formatYoe,
  newSinceLabel,
  parseJobsQuery,
  postedLabel,
  remoteScopeText,
  skillsLine,
  toJobsSearch,
  verdict,
  whereLine,
} from "./model";

function row(over: Partial<JobRow> = {}): JobRow {
  return {
    id: 1,
    url: "https://x.test/1",
    posted_at: null,
    posted_at_approx: false,
    title: "Engineer",
    extra_roles: 0,
    company: "Acme",
    location: "",
    match_kind: "relocation",
    badge: "relocation",
    remote_label: null,
    requirements: [],
    yoe_min: null,
    yoe_max: null,
    source: "greenhouse",
    source_label: "Greenhouse",
    viewed: false,
    closed: false,
    new: false,
    place: null,
    locations_count: 0,
    work_mode: null,
    remote_scope_type: null,
    remote_scope_count: 0,
    ...over,
  };
}

const LONDON = { city: "London", country: "GB" };

describe("verdict", () => {
  test("visa sponsored with the place", () => {
    expect(verdict(row({ badge: "relocation_visa", place: LONDON, locations_count: 1 }), "BD")).toEqual({
      kind: "visa",
      text: "Visa sponsored · London, UK",
    });
  });

  test("relocation support with the place", () => {
    expect(verdict(row({ place: LONDON, locations_count: 1 }), null)).toEqual({
      kind: "reloc",
      text: "Relocation support · London, UK",
    });
  });

  test("more locations are counted, never listed", () => {
    expect(verdict(row({ place: LONDON, locations_count: 4 }), null).text).toBe("Relocation support · London, UK +3");
  });

  test("relocation without a location", () => {
    expect(verdict(row(), null).text).toBe("Relocation support");
    expect(verdict(row({ place: { city: null, country: "DE" }, locations_count: 1 }), null).text).toBe(
      "Relocation support · Germany",
    );
  });

  test("remote worldwide", () => {
    expect(verdict(row({ match_kind: "remote", badge: "worldwide", remote_label: "worldwide" }), "BD")).toEqual({
      kind: "remote",
      text: "Remote · worldwide",
    });
  });

  test("remote in your region names the residence", () => {
    const r = row({
      match_kind: "remote",
      badge: "your_region",
      remote_label: "your_region",
      remote_scope_type: "countries",
      remote_scope_count: 2,
    });
    expect(verdict(r, "BD")).toEqual({ kind: "remote", text: "Remote · open to Bangladesh" });
  });

  test("remote in a long country list counts the countries", () => {
    const r = row({
      match_kind: "remote",
      badge: "your_region",
      remote_label: "your_region",
      remote_scope_type: "countries",
      remote_scope_count: 42,
    });
    expect(verdict(r, "BD")).toEqual({ kind: "remote", text: "Remote · 42 countries incl. Bangladesh" });
  });

  test("remote in your region by region or time zone", () => {
    const r = row({
      match_kind: "remote",
      badge: "your_region",
      remote_label: "your_region",
      remote_scope_type: "regions",
      remote_scope_count: 5,
    });
    expect(verdict(r, "DE").text).toBe("Remote · open to Germany");
  });

  test("remote in your region without a residence is not a verdict", () => {
    const r = row({
      match_kind: "remote",
      badge: "your_region",
      remote_label: "your_region",
      remote_scope_type: "countries",
      remote_scope_count: 3,
    });
    expect(verdict(r, null)).toEqual({ kind: "unknown", text: "Remote · some countries only" });
  });

  test("remote scope not stated is unknown", () => {
    expect(verdict(row({ match_kind: "remote", badge: "unspecified", remote_label: "unspecified" }), "BD")).toEqual({
      kind: "unknown",
      text: "Remote · where not stated",
    });
  });
});

test("country names: short forms for the verdict line, full names elsewhere", () => {
  expect(countryName("GB", true)).toBe("UK");
  expect(countryName("US", true)).toBe("USA");
  expect(countryName("GB")).toBe("United Kingdom");
  expect(countryName("bd")).toBe("Bangladesh");
  expect(countryName("XX")).toBe("XX");
  expect(countryName(null)).toBe("");
});

test("where line: company, first location and work mode", () => {
  expect(whereLine([LONDON], "hybrid")).toBe("London, United Kingdom · Hybrid");
  expect(whereLine([LONDON, { city: null, country: "DE" }, { city: "Paris", country: "FR" }], "onsite")).toBe(
    "London, United Kingdom +2 more · On-site",
  );
  expect(whereLine([], "remote")).toBe("Remote");
  const many = Array.from({ length: 42 }, () => ({ city: null, country: "DE" }));
  expect(whereLine(many, "remote")).toBe("42 countries · Remote");
  expect(whereLine([], null)).toBe("");
});

test("remote scope text", () => {
  expect(remoteScopeText("worldwide", [])).toBe("Anywhere in the world");
  expect(remoteScopeText("countries", ["DE", "FR"])).toBe("Germany · France");
  expect(remoteScopeText("regions", ["europe", "north_america", "emea"])).toBe("Europe · North America · EMEA");
  expect(
    remoteScopeText("timezones", [
      [-5, 3],
      [1, 1],
    ]),
  ).toBe("UTC−5 to UTC+3 · UTC+1");
  expect(remoteScopeText("unspecified", [])).toBe("Not stated in the posting");
  expect(remoteScopeText(null, [])).toBe("");
});

test("skills line keeps three items at most", () => {
  expect(skillsLine([])).toBe("");
  expect(skillsLine(["Python", "Go", "Rust"])).toBe("Python · Go · Rust");
  expect(skillsLine(["Python", "PyTorch", "Go", "Rust", "C", "Java"])).toBe("Python · PyTorch · +4 skills");
});

test("years of experience", () => {
  expect(formatYoe(5, null)).toBe("5+ yrs");
  expect(formatYoe(3, 5)).toBe("3–5 yrs");
  expect(formatYoe(null, 3)).toBe("≤3 yrs");
  expect(formatYoe(2, 2)).toBe("2 yrs");
  expect(formatYoe(1, 1)).toBe("1 yr");
  expect(formatYoe(null, null)).toBe("");
  expect(formatYoe(5, null, true)).toBe("5+ years");
  expect(formatYoe(1, 1, true)).toBe("1 year");
});

describe("posted label", () => {
  const now = new Date(2027, 0, 6, 15, 0).getTime(); // a Wednesday afternoon, local time
  const at = (d: number, h = 9) => new Date(2027, 0, d, h, 0).toISOString();
  test("calendar days in local time", () => {
    expect(postedLabel(at(6), false, now)).toBe("Today");
    expect(postedLabel(at(5, 23), false, now)).toBe("Yesterday");
    expect(postedLabel(at(2), false, now)).toBe("4 days ago");
    expect(postedLabel("2026-12-20T10:00:00Z", false, now)).toBe("Dec 20");
  });
  test("approximate dates say when Lighthouse found the job", () => {
    expect(postedLabel(at(6), true, now)).toBe("Found today");
    expect(postedLabel(at(2), true, now)).toBe("Found 4 days ago");
    expect(postedLabel("2026-12-20T10:00:00Z", true, now)).toBe("Found Dec 20");
  });
  test("missing or invalid", () => {
    expect(postedLabel(null, false, now)).toBe("");
    expect(postedLabel("garbage", false, now)).toBe("");
  });
});

test("new since: weekday within a week, date before", () => {
  const now = new Date(2027, 0, 6, 15, 0).getTime();
  expect(newSinceLabel(new Date(2027, 0, 5, 3, 0).toISOString(), now)).toBe("Tue");
  expect(newSinceLabel(new Date(2027, 0, 6, 3, 0).toISOString(), now)).toBe("today");
  expect(newSinceLabel(new Date(2026, 11, 20, 3, 0).toISOString(), now)).toBe("Dec 20");
  expect(newSinceLabel(null, now)).toBe(null);
});

describe("jobs query", () => {
  test("parses kind, hide seen, search and the selected job", () => {
    expect(parseJobsQuery({ kind: "abroad", seen: "hide", q: " python ", job: "12" })).toEqual({
      kind: "relocation",
      hideSeen: true,
      q: " python ",
      job: 12,
    });
    expect(parseJobsQuery({})).toEqual({ kind: "all", hideSeen: false, q: "", job: null });
    expect(parseJobsQuery({ kind: "bogus", job: "x" })).toEqual({ kind: "all", hideSeen: false, q: "", job: null });
  });
  test("without a kind in the URL, the kind follows the person's focus", () => {
    expect(parseJobsQuery({}, "relocation").kind).toBe("relocation");
    expect(parseJobsQuery({}, "remote").kind).toBe("remote");
    expect(parseJobsQuery({}, "both").kind).toBe("all");
    expect(parseJobsQuery({ kind: "bogus" }, "remote").kind).toBe("remote");
  });
  test("a kind in the URL wins over the focus, including an explicit all", () => {
    expect(parseJobsQuery({ kind: "all" }, "remote").kind).toBe("all");
    expect(parseJobsQuery({ kind: "remote" }, "relocation").kind).toBe("remote");
    expect(parseJobsQuery({ kind: "abroad" }, "remote").kind).toBe("relocation");
  });
  test("builds the search string, leaving defaults out", () => {
    expect(toJobsSearch({ kind: "all", hideSeen: false, q: "", job: null })).toBe("");
    expect(toJobsSearch({ kind: "remote", hideSeen: true, q: "data eng", job: 3 })).toBe(
      "?kind=remote&seen=hide&q=data+eng&job=3",
    );
    expect(toJobsSearch({ kind: "relocation", hideSeen: false, q: "  ", job: null })).toBe("?kind=abroad");
  });
  test("the focus's own kind is the default and left out; other kinds, all included, are written", () => {
    const base = { hideSeen: false, q: "", job: null };
    expect(toJobsSearch({ ...base, kind: "remote" }, "remote")).toBe("");
    expect(toJobsSearch({ ...base, kind: "relocation" }, "relocation")).toBe("");
    expect(toJobsSearch({ ...base, kind: "all" }, "remote")).toBe("?kind=all");
    expect(toJobsSearch({ ...base, kind: "relocation" }, "remote")).toBe("?kind=abroad");
    expect(toJobsSearch({ ...base, kind: "all" }, "both")).toBe("");
  });
  test("parse and build round-trip for every focus", () => {
    for (const focus of ["relocation", "remote", "both"] as const) {
      for (const kind of ["all", "relocation", "remote"] as const) {
        const s = { kind, hideSeen: false, q: "", job: null };
        const query = Object.fromEntries(new URLSearchParams(toJobsSearch(s, focus)));
        expect(parseJobsQuery(query, focus)).toEqual(s);
      }
    }
  });
});

describe("empty list state", () => {
  const q = (o: object = {}) => ({ kind: "all" as const, hideSeen: false, q: "", job: null, ...o });
  test("no filters and no minimum experience: no matches yet", () => {
    expect(emptyListState(q(), "both", null)).toBe("none");
    expect(emptyListState(q(), "both", 3)).toBe("filtered");
  });
  test("only hide seen on the default view: caught up, also when the kind comes from the focus", () => {
    expect(emptyListState(q({ hideSeen: true }), "both", null)).toBe("caught-up");
    expect(emptyListState(q({ hideSeen: true, kind: "remote" }), "remote", null)).toBe("caught-up");
    expect(emptyListState(q({ hideSeen: true, kind: "relocation" }), "relocation", 2)).toBe("caught-up");
    expect(emptyListState(q({ hideSeen: true, kind: "all" }), "remote", null)).toBe("caught-up");
  });
  test("a kind other than the focus's, or a search, is a filter", () => {
    expect(emptyListState(q({ hideSeen: true, kind: "relocation" }), "remote", null)).toBe("filtered");
    expect(emptyListState(q({ hideSeen: true, q: " go " }), "both", null)).toBe("filtered");
    expect(emptyListState(q({ kind: "remote" }), "remote", null)).toBe("filtered");
  });
});
