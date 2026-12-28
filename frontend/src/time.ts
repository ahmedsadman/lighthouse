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
  if (now - t.getTime() > 7 * 24 * 3600000) return t.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
  return relativeAgo(iso, now);
}
