import { useLayoutEffect, useRef, useState } from "preact/hooks";
import { formatDate } from "../time";
import { JobDetail, JobRow, formatYoe, placeName, postedLabel, remoteScopeText, verdict, whereLine } from "./model";

/** A list row for a job known only from its detail (opened from a link, or outside the loaded page). */
export function rowFromDetail(d: JobDetail): JobRow {
  return {
    id: d.id,
    url: d.url,
    posted_at: d.posted_at,
    posted_at_approx: d.posted_at_approx,
    title: d.titles[0] ?? "",
    extra_roles: Math.max(0, d.titles.length - 1),
    company: d.company,
    location: "",
    match_kind: d.match_kind,
    badge: d.badge,
    remote_label: d.remote_label,
    requirements: d.requirements,
    yoe_min: d.yoe_min,
    yoe_max: d.yoe_max,
    source: d.source,
    source_label: d.source_label,
    viewed: d.viewed,
    closed: d.closed,
    new: d.new,
    place: d.locations[0] ?? null,
    locations_count: d.locations.length,
    work_mode: d.work_mode,
    remote_scope_type: d.remote_scope_type,
    remote_scope_count: d.remote_scope_values.length,
  };
}

/** Lists longer than this collapse behind "Show all". */
const FOLD = 6;
/** Raw location text longer than this collapses too. */
const RAW_FOLD = 140;

/** A long list: the first few inline, the rest behind a native disclosure. */
function Fold({ items, max }: { items: string[]; max: number }) {
  if (items.length <= max) return <>{items.join(" · ")}</>;
  return (
    <details class="fold">
      <summary>
        <span class="fold-preview">{items.slice(0, max).join(" · ")} </span>
        <span class="fold-more">and {items.length - max} more</span>
        <span class="fold-less">Show fewer</span>
      </summary>
      <p>{items.join(" · ")}</p>
    </details>
  );
}

function AsPosted({ text }: { text: string }) {
  if (text.length <= RAW_FOLD) return <>{text}</>;
  return (
    <details class="fold">
      <summary>
        <span class="fold-preview">{text.slice(0, RAW_FOLD).replace(/[\s,;·|/-]+\S*$/, "")}… </span>
        <span class="fold-more">show all</span>
        <span class="fold-less">Show less</span>
      </summary>
      <p>{text}</p>
    </details>
  );
}

/** The posting's own wording, clamped to three lines with "Show all" when it runs longer. */
function Clamped({ text, id }: { text: string; id: string }) {
  const ref = useRef<HTMLQuoteElement>(null);
  const [open, setOpen] = useState(false);
  const [overflows, setOverflows] = useState(false);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || open) return;
    const check = () => setOverflows(el.scrollHeight > el.clientHeight + 1);
    check();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(check);
    ro.observe(el);
    return () => ro.disconnect();
  }, [text, open]);
  return (
    <>
      <blockquote ref={ref} id={id} class={open ? undefined : "clamp"}>
        “{text}”
      </blockquote>
      {(overflows || open) && (
        <button
          type="button"
          class="linkbtn jd-ev-more"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen(!open)}
        >
          {open ? "Show less" : "Show all"}
        </button>
      )}
    </>
  );
}

const NOT_CAPTURED = "The posting's wording wasn't captured.";

/** The quoted posted location already names (nearly) every allowed country: a "Remote from" row would repeat it. */
function quoteListsScope(d: JobDetail): boolean {
  if (d.remote_scope_type !== "countries" || !d.location_raw) return false;
  const names = remoteScopeText("countries", d.remote_scope_values).split(" · ").filter(Boolean);
  if (names.length === 0) return false;
  const raw = d.location_raw.toLowerCase();
  const hits = names.filter((n) => raw.includes(n.toLowerCase())).length;
  return hits / names.length >= 0.8;
}

/** Remote jobs open to a list of countries often repeat that list as their locations: show it once. */
function repeatsScope(d: JobDetail): boolean {
  if (d.remote_scope_type !== "countries") return false;
  const scope = new Set(
    d.remote_scope_values.filter((v): v is string => typeof v === "string").map((v) => v.toUpperCase()),
  );
  return d.locations.every((p) => !p.city && !!p.country && scope.has(p.country));
}

const ExternalIcon = () => (
  <svg class="btn-icon" viewBox="0 0 24 24" aria-hidden="true">
    <path d="M7 17 17 7M8 7h9v9" />
  </svg>
);

interface Props {
  row: JobRow | null;
  detail: JobDetail | null;
  detailError: string | null;
  onRetry: () => void;
  residence: string | null;
  onOpen: (job: JobRow) => void;
  onToggleSeen: (job: JobRow) => void;
  /** Phone: back to the list. */
  onBack?: () => void;
  /** Wide screens: show the keyboard shortcuts. */
  showKeys: boolean;
}

