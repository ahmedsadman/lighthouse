import { Badge } from "./Badge";
import { Chip } from "./Chip";

export interface JobRow {
  id: number;
  url: string;
  posted_at: string | null;
  posted_at_approx: boolean;
  title: string;
  extra_roles: number;
  company: string;
  location: string;
  match_kind: string;
  badge: string;
  remote_label: string | null;
  requirements: string[];
  yoe_min: number | null;
  yoe_max: number | null;
  source: string;
  source_label: string;
  viewed: boolean;
  closed: boolean;
  new: boolean;
}

const BADGES: Record<string, { text: string; tone: "relocation" | "remote" | "unspecified" }> = {
  relocation_visa: { text: "Relocation + visa", tone: "relocation" },
  relocation: { text: "Relocation", tone: "relocation" },
  worldwide: { text: "Worldwide", tone: "remote" },
  your_region: { text: "Your region", tone: "remote" },
  unspecified: { text: "Unspecified", tone: "unspecified" },
};

export function formatYoe(min: number | null, max: number | null): string {
  if (min !== null && max !== null) return `${min}–${max}`;
  if (min !== null) return `${min}+`;
  return "—";
}

export function formatPosted(iso: string | null, now = Date.now()): string {
  if (!iso) return "—";
  const t = new Date(iso);
  const mins = Math.max(0, Math.floor((now - t.getTime()) / 60000));
  const hours = Math.floor(mins / 60);
  if (hours < 1) return `${mins}m ago`;
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days <= 7) return `${days}d ago`;
  return t.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
}

interface Props {
  items: JobRow[];
  onOpen: (job: JobRow) => void;
  onToggleViewed: (job: JobRow) => void;
}

export function JobsTable({ items, onOpen, onToggleViewed }: Props) {
  return (
    <table class="jobs">
      <thead>
        <tr>
          <th>Posted</th>
          <th>Title</th>
          <th>Company</th>
          <th>Location</th>
          <th>Requirements</th>
          <th>YoE</th>
          <th>Source</th>
          <th aria-label="Viewed" />
        </tr>
      </thead>
      <tbody>
        {items.map((j) => {
          const badge = BADGES[j.badge] ?? BADGES.unspecified;
          return (
            <tr key={j.id} class={`${j.viewed ? "viewed" : ""} ${j.closed ? "closed" : ""}`}>
              <td class={`when ${j.posted_at_approx ? "approx" : ""}`}>
                {j.posted_at_approx && j.posted_at ? "~" : ""}
                {formatPosted(j.posted_at)}
              </td>
              <td>
                {j.new && <span class="new-dot" aria-label="New" />}
                <a
                  class="job-title"
                  href={j.url}
                  title={j.title}
                  onClick={(e) => {
                    e.preventDefault();
                    onOpen(j);
                  }}
                >
                  {j.title}
                </a>
                {j.extra_roles > 0 && <span class="muted extra"> +{j.extra_roles} roles</span>}
                {j.closed && <span class="closed-tag"> Closed</span>}
              </td>
              <td>{j.company}</td>
              <td>
                <div class="loc">{j.location}</div>
                <Badge tone={badge.tone}>{badge.text}</Badge>
              </td>
              <td>
                {j.requirements.map((r) => (
                  <Chip>{r}</Chip>
                ))}
              </td>
              <td class="num">{formatYoe(j.yoe_min, j.yoe_max)}</td>
              <td class="src">{j.source_label}</td>
              <td>
                <button
                  type="button"
                  class="eye"
                  aria-label={j.viewed ? "Mark as not viewed" : "Mark as viewed"}
                  aria-pressed={j.viewed}
                  onClick={() => onToggleViewed(j)}
                >
                  {j.viewed ? "◉" : "○"}
                </button>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
