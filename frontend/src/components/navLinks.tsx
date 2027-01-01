import type { JSX } from "preact";
import type { Me } from "../me";

export interface NavLink {
  href: string;
  label: string;
  icon: () => JSX.Element;
  /** Shown next to the label (pending approvals on Admin). */
  count?: number;
}

const JobsIcon = () => (
  <svg class="icon" viewBox="0 0 24 24" aria-hidden="true">
    <rect x="3" y="7" width="18" height="13" rx="2" />
    <path d="M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2M3 13h18" />
  </svg>
);

// Gear from Lucide (ISC licence), same 24px grid and stroke as the other icons.
const SettingsIcon = () => (
  <svg class="icon" viewBox="0 0 24 24" aria-hidden="true">
    <path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z" />
    <circle cx="12" cy="12" r="3" />
  </svg>
);

const AdminIcon = () => (
  <svg class="icon" viewBox="0 0 24 24" aria-hidden="true">
    <path d="M12 3 4 6v6c0 4.5 3.4 8.2 8 9 4.6-.8 8-4.5 8-9V6l-8-3Z" />
    <path d="m9 12 2 2 4-4" />
  </svg>
);

/** The main sections, shared by the desktop tabs and the phone tab bar. */
export function mainLinks(me: Me): NavLink[] {
  return [
    { href: "/", label: "Jobs", icon: JobsIcon },
    { href: "/settings", label: "Settings", icon: SettingsIcon },
    ...(me.is_admin ? [{ href: "/admin", label: "Admin", icon: AdminIcon, count: me.pending_approvals ?? 0 }] : []),
  ];
}

/** The label plus an optional count as text ("Admin · 2"); the count is read out as words. */
export function LinkLabel({ link }: { link: NavLink }) {
  const n = link.count ?? 0;
  return (
    <span class="label">
      {link.label}
      {n > 0 && (
        <>
          <span class="num" aria-hidden="true">
            {" "}
            · {n}
          </span>
          <span class="vh">
            , {n} pending approval{n === 1 ? "" : "s"}
          </span>
        </>
      )}
    </span>
  );
}
