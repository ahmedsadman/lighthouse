import { useLocation } from "preact-iso";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "preact/hooks";
import { humanError, request } from "../api";
import { Notice } from "../components/Notice";
import { Page } from "../components/Page";
import { useDebouncedSave, useLatestRequest, useMedia } from "../hooks";
import { FilterControls, FilterSheet, FiltersButton, KindSwitch, SearchBox } from "../jobs/Filters";
import { JobDetailPane, rowFromDetail } from "../jobs/JobDetailPane";
import { JobEntry, JobListSkeleton } from "../jobs/JobList";
import {
  JobDetail,
  JobRow,
  JobsPage,
  JobsQuery,
  Kind,
  emptyListState,
  newSinceLabel,
  parseJobsQuery,
  toJobsSearch,
} from "../jobs/model";
import { useMe } from "../me";
import { formatStamp, hoursUntil } from "../time";

const PAGE = 50;
/** List and detail side by side from here; below it the detail is its own view. */
export const WIDE = "(min-width: 960px)";

interface ListState {
  items: JobRow[];
  total: number;
  newCount: number;
  newSince: string | null;
}

interface Flash {
  text: string;
  tone: "info" | "error";
  undo?: () => void;
}

export function Jobs() {
  const { me } = useMe();
  return me.status === "pending" ? <PendingJobs /> : <JobsBoard />;
}

function PendingJobs() {
  return (
    <Page title="Jobs">
      <h1>Jobs</h1>
      <Notice tone="amber">
        Your account is waiting for approval. You can set up your profile and searches now; jobs appear after you're
        approved and the next update runs.
      </Notice>
      <div class="jobs-state">
        <p>Nothing to show yet.</p>
        <a class="btn primary" href="/settings">
          Set up my search
        </a>
      </div>
    </Page>
  );
}

/** "Couldn't load your jobs: something went wrong…" as a title and its explanation. */
function splitMessage(message: string): [string, string] {
  const m = message.match(/^(.+?)[:.]\s+(.+)$/);
  if (!m) return [message, ""];
  return [m[1], m[2].charAt(0).toUpperCase() + m[2].slice(1)];
}

function isTyping(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null;
  return !!el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));
}

