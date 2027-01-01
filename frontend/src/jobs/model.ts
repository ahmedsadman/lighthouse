/** Jobs: API shapes and the pure wording the list and the detail pane share. */

export interface Place {
  city: string | null;
  /** ISO-2 */
  country: string | null;
}

export interface JobRow {
  id: number;
  url: string;
  posted_at: string | null;
  posted_at_approx: boolean;
  title: string;
  extra_roles: number;
  company: string;
  location: string;
  match_kind: string;
  badge: string;
  remote_label: string | null;
  requirements: string[];
  yoe_min: number | null;
  yoe_max: number | null;
  source: string;
  source_label: string;
  viewed: boolean;
  closed: boolean;
  new: boolean;
  /** The location to show: a target location when one matches. */
  place: Place | null;
  locations_count: number;
  work_mode: string | null;
  remote_scope_type: string | null;
  remote_scope_count: number;
}

export interface JobsPage {
  items: JobRow[];
  total: number;
  new_count: number;
  new_since: string | null;
}

export interface JobDetail {
  id: number;
  url: string;
  titles: string[];
  company: string;
  locations: Place[];
  location_raw: string | null;
  work_mode: string | null;
  remote_scope_type: string | null;
  remote_scope_values: unknown[];
  evidence: { relocation: string | null; visa: string | null; listed_with_visa?: boolean };
  visa_sponsorship: string | null;
  relocation_support: boolean | null;
  requirements: string[];
  yoe_min: number | null;
  yoe_max: number | null;
  source: string;
  source_label: string;
  posted_at: string | null;
  posted_at_approx: boolean;
  match_kind: string;
  badge: string;
  remote_label: string | null;
  viewed: boolean;
  closed: boolean;
  new: boolean;
}

export type VerdictKind = "visa" | "reloc" | "remote" | "unknown";

export interface Verdict {
  kind: VerdictKind;
  text: string;
}

// ─── countries and places ──

const SHORT: Record<string, string> = { GB: "UK", US: "USA", AE: "UAE" };

let regionNames: Intl.DisplayNames | null | undefined;

/** "United Kingdom" (or "UK" when `short`); the code itself when unknown; "" for none. */
export function countryName(code: string | null | undefined, short = false): string {
  const c = (code ?? "").trim().toUpperCase();
  if (!c) return "";
  if (short && SHORT[c]) return SHORT[c];
  if (regionNames === undefined) {
    try {
      regionNames = new Intl.DisplayNames(["en"], { type: "region", fallback: "none" });
    } catch {
      regionNames = null;
    }
  }
  try {
    return regionNames?.of(c) ?? c;
  } catch {
    return c;
  }
}

export function placeName(p: Place, short = false): string {
  return [p.city, countryName(p.country, short)].filter(Boolean).join(", ");
}

const MODES: Record<string, string> = { onsite: "On-site", hybrid: "Hybrid", remote: "Remote" };

/** "London, United Kingdom +2 more · Hybrid" or "42 countries · Remote": a summary and the work mode, never the
 * whole list. */
export function whereLine(locations: Place[], workMode: string | null): string {
  const parts: string[] = [];
  if (locations.length > 3 && locations.every((p) => !p.city)) parts.push(`${locations.length} countries`);
  else if (locations.length)
    parts.push(placeName(locations[0]) + (locations.length > 1 ? ` +${locations.length - 1} more` : ""));
  if (workMode && MODES[workMode]) parts.push(MODES[workMode]);
  return parts.join(" · ");
}

// ─── verdict ──

/** Lists longer than this read as a count ("42 countries incl. Bangladesh"). */
const LONG_LIST = 3;

export function verdict(job: JobRow, residence: string | null): Verdict {
  if (job.match_kind === "relocation") {
    const visa = job.badge === "relocation_visa";
    const label = visa ? "Visa sponsored" : "Relocation support";
    const where = job.place ? placeName(job.place, true) : "";
    const more = job.place && job.locations_count > 1 ? ` +${job.locations_count - 1}` : "";
    return { kind: visa ? "visa" : "reloc", text: where ? `${label} · ${where}${more}` : label };
  }
  const label = job.remote_label ?? job.badge;
  if (label === "worldwide") return { kind: "remote", text: "Remote · worldwide" };
  if (label === "your_region") {
    if (!residence) return { kind: "unknown", text: "Remote · some countries only" };
    const home = countryName(residence, true);
    if (job.remote_scope_type === "countries" && job.remote_scope_count > LONG_LIST) {
      return { kind: "remote", text: `Remote · ${job.remote_scope_count} countries incl. ${home}` };
    }
    return { kind: "remote", text: `Remote · open to ${home}` };
  }
  return { kind: "unknown", text: "Remote · where not stated" };
}

const REGIONS: Record<string, string> = {
  europe: "Europe",
  eu: "EU",
  eea: "EEA",
  schengen: "Schengen area",
  emea: "EMEA",
  americas: "Americas",
  north_america: "North America",
  latin_america: "Latin America",
  apac: "APAC",
  asia: "Asia",
  middle_east: "Middle East",
  africa: "Africa",
  oceania: "Oceania",
};

function utc(n: number): string {
  if (n === 0) return "UTC";
  const abs = Math.abs(n);
  const h = Math.floor(abs);
  const m = Math.round((abs - h) * 60);
  return `UTC${n < 0 ? "−" : "+"}${h}${m ? `:${String(m).padStart(2, "0")}` : ""}`;
}

