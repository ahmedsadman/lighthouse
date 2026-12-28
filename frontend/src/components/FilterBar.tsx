export type Kind = "all" | "relocation" | "remote";

const KINDS: { value: Kind; label: string }[] = [
  { value: "all", label: "All" },
  { value: "relocation", label: "Relocation" },
  { value: "remote", label: "Remote" },
];

export function relativeAgo(iso: string, now = Date.now()): string {
  const mins = Math.max(0, Math.floor((now - new Date(iso).getTime()) / 60000));
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

interface Props {
  kind: Kind;
  onKind: (k: Kind) => void;
  minYoe: number | null;
  onMinYoe: (v: number | null) => void;
  hideViewed: boolean;
  onHideViewed: (v: boolean) => void;
  lastUpdatedAt: string | null;
}

export function FilterBar({ kind, onKind, minYoe, onMinYoe, hideViewed, onHideViewed, lastUpdatedAt }: Props) {
  return (
    <div class="filter-bar">
      <div class="filter-left">
        <div class="seg" role="group" aria-label="Job kind">
          {KINDS.map((k) => (
            <button type="button" class={kind === k.value ? "on" : ""} aria-pressed={kind === k.value} onClick={() => onKind(k.value)}>
              {k.label}
            </button>
          ))}
        </div>
        <div class="stepper" role="group" aria-label="Min YoE">
          <span class="muted">Min YoE</span>
          <button type="button" aria-label="Decrease min YoE" disabled={minYoe === null || minYoe <= 0} onClick={() => onMinYoe(Math.max(0, (minYoe ?? 0) - 1))}>
            −
          </button>
          <span class="num stepper-val" data-testid="min-yoe">{minYoe ?? "Any"}</span>
          <button type="button" aria-label="Increase min YoE" disabled={minYoe !== null && minYoe >= 40} onClick={() => onMinYoe((minYoe ?? 0) + 1)}>
            +
          </button>
          {minYoe !== null && (
            <button type="button" class="link" onClick={() => onMinYoe(null)}>
              clear
            </button>
          )}
        </div>
        <label class="toggle">
          <input type="checkbox" checked={hideViewed} onChange={(e) => onHideViewed((e.target as HTMLInputElement).checked)} />
          Hide viewed
        </label>
      </div>
      {lastUpdatedAt && <span class="updated num">Updated {relativeAgo(lastUpdatedAt)}</span>}
    </div>
  );
}
