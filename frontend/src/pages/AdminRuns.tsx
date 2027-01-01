import { Fragment } from "preact";
import { useEffect, useState } from "preact/hooks";
import { ApiError, humanError, request } from "../api";
import {
  BoardStats,
  Run,
  RunBoards,
  RunLlm,
  SourceStats,
  Stats,
  TrendPoint,
  compact,
  costText,
  funnelSteps,
  num,
  runHealth,
  runProblems,
  sourceName,
  trendRuns,
} from "../admin/runs";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { Notice } from "../components/Notice";
import { useLatestRequest, useMedia, useMounted } from "../hooks";
import { formatDay, formatDuration, formatStamp } from "../time";

export type { Run } from "../admin/runs";

const POLL_MS = 10_000;
const PHONE = "(max-width: 719.98px)";
const TRIGGER: Record<string, string> = { scheduled: "Scheduled", manual: "Manual" };
const COLS = 9;

type Labels = Record<string, string> | undefined;

function day(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}
function clock(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? ""
    : d.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", hour12: false });
}
const trigger = (t: string) => TRIGGER[t] ?? t;
const tokens = (r: Run) =>
  r.tokens_in == null && r.tokens_out == null ? "—" : `${compact(r.tokens_in)} / ${compact(r.tokens_out)}`;
const finished = (r: Run) => r.status === "ok" || r.status === "partial" || r.status === "failed";

function ChevronIcon({ open }: { open: boolean }) {
  return (
    <svg class="btn-icon" viewBox="0 0 24 24" aria-hidden="true">
      <path d={open ? "m6 15 6-6 6 6" : "m6 9 6 6 6-6"} />
    </svg>
  );
}

/* ---------- run detail ---------- */

function described(s: SourceStats): string {
  if (s.described == null) return "—";
  return s.describe_errors ? `${num(s.described)} (${num(s.describe_errors)} failed)` : num(s.described);
}

function boardsOutcome(b: RunBoards): string {
  const dataset = b.dataset ? `dataset ${b.dataset}${b.dataset_error ? `: ${b.dataset_error}` : ""}` : null;
  return [dataset, `${num(b.discovered ?? 0)} discovered`].filter(Boolean).join(" · ");
}

function llmOutcome(l: RunLlm): string {
  const providers = Object.entries(l.providers ?? {})
    .sort(([a, x], [b, y]) => y - x || a.localeCompare(b))
    .map(([name, calls]) => `${name} ${num(calls)}`)
    .join(", ");
  const totals = `${num(l.calls)} calls · ${num(l.tokens_reasoning)} reasoning · ${num(l.tokens_cached)} cached tokens`;
  return providers ? `${totals} · ${providers}` : totals;
}

