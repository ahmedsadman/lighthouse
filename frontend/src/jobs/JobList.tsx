import { JobRow, formatYoe, postedLabel, skillsLine, verdict } from "./model";

interface EntryProps {
  job: JobRow;
  residence: string | null;
  selected: boolean;
  href: string;
  onSelect: (job: JobRow) => void;
}

/** One job in three lines: title and company; the verdict in its colour; experience, date, source and skills. */
export function JobEntry({ job, residence, selected, href, onSelect }: EntryProps) {
  const v = verdict(job, residence);
  const meta = [
    job.viewed ? "Seen" : "",
    job.closed ? "Closed" : "",
    formatYoe(job.yoe_min, job.yoe_max),
    postedLabel(job.posted_at, job.posted_at_approx),
    job.source_label,
  ].filter(Boolean);
  const skills = skillsLine(job.requirements);
  return (
    <li>
      <a
        class={job.viewed ? "job seen" : "job"}
        href={href}
        data-job={job.id}
        aria-current={selected ? "true" : undefined}
        onClick={(e) => {
          if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button !== 0) return; // let the browser open a tab
          e.preventDefault();
          e.stopPropagation(); // the router would push its own history entry
          onSelect(job);
        }}
      >
        <span class="job-mark" aria-hidden="true">
          {job.new && <span class="new-dot" />}
        </span>
        <span class="job-title">
          {job.new && <span class="vh">New: </span>}
          <span class="t">{job.title}</span> <span class="co">{job.company}</span>
        </span>
        <span class={`job-verdict v-${v.kind}`}>{v.text}</span>
        <span class="job-meta">
          {meta.join(" · ")}
          {skills && (
            <>
              {meta.length > 0 && " · "}
              <span class="skills">{skills}</span>
            </>
          )}
        </span>
      </a>
    </li>
  );
}

/** Placeholder entries for the first load. */
export function JobListSkeleton() {
  return (
    <ul class="feed" aria-hidden="true">
      {[0, 1, 2, 3, 4].map((i) => (
        <li key={i} class="job job-sk">
          <span class="job-mark" />
          <span class="sk" style={{ width: `${70 - (i % 3) * 12}%`, height: "16px" }} />
          <span class="sk" style={{ width: `${48 + (i % 2) * 14}%` }} />
          <span class="sk" style={{ width: "58%", height: "12px" }} />
        </li>
      ))}
    </ul>
  );
}
