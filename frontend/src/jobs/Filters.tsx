import type { ComponentChildren } from "preact";
import { useEffect, useRef } from "preact/hooks";
import type { Kind } from "./model";

const KINDS: { value: Kind; label: string }[] = [
  { value: "all", label: "All" },
  { value: "relocation", label: "Move abroad" },
  { value: "remote", label: "Remote" },
];

export function KindSwitch({ kind, onKind }: { kind: Kind; onKind: (k: Kind) => void }) {
  return (
    <div class="seg" role="group" aria-label="Kind of job">
      {KINDS.map((k) => (
        <button type="button" key={k.value} aria-pressed={kind === k.value} onClick={() => onKind(k.value)}>
          {k.label}
        </button>
      ))}
    </div>
  );
}

const FiltersIcon = () => (
  <svg class="btn-icon" viewBox="0 0 24 24" aria-hidden="true">
    <path d="M4 7h10M18 7h2M4 17h4M12 17h8" />
    <circle cx="16" cy="7" r="2" />
    <circle cx="10" cy="17" r="2" />
  </svg>
);

interface FiltersButtonProps {
  open: boolean;
  count: number;
  busy: boolean;
  onClick: () => void;
}

/** Opens the filters; while the list is updating its icon turns into a spinner. */
export function FiltersButton({ open, count, busy, onClick }: FiltersButtonProps) {
  return (
    <button type="button" class="btn filters-btn" aria-expanded={open} aria-controls="job-filters" onClick={onClick}>
      {busy ? <span class="spinner" aria-hidden="true" /> : <FiltersIcon />}
      Filters
      {count > 0 && (
        <>
          <span class="count num" aria-hidden="true">{count}</span>
          <span class="vh">, {count} on</span>
        </>
      )}
    </button>
  );
}

export function SearchBox({ value, onInput }: { value: string; onInput: (v: string) => void }) {
  return (
    <label class="search">
      <svg class="btn-icon" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="11" cy="11" r="7" />
        <path d="m20 20-3.5-3.5" />
      </svg>
      <span class="vh">Search title or company</span>
      <input
        type="search"
        placeholder="Search title or company"
        value={value}
        maxLength={200}
        enterKeyHint="search"
        onInput={(e) => onInput((e.target as HTMLInputElement).value)}
      />
    </label>
  );
}

interface PanelProps {
  hideSeen: boolean;
  onHideSeen: (v: boolean) => void;
  minYoe: number | null;
  onMinYoe: (v: number | null) => void;
  /** Phone: the search box lives in the sheet. */
  search?: ComponentChildren;
}

export function FilterControls({ hideSeen, onHideSeen, minYoe, onMinYoe, search }: PanelProps) {
  return (
    <>
      {search}
      <label class="check">
        <input type="checkbox" checked={hideSeen} onChange={(e) => onHideSeen((e.target as HTMLInputElement).checked)} />
        Hide seen jobs
      </label>
      <div class="yoe" role="group" aria-labelledby="yoe-label" aria-describedby="yoe-hint">
        <div class="yoe-row">
          <span id="yoe-label" class="yoe-label">Minimum experience</span>
          <div class="yoe-step">
            <button type="button" aria-label="Decrease minimum experience" disabled={minYoe === null} onClick={() => onMinYoe(minYoe !== null && minYoe > 0 ? minYoe - 1 : null)}>
              <svg class="btn-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14" /></svg>
            </button>
            <span class="yoe-val num" data-testid="min-yoe" aria-live="polite">
              {minYoe === null ? "Any" : `${minYoe}+ yrs`}
            </span>
            <button type="button" aria-label="Increase minimum experience" disabled={minYoe !== null && minYoe >= 40} onClick={() => onMinYoe((minYoe ?? 0) + 1)}>
              <svg class="btn-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M12 5v14" /></svg>
            </button>
          </div>
        </div>
        <p id="yoe-hint" class="yoe-hint">
          Saved as your default, the same setting as in Settings. Jobs that don't state experience always show.
        </p>
      </div>
    </>
  );
}

interface SheetProps {
  onClose: () => void;
  children: ComponentChildren;
}

/** Phone: the filters as a bottom sheet. Escape or the backdrop closes it; focus returns to the opener. */
export function FilterSheet({ onClose, children }: SheetProps) {
  const sheet = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    sheet.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        close.current();
      } else if (e.key === "Tab" && sheet.current) {
        // keep focus inside the sheet
        const f = sheet.current.querySelectorAll<HTMLElement>("button:not(:disabled), input, a[href]");
        if (!f.length) return;
        const first = f[0];
        const last = f[f.length - 1];
        if (e.shiftKey && (document.activeElement === first || document.activeElement === sheet.current)) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      opener?.focus();
    };
  }, []);
  return (
    <>
      <div class="sheet-backdrop" onClick={onClose} />
      <div class="sheet" id="job-filters" role="dialog" aria-modal="true" aria-labelledby="sheet-title" tabIndex={-1} ref={sheet}>
        <div class="sheet-head">
          <h2 id="sheet-title">Filters</h2>
          <button type="button" class="btn primary" onClick={onClose}>Done</button>
        </div>
        {children}
      </div>
    </>
  );
}