export function JobDetailPane({
  row,
  detail,
  detailError,
  onRetry,
  residence,
  onOpen,
  onToggleSeen,
  onBack,
  showKeys,
}: Props) {
  const job = row ?? (detail ? rowFromDetail(detail) : null);
  if (!job) {
    if (detailError) {
      return (
        <div class="jd">
          {onBack && <BackButton onBack={onBack} />}
          <p class="jd-error" role="alert">
            {detailError}
          </p>
          <button type="button" class="btn" onClick={onRetry}>
            Try again
          </button>
        </div>
      );
    }
    return (
      <div class="jd" aria-busy="true">
        {onBack && <BackButton onBack={onBack} />}
        <p class="vh" role="status">
          Loading the job…
        </p>
        <div class="skeleton" aria-hidden="true">
          <span class="sk sk-h" />
          <span class="sk sk-short" />
          <span class="sk" />
        </div>
      </div>
    );
  }
  const v = verdict(job, residence);
  const ev = detail?.evidence;
  const quotes = [...new Set([ev?.visa, ev?.relocation].filter((q): q is string => !!q))];
  const otherTitles = detail ? detail.titles.slice(1) : [];
  const where = detail ? whereLine(detail.locations, detail.work_mode) : "";
  const remote = job.match_kind === "remote";
  const posted = postedLabel(job.posted_at, job.posted_at_approx);
  const date = job.posted_at ? formatDate(job.posted_at) : "";

  return (
    <article class="jd" aria-labelledby="jd-title">
      {onBack && <BackButton onBack={onBack} />}
      <h1 id="jd-title" class="jd-title" tabIndex={-1}>
        {job.title}
      </h1>
      <p class="jd-where">
        <b>{job.company}</b>
        {where && <> · {where}</>}
      </p>
      {otherTitles.length > 0 && <p class="jd-also">Also listed as {otherTitles.join(", ")}</p>}

      <p class={`jd-verdict v-${v.kind}`}>{v.text}</p>
      {v.kind === "unknown" && (
        <p class="jd-note">
          {job.remote_label === "your_region"
            ? "Open to some countries only. Add where you live in Settings so Lighthouse can check them for you."
            : "The posting doesn't say where you can work from. Check before you apply."}
        </p>
      )}
      {job.closed && <p class="jd-note">This posting has closed.</p>}

      {detail && (
        <div class="jd-ev">
          <h2 class="caps">
            {!remote && quotes.length === 0 && ev?.listed_with_visa ? `From ${job.source_label}` : "From the posting"}
          </h2>
          {remote ? (
            detail.location_raw ? (
              <Clamped key={job.id} text={detail.location_raw} id={`jd-ev-${job.id}`} />
            ) : (
              <p class="jd-ev-none">{NOT_CAPTURED}</p>
            )
          ) : quotes.length > 0 ? (
            quotes.map((q) => <blockquote key={q}>“{q}”</blockquote>)
          ) : ev?.listed_with_visa ? (
            <p class="jd-ev-none">
              {job.source_label} lists this job with visa sponsorship. The posting's own wording wasn't captured.
            </p>
          ) : (
            <p class="jd-ev-none">{NOT_CAPTURED}</p>
          )}
        </div>
      )}

      {detailError && (
        <p class="jd-error" role="alert">
          {detailError}{" "}
          <button type="button" class="linkbtn" onClick={onRetry}>
            Try again
          </button>
        </p>
      )}

      <dl class="facts" aria-busy={!detail && !detailError ? "true" : undefined}>
        <div>
          <dt>Experience</dt>
          <dd>{formatYoe(job.yoe_min, job.yoe_max, true) || <em>Not stated</em>}</dd>
        </div>
        <div>
          <dt>Skills</dt>
          <dd>{(detail?.requirements ?? job.requirements).join(" · ") || <em>Not listed</em>}</dd>
        </div>
        {remote && detail && !quoteListsScope(detail) && (
          <div>
            <dt>Remote from</dt>
            <dd>
              {detail.remote_scope_type === "countries" ? (
                <Fold items={remoteScopeText("countries", detail.remote_scope_values).split(" · ")} max={FOLD} />
              ) : (
                remoteScopeText(detail.remote_scope_type, detail.remote_scope_values)
              )}
            </dd>
          </div>
        )}
        {detail && detail.locations.length > 0 && !(remote && repeatsScope(detail)) && (
          <div>
            <dt>{detail.locations.length === 1 ? "Location" : `Locations (${detail.locations.length})`}</dt>
            <dd>
              <Fold items={detail.locations.map((p) => placeName(p))} max={FOLD} />
            </dd>
          </div>
        )}
        {!remote && detail?.location_raw && (!detail.locations.length || detail.location_raw.length > 80) && (
          <div>
            <dt>As posted</dt>
            <dd>
              <AsPosted text={detail.location_raw} />
            </dd>
          </div>
        )}
        <div>
          <dt>Source</dt>
          <dd>{job.source_label}</dd>
        </div>
        <div>
          <dt>Posted</dt>
          <dd>
            {!date ? (
              <em>Not stated</em>
            ) : job.posted_at_approx ? (
              <>No date on the posting; Lighthouse found it on {date}.</>
            ) : (
              <>
                {posted} <span class="muted">· {date}</span>
              </>
            )}
          </dd>
        </div>
      </dl>

      <div class="jd-actions">
        <a class="btn primary" href={job.url} target="_blank" rel="noopener noreferrer" onClick={() => onOpen(job)}>
          Open posting <ExternalIcon />
          <span class="vh"> (opens in a new tab)</span>
        </a>
        <button type="button" class="btn" aria-pressed={job.viewed} onClick={() => onToggleSeen(job)}>
          {job.viewed ? "Mark unseen" : "Mark seen"}
        </button>
      </div>
      <p class="jd-how">
        <a href="/how-it-works#verdicts">How verdicts are checked</a>
      </p>
      {showKeys && (
        <p class="jd-keys">
          Keys: <kbd>j</kbd> <kbd>k</kbd> next and previous · <kbd>o</kbd> open posting · <kbd>v</kbd> seen
        </p>
      )}
    </article>
  );
}

function BackButton({ onBack }: { onBack: () => void }) {
  return (
    <button type="button" class="jd-back" onClick={onBack}>
      <svg class="btn-icon" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M15 18 9 12l6-6" />
      </svg>
      Jobs
    </button>
  );
}