/** Where a remote job may be done from, in words. */
export function remoteScopeText(type: string | null, values: unknown[]): string {
  switch (type) {
    case "worldwide":
      return "Anywhere in the world";
    case "countries":
      return values
        .filter((v): v is string => typeof v === "string")
        .map((c) => countryName(c))
        .join(" · ");
    case "regions":
      return values
        .filter((v): v is string => typeof v === "string")
        .map((r) => REGIONS[r] ?? r)
        .join(" · ");
    case "timezones":
      return values
        .filter(
          (v): v is [number, number] => Array.isArray(v) && v.length === 2 && v.every((n) => typeof n === "number"),
        )
        .map(([lo, hi]) => (lo === hi ? utc(lo) : `${utc(lo)} to ${utc(hi)}`))
        .join(" · ");
    case "unspecified":
      return "Not stated in the posting";
    default:
      return "";
  }
}

// ─── meta line ──

/** "Python · PyTorch · +4 skills": three items at most. */
export function skillsLine(reqs: string[]): string {
  if (reqs.length <= 3) return reqs.join(" · ");
  return [...reqs.slice(0, 2), `+${reqs.length - 2} skills`].join(" · ");
}

/** "5+ yrs" ("5+ years" when `long`); "" when not stated. */
export function formatYoe(min: number | null, max: number | null, long = false): string {
  const unit = (n: number) => (long ? (n === 1 ? "year" : "years") : n === 1 ? "yr" : "yrs");
  if (min !== null && max !== null) return min === max ? `${min} ${unit(min)}` : `${min}–${max} ${unit(2)}`;
  if (min !== null) return `${min}+ ${unit(2)}`;
  if (max !== null) return `≤${max} ${unit(max)}`;
  return "";
}

const DAY = 24 * 3600000;

function localDay(t: number): number {
  const d = new Date(t);
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

function daysAgo(t: number, now: number): number {
  return Math.round((localDay(now) - localDay(t)) / DAY);
}

function shortDate(t: number): string {
  return new Date(t).toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

/** "Today" / "Yesterday" / "4 days ago" / "Dec 20"; approximate dates (no date on the posting) read "Found …". */
export function postedLabel(iso: string | null, approx: boolean, now = Date.now()): string {
  if (!iso) return "";
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return "";
  const days = daysAgo(t, now);
  let text: string;
  if (days <= 0) text = "today";
  else if (days === 1) text = "yesterday";
  else if (days < 7) text = `${days} days ago`;
  else text = shortDate(t);
  if (approx) return `Found ${text}`;
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** "Tue" within the last week, "today", else "Dec 20"; null when unknown. */
export function newSinceLabel(iso: string | null, now = Date.now()): string | null {
  if (!iso) return null;
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return null;
  const days = daysAgo(t, now);
  if (days <= 0) return "today";
  if (days < 7) return new Date(t).toLocaleDateString("en-US", { weekday: "short" });
  return shortDate(t);
}

// ─── URL state ──

export type Kind = "all" | "relocation" | "remote";

/** What a person is looking for (Settings); the Jobs page's kind filter defaults to it. */
export type Focus = "relocation" | "remote" | "both";

export interface JobsQuery {
  kind: Kind;
  hideSeen: boolean;
  q: string;
  /** The selected (desktop) or open (phone) job. */
  job: number | null;
}

const KIND_PARAM: Record<Kind, string> = { all: "all", relocation: "abroad", remote: "remote" };
const FOCUS_KIND: Record<Focus, Kind> = { relocation: "relocation", remote: "remote", both: "all" };

/** The kind shown when the URL names none. */
export function defaultKind(focus: Focus | null | undefined): Kind {
  return FOCUS_KIND[focus ?? "both"] ?? "all";
}

export function parseJobsQuery(query: Record<string, string | undefined>, focus: Focus = "both"): JobsQuery {
  const named = (Object.keys(KIND_PARAM) as Kind[]).find((k) => KIND_PARAM[k] === query.kind);
  const job = Number(query.job);
  return {
    kind: named ?? defaultKind(focus),
    hideSeen: query.seen === "hide",
    q: query.q ?? "",
    job: query.job && Number.isInteger(job) && job > 0 ? job : null,
  };
}

/** Which empty state an empty list shows: "none" (no matches at all yet), "caught-up" (only hiding seen jobs on
 * the default view, whether that is All or the kind the person's focus picks) or "filtered". */
export function emptyListState(s: JobsQuery, focus: Focus, minYoe: number | null): "none" | "caught-up" | "filtered" {
  const q = s.q.trim();
  const defaultView = s.kind === "all" || s.kind === defaultKind(focus);
  if (s.hideSeen && defaultView && !q) return "caught-up";
  if (s.kind !== "all" || s.hideSeen || q || minYoe !== null) return "filtered";
  return "none";
}

/** The URL search for `s`; the focus's own kind is the default and left out (so "All" is written when it isn't). */
export function toJobsSearch(s: JobsQuery, focus: Focus = "both"): string {
  const p = new URLSearchParams();
  if (s.kind !== defaultKind(focus)) p.set("kind", KIND_PARAM[s.kind]);
  if (s.hideSeen) p.set("seen", "hide");
  if (s.q.trim()) p.set("q", s.q.trim());
  if (s.job !== null) p.set("job", String(s.job));
  const out = p.toString();
  return out ? `?${out}` : "";
}
