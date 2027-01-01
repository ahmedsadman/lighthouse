/** "5m ago" / "2h ago" / "3d ago"; "" for an invalid date. */
export function relativeAgo(iso: string, now = Date.now()): string {
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return "";
  const mins = Math.max(0, Math.floor((now - t) / 60000));
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

/** Relative within 7 days, otherwise "Dec 20"; "—" when missing, "" when invalid. */
export function formatPosted(iso: string | null, now = Date.now()): string {
  if (!iso) return "—";
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return "";
  if (now - t.getTime() > 7 * 24 * 3600000)
    return t.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
  return relativeAgo(iso, now);
}

/** "Dec 20, 14:05" in local time; "" when invalid. */
export function formatStamp(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

/** "Dec 5" (UTC); "" when invalid. */
export function formatDay(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? ""
    : d.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
}

/** "Dec 20, 2026" (UTC); "" when invalid. */
export function formatDate(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? ""
    : d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
}

/** Whole hours from `now` until `iso`, at least `min` (NaN when invalid). */
export function hoursUntil(iso: string, now = Date.now(), min = 1): number {
  return Math.max(min, Math.round((new Date(iso).getTime() - now) / 3600000));
}

/** The shared run status for the top bar: ["Updated 14h ago", "next in 32h"]; parts are left out when unknown. */
export function runStatus(lastIso: string | null, nextIso: string | null, now = Date.now()): string[] {
  const valid = (iso: string | null): iso is string => !!iso && !Number.isNaN(new Date(iso).getTime());
  const next = valid(nextIso)
    ? new Date(nextIso).getTime() - now < 3600000
      ? "<1h"
      : `${hoursUntil(nextIso, now)}h`
    : null;
  if (!valid(lastIso)) return next ? [`Next update in ${next}`] : [];
  const updated =
    now - new Date(lastIso).getTime() < 60000 ? "Updated just now" : `Updated ${relativeAgo(lastIso, now)}`;
  return next ? [updated, `next in ${next}`] : [updated];
}

/** "1h 19m", "14m" or "42s" (to the nearest unit); "—" when missing. */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || Number.isNaN(seconds)) return "—";
  const total = Math.max(0, Math.round(seconds));
  if (total < 60) return `${total}s`;
  const minutes = Math.round(total / 60);
  if (minutes < 60) return `${minutes}m`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}
