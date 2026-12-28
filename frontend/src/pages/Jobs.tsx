import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import { request } from "../api";
import { FilterBar, Kind } from "../components/FilterBar";
import { JobRow, JobsTable } from "../components/JobsTable";
import { Notice } from "../components/Notice";
import { useMe } from "../me";

const PAGE = 50;

interface JobsOut {
  items: JobRow[];
  total: number;
}

function untilNext(iso: string | null): string | null {
  if (!iso) return null;
  const hours = Math.max(1, Math.round((new Date(iso).getTime() - Date.now()) / 3600000));
  return `${hours}h`;
}

export function Jobs() {
  const { me, refresh } = useMe();
  const pending = me.status === "pending";
  const [kind, setKind] = useState<Kind>("all");
  const [hideViewed, setHideViewed] = useState(false);
  const [minYoe, setMinYoe] = useState<number | null>(me.min_yoe);
  const [items, setItems] = useState<JobRow[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(!pending);
  const [error, setError] = useState<string | null>(null);
  const [viewError, setViewError] = useState<string | null>(null);
  const seq = useRef(0);
  const failedOffset = useRef(0);
  const yoeSeq = useRef(0);
  const yoeChain = useRef<Promise<void>>(Promise.resolve());
  const committedYoe = useRef<number | null>(me.min_yoe);
  const viewErrTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const yoeTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const load = useCallback(
    async (offset: number) => {
      const id = ++seq.current;
      setLoading(true);
      setError(null);
      try {
        const q = new URLSearchParams({ kind, hide_viewed: String(hideViewed), limit: String(PAGE), offset: String(offset) });
        const data = await request<JobsOut>("GET", `/api/jobs?${q}`);
        if (id !== seq.current) return;
        setItems((prev) => (offset === 0 ? data.items : [...prev, ...data.items]));
        setTotal(data.total);
      } catch (e) {
        if (id === seq.current) {
          failedOffset.current = offset;
          if (offset === 0) setItems([]);
          setError(e instanceof Error ? e.message : "Failed to load jobs");
        }
      } finally {
        if (id === seq.current) setLoading(false);
      }
    },
    [kind, hideViewed],
  );

  useEffect(() => {
    if (!pending) void load(0);
  }, [load, pending]);

  const loadRef = useRef(load);
  loadRef.current = load;
  const refreshRef = useRef(refresh);
  refreshRef.current = refresh;

  useEffect(() => () => {
    clearTimeout(yoeTimer.current);
    clearTimeout(viewErrTimer.current);
  }, []);

  function changeMinYoe(v: number | null) {
    setMinYoe(v);
    clearTimeout(yoeTimer.current);
    yoeTimer.current = setTimeout(() => {
      const id = ++yoeSeq.current;
      yoeChain.current = yoeChain.current.then(async () => {
        try {
          await request("PUT", "/api/me/min-yoe", { min_yoe: v });
          committedYoe.current = v;
          if (id !== yoeSeq.current) return;
          await refreshRef.current();
          await loadRef.current(0);
        } catch (e) {
          if (id !== yoeSeq.current) return;
          setMinYoe(committedYoe.current);
          setError(e instanceof Error ? e.message : "Failed to save min YoE");
          failedOffset.current = 0;
        }
      });
    }, 400);
  }

  async function setViewed(job: JobRow, viewed: boolean) {
    const patch = (v: boolean) => setItems((prev) => prev.map((j) => (j.id === job.id ? { ...j, viewed: v, new: v ? false : j.new } : j)));
    patch(viewed);
    try {
      await request(viewed ? "POST" : "DELETE", `/api/jobs/${job.id}/view`);
    } catch {
      setItems((prev) => prev.map((j) => (j.id === job.id ? job : j)));
      setViewError("Couldn't update the viewed state. Please try again.");
      clearTimeout(viewErrTimer.current);
      viewErrTimer.current = setTimeout(() => setViewError(null), 5000);
    }
  }

  function open(job: JobRow) {
    window.open(job.url, "_blank", "noopener");
    if (!job.viewed) void setViewed(job, true);
  }

  if (pending) {
    return (
      <main class="page">
        <h1>Jobs</h1>
        <Notice tone="amber">
          ⏳ Your account is waiting for approval. You can set up your profile and searches now — jobs will appear after you're approved and the next update runs.
        </Notice>
        <div class="card empty">
          <p>Nothing to show yet.</p>
          <a class="btn primary" href="/settings">Set up my search</a>
        </div>
      </main>
    );
  }

  const next = untilNext(me.next_run_at);
  const unfiltered = kind === "all" && !hideViewed && minYoe === null;

  return (
    <main class="page">
      <h1>Jobs</h1>
      <FilterBar
        kind={kind}
        onKind={setKind}
        minYoe={minYoe}
        onMinYoe={changeMinYoe}
        hideViewed={hideViewed}
        onHideViewed={setHideViewed}
        lastUpdatedAt={me.last_updated_at}
      />
      {error && (
        <Notice tone="red">
          <span>{error}</span>
          <button type="button" class="btn" onClick={() => void load(failedOffset.current)}>Retry</button>
        </Notice>
      )}
      {viewError && (
        <Notice tone="red">
          <span>{viewError}</span>
          <button type="button" class="btn" onClick={() => setViewError(null)}>Dismiss</button>
        </Notice>
      )}
      {items.length > 0 && (
        <div class="card table-card">
          <JobsTable items={items} onOpen={open} onToggleViewed={(j) => void setViewed(j, !j.viewed)} />
        </div>
      )}
      {loading && <p class="muted" role="status">Loading…</p>}
      {!loading && !error && items.length === 0 && (
        <div class="card empty">
          {unfiltered ? (
            <p>
              No jobs yet — {next ? `the next update is in ${next}` : "add titles and locations in Settings to get started"}.
            </p>
          ) : (
            <p>No jobs match these filters.</p>
          )}
          {unfiltered && next && <p class="muted">Tip: check your titles and locations in <a href="/settings">Settings</a>.</p>}
        </div>
      )}
      {!loading && items.length > 0 && items.length < total && (
        <div class="more">
          <button type="button" class="btn" onClick={() => void load(items.length)}>Load more</button>
        </div>
      )}
    </main>
  );
}
