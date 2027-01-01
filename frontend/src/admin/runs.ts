/** Run records from the admin API and the plain-words summaries the Runs tab shows. */

export interface SourceStats {
  fetched?: number;
  new_or_changed?: number;
  matched?: number;
  errors?: number;
  rate_limited?: number;
  described?: number; // only sources that fetch descriptions on demand (Greenhouse)
  describe_errors?: number;
  seconds?: number;
}
export interface RunBoards {
  dataset?: string;
  dataset_error?: string;
  discovered?: number;
}
export interface RunLlm {
  calls: number;
  tokens_reasoning: number;
  tokens_cached: number;
  providers: Record<string, number>;
}
export interface RunDetails {
  funnel?: Record<string, number>;
  sources?: Record<string, SourceStats>;
  boards?: RunBoards;
  llm?: RunLlm;
}
export interface Run {
  id: number;
  trigger: string;
  status: string;
  queued_at: string;
  started_at: string | null;
  duration_seconds: number | null;
  jobs_fetched: number | null;
  jobs_classified: number | null;
  tokens_in: number | null;
  tokens_out: number | null;
  cost_usd: number | null;
  details: RunDetails | null;
  error_summary: string | null;
}
export interface BoardStats {
  active: number;
  total: number;
  by_origin: { dataset: number; manual: number; discovered: number };
  dataset_checked_at: string | null;
  dataset_changed_at: string | null;
  dataset_stale: boolean;
}
export interface Stats {
  next_run_at: string | null;
  interval_hours: number;
  spend_30d_usd: number;
  runs_30d: number;
  jobs_stored: number;
  boards?: BoardStats;
  source_labels?: Record<string, string>;
}

export type Tone = "ok" | "warn" | "bad" | "busy";

export const num = (n: number | null | undefined) => (n == null ? "—" : n.toLocaleString("en-US"));
const plural = (n: number, one: string, many = `${one}s`) => `${num(n)} ${n === 1 ? one : many}`;

/** "512k", "1.2M": token counts for the table. */
export function compact(n: number | null): string {
  if (n == null) return "—";
  if (n >= 1_000_000) return `${+(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1000) return `${Math.round(n / 1000)}k`;
  return String(n);
}

/** "$0.071" under ten cents (single runs are cheap), "$0.41" or "$12.35" above. */
export function costText(usd: number | null | undefined): string {
  if (usd == null) return "—";
  return `$${usd > 0 && usd < 0.1 ? usd.toFixed(3) : usd.toFixed(2)}`;
}

export function sourceName(key: string, labels: Record<string, string> | undefined): string {
  return labels?.[key] ?? key;
}

function fetchErrors(run: Run): number {
  return Object.values(run.details?.sources ?? {}).reduce((n, s) => n + (s.errors ?? 0), 0);
}

const STATUS: Record<string, [string, Tone]> = {
  ok: ["OK", "ok"],
  partial: ["Partial", "warn"],
  failed: ["Failed", "bad"],
  running: ["Running", "busy"],
  queued: ["Queued", "busy"],
};

/** The status in words, with fetch errors counted: a run with errors is never just "OK". */
export function runHealth(run: Run): { label: string; tone: Tone; errors: number } {
  const [word, base] = STATUS[run.status] ?? [run.status, "ok"];
  const errors = fetchErrors(run);
  if (!errors || base === "busy") return { label: word, tone: base, errors };
  return { label: `${word} · ${plural(errors, "fetch error")}`, tone: base === "ok" ? "warn" : base, errors };
}

/** What went wrong, one plain line each: the run's own summary, per-source errors, the boards dataset. */
export function runProblems(run: Run, labels: Record<string, string> | undefined): string[] {
  const out: string[] = [];
  if (run.error_summary && (run.status === "partial" || run.status === "failed")) out.push(run.error_summary);
  for (const [key, s] of Object.entries(run.details?.sources ?? {})) {
    const name = sourceName(key, labels);
    if (s.errors) {
      const limited = s.rate_limited ? `, ${num(s.rate_limited)} still rate-limited after retries` : "";
      out.push(`${name}: ${plural(s.errors, "fetch error")}${limited}`);
    }
    if (s.describe_errors) out.push(`${name}: ${plural(s.describe_errors, "job description")} couldn't be fetched`);
  }
  const b = run.details?.boards;
  if (b?.dataset_error) out.push(`Company boards dataset: ${b.dataset_error}`);
  return out;
}

export interface FunnelStep {
  key: string;
  label: string;
  value: number;
  side: string | null;
}

const STAGES: [string, string][] = [
  ["fetched", "fetched"],
  ["new_or_changed", "new or changed"],
  ["title_match", "title match"],
  ["gate_passed", "passed keyword gate"],
  ["classified", "classified"],
  ["new_user_rows", "new for users"],
];

/** The funnel's main stages; what leaves or joins the flow (skipped, retried, reused) rides alongside. */
export function funnelSteps(f: Record<string, number> | undefined): FunnelStep[] {
  if (!f) return [];
  const side: Record<string, string | null> = {
    new_or_changed: f.unchanged ? `${num(f.unchanged)} unchanged, skipped` : null,
    title_match: f.retried ? `+${num(f.retried)} retried from earlier runs` : null,
    classified: f.dup_reused ? `${plural(f.dup_reused, "duplicate")} reused` : null,
    new_user_rows: f.users_with_new != null ? `for ${plural(f.users_with_new, "user")}` : null,
  };
  return STAGES.filter(([k]) => f[k] != null).map(([key, label]) => ({
    key,
    label,
    value: f[key],
    side: side[key] ?? null,
  }));
}

export interface TrendPoint {
  id: number;
  when: string | null;
  cost: number | null;
  newJobs: number | null;
}

/** The last `n` finished runs, oldest first, for the cost and new-jobs trend (eight bars leave room for a date and a
 * value on each). */
export function trendRuns(runs: Run[], n = 8): TrendPoint[] {
  return runs
    .filter((r) => r.status === "ok" || r.status === "partial" || r.status === "failed")
    .slice(0, n)
    .reverse()
    .map((r) => ({
      id: r.id,
      when: r.started_at,
      cost: r.cost_usd,
      newJobs: r.details?.funnel?.new_user_rows ?? null,
    }));
}