function JobsBoard() {
  const { me, refresh } = useMe();
  const loc = useLocation();
  const focus = me.focus;
  const state = parseJobsQuery(loc.query, focus);
  const wide = useMedia(WIDE);
  const residence = me.residence_country;
  const q = state.q.trim();

  const [list, setList] = useState<ListState | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<{ message: string; offset: number } | null>(null);
  const [flash, setFlash] = useState<Flash | null>(null);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [searchText, setSearchText] = useState(state.q);
  const [minYoe, setMinYoe] = useState<number | null>(me.min_yoe);
  const [details, setDetails] = useState<Record<number, JobDetail>>({});
  const [detailError, setDetailError] = useState<{ id: number; message: string } | null>(null);

  const latest = useLatestRequest();
  /** Jobs known to come from the latest run: marking one unseen makes it new again. */
  const newIds = useRef(new Set<number>());
  const pushedDetail = useRef(false);
  const listScroll = useRef(0);
  const lastOpened = useRef<number | null>(null);
  const searchTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const flashTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const current = useRef({ state, loc, focus });
  current.current = { state, loc, focus };

  /** Update the URL state. Filters replace the history entry; opening a job on a phone pushes one (Back closes it). */
  const setQuery = useCallback((patch: Partial<JobsQuery>, push = false) => {
    const { state: s, loc: l, focus: f } = current.current;
    l.route(l.path + toJobsSearch({ ...s, ...patch }, f), !push);
  }, []);

  const showFlash = useCallback((f: Flash | null) => {
    clearTimeout(flashTimer.current);
    setFlash(f);
    if (f) flashTimer.current = setTimeout(() => setFlash(null), f.undo ? 10000 : 6000);
  }, []);
  useEffect(() => () => (clearTimeout(flashTimer.current), clearTimeout(searchTimer.current)), []);

  // ─── list ──

  const load = useCallback(
    async (offset: number) => {
      const id = latest.begin();
      if (offset === 0) setLoading(true);
      else setLoadingMore(true);
      setError(null);
      try {
        const params = new URLSearchParams({
          kind: state.kind,
          hide_viewed: String(state.hideSeen),
          limit: String(PAGE),
          offset: String(offset),
        });
        if (q) params.set("q", q);
        const data = await request<JobsPage>("GET", `/api/jobs?${params}`);
        if (!latest.isCurrent(id)) return;
        for (const j of data.items) if (j.new) newIds.current.add(j.id);
        setList((prev) => {
          const kept = offset === 0 || !prev ? [] : prev.items;
          const seen = new Set(kept.map((j) => j.id));
          return {
            items: [...kept, ...data.items.filter((j) => !seen.has(j.id))],
            total: data.total,
            newCount: data.new_count ?? 0,
            newSince: data.new_since ?? null,
          };
        });
      } catch (e) {
        if (!latest.isCurrent(id)) return;
        if (offset === 0) setList(null);
        setError({ message: humanError(e, offset === 0 ? "load your jobs" : "load more jobs"), offset });
      } finally {
        if (latest.isCurrent(id)) {
          setLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [state.kind, state.hideSeen, q, latest],
  );

  useEffect(() => {
    void load(0);
  }, [load]);

  // the URL's search changed from outside the box (Back, a link): show it
  useEffect(() => {
    setSearchText((t) => (t.trim() === state.q.trim() ? t : state.q));
  }, [state.q]);

  function onSearch(v: string) {
    setSearchText(v);
    clearTimeout(searchTimer.current);
    searchTimer.current = setTimeout(() => setQuery({ q: v, job: null }), 300);
  }

  // ─── minimum experience: a saved profile setting ──

  const yoeSave = useDebouncedSave<number | null>({
    delay: 400,
    initial: me.min_yoe,
    flushOnUnmount: false,
    save: (v) => request("PUT", "/api/me/min-yoe", { min_yoe: v }),
    onSaved: async (_v, isLatest) => {
      if (!isLatest) return;
      await refresh();
      await load(0);
    },
    onFailed: (committed, e, isLatest) => {
      if (!isLatest) return;
      setMinYoe(committed);
      showFlash({ tone: "error", text: humanError(e, "save your minimum experience") });
    },
  });

  function changeMinYoe(v: number | null) {
    setMinYoe(v);
    yoeSave.schedule(v);
  }

  // ─── selection and detail ──

  const items = list?.items ?? [];
  const selectedId = state.job ?? (wide ? (items[0]?.id ?? null) : null);
  const detailOpen = !wide && state.job !== null;
  const selectedRow = items.find((j) => j.id === selectedId) ?? null;
  const selectedDetail = selectedId !== null ? (details[selectedId] ?? null) : null;

  const loadDetail = useCallback(async (id: number) => {
    setDetailError(null);
    try {
      const d = await request<JobDetail>("GET", `/api/jobs/${id}`);
      if (d.new) newIds.current.add(d.id);
      setDetails((prev) => ({ ...prev, [id]: d }));
    } catch (e) {
      setDetailError({ id, message: humanError(e, "load this job") });
    }
  }, []);

  useEffect(() => {
    if (selectedId !== null && !details[selectedId]) void loadDetail(selectedId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId, loadDetail]);

  function select(job: JobRow) {
    if (wide) {
      setQuery({ job: job.id });
      return;
    }
    listScroll.current = window.scrollY;
    lastOpened.current = job.id;
    pushedDetail.current = true;
    setQuery({ job: job.id }, true);
  }

  function back() {
    if (pushedDetail.current) {
      pushedDetail.current = false;
      history.back();
    } else {
      setQuery({ job: null });
    }
  }

  // phone: the detail view starts at the top; closing it returns to the same place in the list
  const wasOpen = useRef(false);
  useLayoutEffect(() => {
    if (detailOpen && !wasOpen.current) {
      window.scrollTo(0, 0);
      document.getElementById("jd-title")?.focus();
    } else if (!detailOpen && wasOpen.current) {
      pushedDetail.current = false;
      window.scrollTo(0, listScroll.current);
      if (lastOpened.current !== null)
        document.querySelector<HTMLElement>(`[data-job="${lastOpened.current}"]`)?.focus();
    }
    wasOpen.current = detailOpen;
  }, [detailOpen]);

  // ─── seen state ──

  function applySeen(ids: number[], seen: boolean) {
    const set = new Set(ids);
    setList((p) => {
      if (!p) return p;
      let delta = 0;
      const next = p.items.map((j) => {
        if (!set.has(j.id) || j.viewed === seen) return j;
        const isNew = !seen && newIds.current.has(j.id);
        delta += Number(isNew) - Number(j.new);
        return { ...j, viewed: seen, new: isNew };
      });
      return { ...p, items: next, newCount: Math.max(0, p.newCount + delta) };
    });
    setDetails((d) => {
      const out = { ...d };
      for (const id of ids) if (out[id]) out[id] = { ...out[id], viewed: seen, new: !seen && newIds.current.has(id) };
      return out;
    });
  }

  async function setSeen(job: JobRow, seen: boolean) {
    applySeen([job.id], seen);
    try {
      await request(seen ? "POST" : "DELETE", `/api/jobs/${job.id}/view`);
    } catch (e) {
      applySeen([job.id], !seen);
      showFlash({ tone: "error", text: humanError(e, seen ? "mark the job seen" : "mark the job unseen") });
    }
  }

  function opened(job: JobRow) {
    if (!job.viewed) void setSeen(job, true);
  }

  async function markAllSeen() {
    const before = list?.newCount ?? 0;
    const params = new URLSearchParams({ kind: state.kind });
    if (q) params.set("q", q);
    try {
      const { job_ids } = await request<{ job_ids: number[] }>("POST", `/api/jobs/view-new?${params}`);
      for (const id of job_ids) newIds.current.add(id);
      applySeen(job_ids, true);
      setList((p) => p && { ...p, newCount: 0 });
      const n = job_ids.length;
      showFlash({
        tone: "info",
        text: `Marked ${n} new job${n === 1 ? "" : "s"} seen.`,
        undo: () => void undoMarkAll(job_ids, before),
      });
    } catch (e) {
      showFlash({ tone: "error", text: humanError(e, "mark the new jobs seen") });
    }
  }

  async function undoMarkAll(ids: number[], count: number) {
    showFlash(null);
    try {
      await request("POST", "/api/jobs/unview", { job_ids: ids });
      applySeen(ids, false);
      setList((p) => p && { ...p, newCount: count });
    } catch (e) {
      showFlash({ tone: "error", text: humanError(e, "undo") });
    }
  }

  // ─── keyboard: j/k move, o opens the posting, v toggles seen; Escape closes the phone detail ──

  // the handler is replaced on every render so it always sees the current list; the listener is added once
  const onKeyRef = useRef<(e: KeyboardEvent) => void>(() => {});
  onKeyRef.current = (e: KeyboardEvent) => {
    if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || filtersOpen || isTyping(e.target)) return;
    const job = selectedRow ?? (selectedDetail ? rowFromDetail(selectedDetail) : null);
    if ((e.key === "j" || e.key === "k") && wide && items.length) {
      e.preventDefault();
      const at = items.findIndex((j) => j.id === selectedId);
      const to = at < 0 ? 0 : Math.min(items.length - 1, Math.max(0, at + (e.key === "j" ? 1 : -1)));
      setQuery({ job: items[to].id });
      const el = document.querySelector<HTMLElement>(`[data-job="${items[to].id}"]`);
      el?.focus();
      el?.scrollIntoView?.({ block: "nearest" });
    } else if (e.key === "o" && job) {
      e.preventDefault();
      window.open(job.url, "_blank", "noopener");
      opened(job);
    } else if (e.key === "v" && job) {
      e.preventDefault();
      void setSeen(job, !job.viewed);
    } else if (e.key === "Escape" && detailOpen) {
      e.preventDefault();
      back();
    }
  };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => onKeyRef.current(e);
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  // ─── render ──

  const filterCount = Number(state.hideSeen) + Number(minYoe !== null) + Number(!wide && !!q);
  const newCount = list?.newCount ?? 0;
  const since = newSinceLabel(list?.newSince ?? null);
  const next = me.next_run_at ? `${hoursUntil(me.next_run_at)}h` : null;
  const nextLine = next ? `New matches arrive with the next update, in ${next}.` : "";

  const controls = (
    <FilterControls
      hideSeen={state.hideSeen}
      onHideSeen={(v) => setQuery({ hideSeen: v, job: null })}
      minYoe={minYoe}
      onMinYoe={changeMinYoe}
      search={wide ? undefined : <SearchBox value={searchText} onInput={onSearch} />}
    />
  );

  function clearFilters() {
    clearTimeout(searchTimer.current);
    setSearchText("");
    setQuery({ kind: "all", hideSeen: false, q: "", job: null });
  }

  function body() {
    if (error && error.offset === 0) {
      return (
        <div class="jobs-state" role="alert">
          <p class="state-title">{splitMessage(error.message)[0]}</p>
          {splitMessage(error.message)[1] && <p>{splitMessage(error.message)[1]}</p>}
          <button type="button" class="btn" onClick={() => void load(0)}>
            Retry
          </button>
        </div>
      );
    }
    if (!list) return <JobListSkeleton />;
    const head = (
      <div class="jobs-head">
        <h2
          class="jobs-summary"
          title={
            list.newSince ? `New: found by the update of ${formatStamp(list.newSince)} and not opened yet` : undefined
          }
        >
          {since
            ? newCount > 0
              ? `New since ${since} · ${newCount}`
              : `Nothing new since ${since}`
            : `${list.total} job${list.total === 1 ? "" : "s"}`}
        </h2>
        {newCount > 0 && (
          <button type="button" class="linkbtn" onClick={() => void markAllSeen()}>
            Mark all seen
          </button>
        )}
      </div>
    );
    if (!items.length) {
      const empty = emptyListState(state, focus, minYoe);
      const filtered = state.kind !== "all" || state.hideSeen || !!q;
      const kindWord = state.kind === "remote" ? "remote job" : state.kind === "relocation" ? "job abroad" : "job";
      return (
        <>
          {head}
          {empty === "none" ? (
            <div class="jobs-state">
              <p class="state-title">No matches yet</p>
              <p>
                {next
                  ? `Lighthouse looks for new jobs every 48 hours; the next update is in ${next}.`
                  : "Add the job titles and places you want in Settings to get started."}
              </p>
              <a class="btn" href="/settings">
                Check your search in Settings
              </a>
            </div>
          ) : empty === "caught-up" ? (
            <div class="jobs-state">
              <p class="state-title">You're caught up</p>
              <p>
                Every {kindWord} in your list is seen. {nextLine}
              </p>
              <button type="button" class="btn" onClick={() => setQuery({ hideSeen: false, job: null })}>
                Show seen jobs
              </button>
            </div>
          ) : (
            <div class="jobs-state">
              <p class="state-title">No jobs match these filters</p>
              {minYoe !== null && (
                <p>Your minimum experience ({minYoe}+ years) also applies; change it under Filters.</p>
              )}
              {filtered && (
                <button type="button" class="btn" onClick={clearFilters}>
                  Clear filters
                </button>
              )}
            </div>
          )}
        </>
      );
    }
    const caughtUp = items.length >= list.total && items.every((j) => j.viewed);
    return (
      <>
        {head}
        <ul class={loading ? "feed dim" : "feed"} aria-busy={loading || undefined}>
          {items.map((j) => (
            <JobEntry
              key={j.id}
              job={j}
              residence={residence}
              selected={wide && j.id === selectedId}
              href={loc.path + toJobsSearch({ ...state, job: j.id }, focus)}
              onSelect={select}
            />
          ))}
        </ul>
        {items.length < list.total ? (
          <div class="jobs-more">
            <p class="num">
              Showing {items.length} of {list.total}
            </p>
            {error && (
              <p class="err" role="alert">
                {error.message}
              </p>
            )}
            <button type="button" class="btn" disabled={loadingMore} onClick={() => void load(items.length)}>
              {loadingMore ? "Loading…" : error ? "Retry" : "Load more"}
            </button>
          </div>
        ) : caughtUp ? (
          <div class="jobs-state jobs-end">
            <p class="state-title">You're caught up</p>
            <p>Every job in this list is seen. {nextLine}</p>
          </div>
        ) : (
          <p class="jobs-end-line num">
            That's all {list.total} job{list.total === 1 ? "" : "s"}.
          </p>
        )}
      </>
    );
  }

  const title = newCount > 0 ? `(${newCount}) Jobs` : "Jobs";

  return (
    <Page title={title} class="jobs-page">
      <h1 class="vh">Jobs</h1>
      <p class="vh" role="status">
        {loading ? "Updating jobs…" : ""}
      </p>
      <div class={detailOpen ? "jobs detail-open" : "jobs"}>
        <section class="jobs-list" aria-label="Job list">
          <div class="jobs-list-in">
            <div class="jobs-controls">
              <div class="jobs-bar">
                <KindSwitch kind={state.kind} onKind={(k: Kind) => setQuery({ kind: k, job: null })} />
                <FiltersButton
                  open={filtersOpen}
                  count={filterCount}
                  busy={loading && !!list}
                  onClick={() => setFiltersOpen(!filtersOpen)}
                />
              </div>
              {wide && <SearchBox value={searchText} onInput={onSearch} />}
              {wide && filtersOpen && (
                <div class="filters-panel" id="job-filters">
                  {controls}
                </div>
              )}
              {!wide && q && (
                <p class="search-note">
                  Results for “{q}”
                  <button
                    type="button"
                    class="linkbtn"
                    onClick={() => {
                      setSearchText("");
                      setQuery({ q: "", job: null });
                    }}
                  >
                    Clear search
                  </button>
                </p>
              )}
            </div>
            {flash && (
              <div
                class={flash.tone === "error" ? "flash error" : "flash"}
                role={flash.tone === "error" ? "alert" : "status"}
              >
                <span>{flash.text}</span>
                {flash.undo && (
                  <button type="button" class="linkbtn" onClick={flash.undo}>
                    Undo
                  </button>
                )}
                <button type="button" class="linkbtn" onClick={() => showFlash(null)}>
                  Dismiss
                </button>
              </div>
            )}
            {body()}
          </div>
        </section>
        <section class="jobs-detail" aria-label="Selected job">
          <div class="jobs-detail-in">
            {selectedId !== null && (wide || detailOpen) ? (
              <JobDetailPane
                key={selectedId}
                row={selectedRow}
                detail={selectedDetail}
                detailError={detailError?.id === selectedId ? detailError.message : null}
                onRetry={() => void loadDetail(selectedId)}
                residence={residence}
                onOpen={opened}
                onToggleSeen={(j) => void setSeen(j, !j.viewed)}
                onBack={detailOpen ? back : undefined}
                showKeys={wide}
              />
            ) : (
              wide && list && items.length > 0 && <p class="jd-empty">Select a job to see why it fits.</p>
            )}
          </div>
        </section>
      </div>
      {!wide && filtersOpen && <FilterSheet onClose={() => setFiltersOpen(false)}>{controls}</FilterSheet>}
    </Page>
  );
}