function SourcesTable({ sources, labels }: { sources: [string, SourceStats][]; labels: Labels }) {
  return (
    <table class="sources">
      <caption class="caps">Sources</caption>
      <thead>
        <tr>
          <th scope="col">Source</th>
          <th scope="col" class="n">
            Fetched
          </th>
          <th scope="col" class="n">
            New or changed
          </th>
          <th scope="col" class="n">
            Matched
          </th>
          <th scope="col" class="n">
            Errors
          </th>
          <th scope="col" class="n" title="Boards still answering HTTP 429 after the retries">
            Rate-limited
          </th>
          <th scope="col" class="n" title="Job descriptions fetched one by one for wanted new or changed listings">
            Described
          </th>
          <th scope="col" class="n">
            Time
          </th>
        </tr>
      </thead>
      <tbody>
        {sources.map(([key, s]) => (
          <tr key={key}>
            <th scope="row">{sourceName(key, labels)}</th>
            <td class="n">{num(s.fetched)}</td>
            <td class="n">{num(s.new_or_changed)}</td>
            <td class="n">{num(s.matched)}</td>
            <td class={s.errors ? "n cell-bad" : "n"}>{s.errors ? num(s.errors) : "—"}</td>
            <td class={s.rate_limited ? "n cell-warn" : "n"}>{s.rate_limited ? num(s.rate_limited) : "—"}</td>
            <td class={s.describe_errors ? "n cell-warn" : "n"}>{described(s)}</td>
            <td class="n">{formatDuration(s.seconds)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function SourcesList({ sources, labels }: { sources: [string, SourceStats][]; labels: Labels }) {
  return (
    <section class="src-list" aria-label="Sources">
      <h3 class="caps">Sources</h3>
      <ul>
        {sources.map(([key, s]) => (
          <li key={key}>
            <b>{sourceName(key, labels)}</b>
            <span class="num">
              {num(s.fetched)} fetched · {num(s.new_or_changed)} new or changed · {num(s.matched)} matched ·{" "}
              {formatDuration(s.seconds)}
            </span>
            {s.described != null && <span class="num">Described {described(s)}</span>}
            {!!s.errors && (
              <span class="src-bad num">
                {num(s.errors)} fetch errors{s.rate_limited ? `, ${num(s.rate_limited)} rate-limited` : ""}
              </span>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

function RunDetail({ run, labels, phone, id }: { run: Run; labels: Labels; phone: boolean; id: string }) {
  const steps = funnelSteps(run.details?.funnel);
  const sources = Object.entries(run.details?.sources ?? {});
  const boards = run.details?.boards;
  const llm = run.details?.llm;
  if (!steps.length && !sources.length && !boards && !llm) {
    return (
      <div class="run-detail" id={id}>
        <p class="muted">No details recorded for this run.</p>
      </div>
    );
  }
  return (
    <div class="run-detail" id={id}>
      {steps.length > 0 && (
        <ol class="funnel" aria-label="Funnel">
          {steps.map((s, i) => (
            <li key={s.key}>
              {i > 0 && (
                <svg class="funnel-arr" viewBox="0 0 24 24" aria-hidden="true">
                  <path d={phone ? "m6 9 6 6 6-6" : "m9 6 6 6-6 6"} />
                </svg>
              )}
              <b class="num">{num(s.value)}</b>
              <span>{s.label}</span>
              {s.side && <small class="num">{s.side}</small>}
            </li>
          ))}
        </ol>
      )}
      {(boards || llm) && (
        <dl class="run-lines">
          {boards && (
            <div>
              <dt class="caps">Company boards</dt>
              <dd>{boardsOutcome(boards)}</dd>
            </div>
          )}
          {llm && (
            <div>
              <dt class="caps">LLM</dt>
              <dd class="num">{llmOutcome(llm)}</dd>
            </div>
          )}
        </dl>
      )}
      {sources.length > 0 &&
        (phone ? (
          <SourcesList sources={sources} labels={labels} />
        ) : (
          <SourcesTable sources={sources} labels={labels} />
        ))}
    </div>
  );
}

/* ---------- trend ---------- */

/** Bars need room for a date and a value under and over each one: fewer runs read better as lines of text. */
export const TREND_BARS_MIN = 5;
const BAR_H = 44;
const BAR_MIN = 4;

const pointDay = (p: TrendPoint) => (p.when ? day(p.when) : `Run ${p.id}`);
const newText = (p: TrendPoint) => (p.newJobs == null ? "— new" : `${num(p.newJobs)} new`);

/** One measure as bars, oldest to newest, each labelled with its value above and its date below. */
function TrendBars({
  label,
  points,
  value,
  format,
}: {
  label: string;
  points: TrendPoint[];
  value: (p: TrendPoint) => number | null;
  format: (n: number) => string;
}) {
  const values = points.map(value);
  const known = values.filter((v): v is number => v != null);
  if (known.length < 2) return null;
  const max = Math.max(...known) || 1;
  const latest = values[values.length - 1];
  const avg = known.reduce((a, b) => a + b, 0) / known.length;
  return (
    <figure class="trend">
      <figcaption>
        <span class="caps">{label}</span>
        <span class="num">
          last {latest == null ? "—" : format(latest)} · avg {format(avg)}
        </span>
      </figcaption>
      <ol class="trend-bars" aria-label={`${label}, oldest to newest`}>
        {points.map((p, i) => {
          const v = values[i];
          const h = v == null || v <= 0 ? 0 : Math.max(BAR_MIN, Math.round((v / max) * BAR_H));
          return (
            <li key={p.id} class={i === points.length - 1 ? "last" : undefined}>
              <span class="trend-v num">{v == null ? "—" : format(v)}</span>
              <span class="trend-bar" style={{ height: `${h}px` }} aria-hidden="true" />
              <span class="trend-d">{pointDay(p)}</span>
            </li>
          );
        })}
      </ol>
    </figure>
  );
}

/** A few runs: one line each, newest first ("Dec 31 · $0.020 · 27 new"). */
function TrendRows({ points }: { points: TrendPoint[] }) {
  return (
    <ul class="trend-rows num">
      {[...points].reverse().map((p) => (
        <li key={p.id}>
          {pointDay(p)} · {costText(p.cost)} · {newText(p)}
        </li>
      ))}
    </ul>
  );
}

/* ---------- last run ---------- */

function LastRun({ run, runs, labels }: { run: Run | undefined; runs: Run[]; labels: Labels }) {
  if (!run) {
    return (
      <section class="health" aria-labelledby="last-run">
        <h2 id="last-run" class="caps">
          Last run
        </h2>
        <p class="muted">No finished runs yet.</p>
      </section>
    );
  }
  const h = runHealth(run);
  const problems = runProblems(run, labels);
  const points = trendRuns(runs);
  return (
    <section class="health" aria-labelledby="last-run">
      <div class="health-main">
        <h2 id="last-run" class="caps">
          Last run
        </h2>
        <p class={`health-status tone-${h.tone}`}>
          <span class={`st ${h.tone}`}>{h.label}</span>
        </p>
        <p class="health-when">
          {run.started_at ? `Started ${formatStamp(run.started_at)}` : "Not started"} · {trigger(run.trigger)}
        </p>
        <dl class="health-facts">
          <div>
            <dt class="caps">Cost</dt>
            <dd class="num">{costText(run.cost_usd)}</dd>
          </div>
          <div>
            <dt class="caps">New for users</dt>
            <dd class="num">{num(run.details?.funnel?.new_user_rows)}</dd>
          </div>
          <div>
            <dt class="caps">Classified</dt>
            <dd class="num">{num(run.jobs_classified)}</dd>
          </div>
          <div>
            <dt class="caps">Duration</dt>
            <dd class="num">{formatDuration(run.duration_seconds)}</dd>
          </div>
        </dl>
        {problems.length > 0 && (
          <ul class={`problems tone-${h.tone === "bad" ? "bad" : "warn"}`} aria-label="Problems in the last run">
            {problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        )}
      </div>
      {points.length >= 2 && (
        <div class="health-trend">
          <h3 class="caps">Last {points.length} runs</h3>
          {points.length < TREND_BARS_MIN ? (
            <TrendRows points={points} />
          ) : (
            <>
              <TrendBars label="Cost per run" points={points} value={(p) => p.cost} format={costText} />
              <TrendBars
                label="New for users"
                points={points}
                value={(p) => p.newJobs}
                format={(n) => num(Math.round(n))}
              />
            </>
          )}
        </div>
      )}
    </section>
  );
}

function Totals({ stats }: { stats: Stats | null }) {
  if (!stats) return null;
  const b: BoardStats | undefined = stats.boards;
  return (
    <div class="run-totals">
      <p class="num">
        <span class="caps">Last 30 days</span> {costText(stats.spend_30d_usd)} over {num(stats.runs_30d)} run
        {stats.runs_30d === 1 ? "" : "s"} · {num(stats.jobs_stored)} jobs stored (kept up to 90 days)
      </p>
      <p class="num boards-stat">
        <span class="caps">Company boards</span>{" "}
        {b ? (
          <>
            {num(b.active)} active · {num(b.by_origin.discovered)} discovered ·{" "}
            {b.dataset_changed_at ? `dataset changed ${formatDay(b.dataset_changed_at)}` : "dataset not imported yet"}
          </>
        ) : (
          "—"
        )}
      </p>
      {b?.dataset_stale && (
        <p class="stale-note" role="note">
          {b.dataset_changed_at
            ? "The boards dataset hasn't changed in 90+ days and may no longer be updated. Discovery keeps the list growing."
            : "The boards dataset hasn't been imported yet; it is downloaded at the start of the next run."}
        </p>
      )}
    </div>
  );
}

/* ---------- the tab ---------- */

export function AdminRuns() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [stats, setStats] = useState<Stats | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [starting, setStarting] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const latest = useLatestRequest();
  const alive = useMounted();
  const phone = useMedia(PHONE);

  async function load(keepConflict = false) {
    const mine = latest.begin();
    const [r, s] = await Promise.allSettled([
      request<Run[]>("GET", "/api/admin/runs?limit=20"),
      request<Stats>("GET", "/api/admin/stats"),
    ]);
    if (!alive.current || !latest.isCurrent(mine)) return;
    if (r.status === "fulfilled") {
      setRuns(r.value);
      if (!keepConflict) setConflict(false);
      setError(null);
    } else setError(humanError(r.reason, "load the runs"));
    if (s.status === "fulfilled") setStats(s.value);
    setLoaded(true);
  }

  const busy = conflict || runs.some((r) => r.status === "queued" || r.status === "running");
  const last = runs.find(finished);
  const labels = stats?.source_labels;

  useEffect(() => {
    void load();
    // Mount-only fetch; load() reads state through refs and setters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!busy) return;
    const id = setInterval(() => void load(), POLL_MS);
    return () => clearInterval(id);
    // Restart polling only when busy flips; load() is not a stable identity.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [busy]);

  async function runNow() {
    setConfirming(false);
    setStarting(true);
    setActionError(null);
    let conflicted = false;
    try {
      await request("POST", "/api/admin/runs");
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) conflicted = true;
      else setActionError(humanError(e, "start a run"));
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

  const next = stats?.next_run_at ? new Date(stats.next_run_at).getTime() - Date.now() : null;
  const schedule = stats
    ? [
        next == null || Number.isNaN(next)
          ? null
          : next < 3600000
            ? "Next run within the hour"
            : `Next run in ${Math.round(next / 3600000)} h (${formatStamp(stats.next_run_at!)})`,
        `every ${stats.interval_hours} h`,
      ]
        .filter(Boolean)
        .join(" · ")
    : "";

  const toggleBtn = (r: Run, open: boolean) => (
    <button
      type="button"
      class={phone ? "btn sm run-toggle" : "run-toggle icon-only"}
      aria-expanded={open}
      aria-controls={`run-${r.id}-detail`}
      aria-label={phone ? undefined : `Details of run ${r.id}`}
      onClick={() => toggle(r.id)}
    >
      {phone && (open ? "Hide details" : "Details")}
      <ChevronIcon open={open} />
    </button>
  );

  const summaryRow = (r: Run) =>
    r.error_summary && (r.status === "partial" || r.status === "failed") ? r.error_summary : null;

  return (
    <div class="runs">
      <div class="runs-head">
        <p class="schedule num">{schedule || (loaded ? "" : "Loading…")}</p>
        <button type="button" class="btn" disabled={!loaded || busy || starting} onClick={() => setConfirming(true)}>
          {busy ? (
            <>
              <span class="spinner" aria-hidden="true" />
              Run in progress
            </>
          ) : (
            "Run now"
          )}
        </button>
      </div>
      {error && <Notice tone="red">{error}</Notice>}
      {actionError && (
        <Notice tone="red">
          {actionError}
          <button type="button" class="linkbtn" style="margin-left:auto" onClick={() => setActionError(null)}>
            Dismiss
          </button>
        </Notice>
      )}

      {!loaded ? (
        <div class="skeleton" aria-hidden="true">
          <span class="sk sk-h" />
          <span class="sk" />
          <span class="sk sk-short" />
        </div>
      ) : (
        <>
          <LastRun run={last} runs={runs} labels={labels} />
          <Totals stats={stats} />

          <h2 class="caps runs-title">Recent runs</h2>
          {runs.length === 0 && !error ? (
            <p class="muted">No runs yet.</p>
          ) : phone ? (
            <ul class="run-cards">
              {runs.map((r) => {
                const h = runHealth(r);
                const open = expanded.has(r.id);
                const summary = summaryRow(r);
                return (
                  <li key={r.id} class="run-card">
                    <div class="rc-head">
                      <span class="rc-when">
                        {r.started_at ? `${day(r.started_at)}, ${clock(r.started_at)}` : "Queued"}{" "}
                        <span class="muted">· {trigger(r.trigger)}</span>
                      </span>
                      <span class={`st ${h.tone}`}>{h.label}</span>
                    </div>
                    {summary && <p class="err">{summary}</p>}
                    <dl class="rc-facts num">
                      <div>
                        <dt>Cost</dt>
                        <dd>{costText(r.cost_usd)}</dd>
                      </div>
                      <div>
                        <dt>New for users</dt>
                        <dd>{num(r.details?.funnel?.new_user_rows)}</dd>
                      </div>
                      <div>
                        <dt>Classified</dt>
                        <dd>{num(r.jobs_classified)}</dd>
                      </div>
                      <div>
                        <dt>Duration</dt>
                        <dd>{formatDuration(r.duration_seconds)}</dd>
                      </div>
                      <div>
                        <dt>Fetched</dt>
                        <dd>{num(r.jobs_fetched)}</dd>
                      </div>
                      <div>
                        <dt>Tokens in / out</dt>
                        <dd>{tokens(r)}</dd>
                      </div>
                    </dl>
                    {toggleBtn(r, open)}
                    {open && <RunDetail run={r} labels={labels} phone id={`run-${r.id}-detail`} />}
                  </li>
                );
              })}
            </ul>
          ) : (
            <div class="tcard">
              <table class="runs-table">
                <thead>
                  <tr>
                    <th scope="col">Started</th>
                    <th scope="col">Status</th>
                    <th scope="col" class="n">
                      Duration
                    </th>
                    <th scope="col" class="n">
                      Fetched
                    </th>
                    <th scope="col" class="n">
                      Classified
                    </th>
                    <th scope="col" class="n">
                      New for users
                    </th>
                    <th scope="col" class="n">
                      Tokens in / out
                    </th>
                    <th scope="col" class="n">
                      Cost
                    </th>
                    <th scope="col">
                      <span class="vh">Details</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {runs.map((r) => {
                    const h = runHealth(r);
                    const [word] = h.label.split(" · ");
                    const open = expanded.has(r.id);
                    const summary = summaryRow(r);
                    return (
                      <Fragment key={r.id}>
                        <tr class={open ? "open" : undefined}>
                          <td class="when">
                            {r.started_at ? (
                              <>
                                <b>{day(r.started_at)}</b> <span class="num">{clock(r.started_at)}</span>
                              </>
                            ) : (
                              <b>Queued</b>
                            )}
                            <span class="muted">{trigger(r.trigger)}</span>
                          </td>
                          <td>
                            <span class={`st ${h.tone}`}>{word}</span>
                            {h.errors > 0 && h.tone !== "busy" && (
                              <span class={`st-sub tone-${h.tone}`}>
                                {num(h.errors)} fetch error{h.errors === 1 ? "" : "s"}
                              </span>
                            )}
                          </td>
                          <td class="n">{formatDuration(r.duration_seconds)}</td>
                          <td class="n">{num(r.jobs_fetched)}</td>
                          <td class="n">{num(r.jobs_classified)}</td>
                          <td class="n">{num(r.details?.funnel?.new_user_rows)}</td>
                          <td class="n">{tokens(r)}</td>
                          <td class="n">{costText(r.cost_usd)}</td>
                          <td class="toggle-cell">{toggleBtn(r, open)}</td>
                        </tr>
                        {summary && (
                          <tr class="summary-row">
                            <td colSpan={COLS}>
                              <span class="err">{summary}</span>
                            </td>
                          </tr>
                        )}
                        {open && (
                          <tr class="detail">
                            <td colSpan={COLS}>
                              <RunDetail run={r} labels={labels} phone={false} id={`run-${r.id}-detail`} />
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}

      {confirming && (
        <ConfirmDialog
          title="Start a run now?"
          confirmLabel="Start run"
          onConfirm={() => void runNow()}
          onCancel={() => setConfirming(false)}
        >
          <p>A run takes about 80–95 minutes and spends OpenRouter credit.</p>
          {last && (
            <p class="num">
              The last run cost {costText(last.cost_usd)} and took {formatDuration(last.duration_seconds)}.
            </p>
          )}
          {schedule && <p class="num">{schedule.replace(/^./, (c) => c.toUpperCase())}.</p>}
        </ConfirmDialog>
      )}
    </div>
  );
}
