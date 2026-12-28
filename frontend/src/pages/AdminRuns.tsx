import { Fragment } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { ApiError, request } from "../api";
import { Notice } from "../components/Notice";

interface SourceStats {
  fetched?: number;
  new_or_changed?: number;
  matched?: number;
  errors?: number;
  seconds?: number;
}
interface RunDetails {
  funnel?: Record<string, number>;
  sources?: Record<string, SourceStats>;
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
interface Stats {
  next_run_at: string | null;
  interval_hours: number;
  spend_30d_usd: number;
  runs_30d: number;
  jobs_stored: number;
}

const POLL_MS = 10_000;
const STATUS: Record<string, [string, string]> = {
  ok: ["ok", "OK"],
  partial: ["pend", "Partial"],
  failed: ["bad", "Failed"],
  running: ["run", "Running"],
  queued: ["run", "Queued"],
};
const FUNNEL: [string, string][] = [
  ["fetched", "fetched"],
  ["unchanged", "unchanged, skipped"],
  ["new_or_changed", "new / changed"],
  ["title_match", "title match"],
  ["retried", "retried"],
  ["gate_passed", "passed keyword gate"],
  ["classified", "classified"],
  ["dup_reused", "dup reused"],
  ["new_user_rows", "new rows for users"],
];

const num = (n: number | null | undefined) => (n == null ? "—" : n.toLocaleString("en-US"));

function compact(n: number | null): string {
  if (n == null) return "—";
  if (n >= 1_000_000) return `${+(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1000) return `${Math.round(n / 1000)}k`;
  return String(n);
}

function duration(s: number | null | undefined): string {
  if (s == null) return "—";
  const t = Math.round(s);
  return `${Math.floor(t / 60)}m ${String(t % 60).padStart(2, "0")}s`;
}

function stamp(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString("en-US", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
}

function RunDetail({ run }: { run: Run }) {
  const funnel = run.details?.funnel;
  const sources = Object.entries(run.details?.sources ?? {});
  if (!funnel && sources.length === 0) {
    return (
      <tr class="detail">
        <td colSpan={9} class="muted">
          No details recorded for this run.
        </td>
      </tr>
    );
  }
  const stages = FUNNEL.filter(([k]) => funnel && funnel[k] != null);
  return (
    <tr class="detail">
      <td colSpan={9}>
        {stages.length > 0 && (
          <div class="funnel">
            {stages.map(([k, label], i) => (
              <Fragment key={k}>
                {i > 0 && <div class="arr">→</div>}
                <div>
                  <b>{num(funnel![k])}</b>
                  <span>{label}</span>
                </div>
              </Fragment>
            ))}
          </div>
        )}
        {sources.length > 0 && (
          <table class="mini">
            <thead>
              <tr>
                <th>Source</th>
                <th>Fetched</th>
                <th>New/changed</th>
                <th>Matched</th>
                <th>Errors</th>
                <th>Time</th>
              </tr>
            </thead>
            <tbody>
              {sources.map(([name, s]) => (
                <tr key={name}>
                  <td>{name}</td>
                  <td class="mono">{num(s.fetched)}</td>
                  <td class="mono">{num(s.new_or_changed)}</td>
                  <td class="mono">{num(s.matched)}</td>
                  <td class="mono">{s.errors ? s.errors : "—"}</td>
                  <td class="mono">{duration(s.seconds)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </td>
    </tr>
  );
}

export function AdminRuns() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [stats, setStats] = useState<Stats | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [starting, setStarting] = useState(false);
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const seq = useRef(0);
  const alive = useRef(true);

  async function load(keepConflict = false) {
    const mine = ++seq.current;
    const [r, s] = await Promise.allSettled([request<Run[]>("GET", "/api/admin/runs?limit=20"), request<Stats>("GET", "/api/admin/stats")]);
    if (!alive.current || mine !== seq.current) return;
    if (r.status === "fulfilled") {
      setRuns(r.value);
      if (!keepConflict) setConflict(false);
      setError(null);
    } else setError("Couldn't load runs.");
    if (s.status === "fulfilled") setStats(s.value);
    setLoaded(true);
  }

  const busy = conflict || runs.some((r) => r.status === "queued" || r.status === "running");

  useEffect(() => {
    alive.current = true;
    void load();
    return () => {
      alive.current = false;
    };
  }, []);

  useEffect(() => {
    if (!busy) return;
    const id = setInterval(() => void load(), POLL_MS);
    return () => clearInterval(id);
  }, [busy]);

  async function runNow() {
    setStarting(true);
    setActionError(null);
    let conflicted = false;
    try {
      await request("POST", "/api/admin/runs");
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) conflicted = true;
      else setActionError(e instanceof ApiError && e.message ? e.message : "Couldn't start a run.");
    }
    if (conflicted && alive.current) setConflict(true);
    await load(conflicted);
    if (alive.current) setStarting(false);
  }

  function toggle(id: number) {
    setExpanded((s) => {
      const n = new Set(s);
      if (!n.delete(id)) n.add(id);
      return n;
    });
  }

  const hours = stats?.next_run_at ? Math.max(0, Math.round((new Date(stats.next_run_at).getTime() - Date.now()) / 3600000)) : null;

  return (
    <div>
      <div class="headrow">
        <button class="btn primary" disabled={busy || starting} onClick={runNow}>
          {busy ? "Run in progress" : "▶ Run now"}
        </button>
      </div>
      {error && <Notice tone="red">{error}</Notice>}
      {actionError && (
        <Notice tone="red">
          {actionError}
          <button class="btn sm ghost" style="margin-left:auto" onClick={() => setActionError(null)}>
            Dismiss
          </button>
        </Notice>
      )}
      <div class="stats">
        <div class="stat">
          <div class="k">Next run</div>
          <div class="v">{stats?.next_run_at && hours != null ? <>{hours}h <small>{stamp(stats.next_run_at)}</small></> : "—"}</div>
        </div>
        <div class="stat">
          <div class="k">Interval</div>
          <div class="v">{stats ? <>{stats.interval_hours}h <small>POLL_INTERVAL_HOURS</small></> : "—"}</div>
        </div>
        <div class="stat">
          <div class="k">Spend · last 30 days</div>
          <div class="v">{stats ? <>${stats.spend_30d_usd.toFixed(2)} <small>{stats.runs_30d} runs</small></> : "—"}</div>
        </div>
        <div class="stat">
          <div class="k">Jobs stored</div>
          <div class="v">{stats ? <>{num(stats.jobs_stored)} <small>≤ 90 days</small></> : "—"}</div>
        </div>
      </div>
      <div class="tcard">
        <table>
          <thead>
            <tr>
              <th>Started</th>
              <th>Status</th>
              <th>Duration</th>
              <th>Fetched</th>
              <th>Classified</th>
              <th>New for users</th>
              <th>Tokens</th>
              <th>Cost</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {runs.length === 0 && loaded && !error && (
              <tr>
                <td colSpan={9} class="muted">
                  No runs yet.
                </td>
              </tr>
            )}
            {runs.map((r) => {
              const [cls, label] = STATUS[r.status] ?? ["", r.status];
              const open = expanded.has(r.id);
              const nur = r.details?.funnel?.new_user_rows;
              return (
                <Fragment key={r.id}>
                  <tr>
                    <td>
                      {r.started_at ? stamp(r.started_at) : "Queued"} <span class="muted">· {r.trigger}</span>
                    </td>
                    <td>
                      <span class={`st ${cls}`}>{label}</span>
                    </td>
                    <td class="mono">{duration(r.duration_seconds)}</td>
                    <td class="mono">{num(r.jobs_fetched)}</td>
                    <td class="mono">{num(r.jobs_classified)}</td>
                    <td class="mono">{num(nur)}</td>
                    <td class="mono">{r.tokens_in == null && r.tokens_out == null ? "—" : `${compact(r.tokens_in)} / ${compact(r.tokens_out)}`}</td>
                    <td class="mono">{r.cost_usd == null ? "—" : `$${r.cost_usd.toFixed(3)}`}</td>
                    <td>
                      <button class="expander" aria-expanded={open} aria-label={`${open ? "Collapse" : "Expand"} run ${r.id}`} onClick={() => toggle(r.id)}>
                        {open ? "▾" : "▸"}
                      </button>
                    </td>
                  </tr>
                  {r.error_summary && (r.status === "partial" || r.status === "failed") && (
                    <tr>
                      <td colSpan={9} class="errrow">
                        <span class="err">⚠ {r.error_summary}</span>
                      </td>
                    </tr>
                  )}
                  {open && <RunDetail run={r} />}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
