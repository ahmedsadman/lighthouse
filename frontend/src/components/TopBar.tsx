import { useLocation } from "preact-iso";
import { useState } from "preact/hooks";
import { useMe } from "../me";

export function TopBar() {
  const { me, logout } = useMe();
  const { path } = useLocation();
  const [open, setOpen] = useState(false);
  const links = [
    { href: "/", label: "Jobs" },
    { href: "/settings", label: "Settings" },
    ...(me.is_admin ? [{ href: "/admin", label: "Admin" }] : []),
  ];
  return (
    <header class="top">
      <a class="brand" href="/">
        <span class="dot" aria-hidden="true" />
        Lighthouse
      </a>
      <nav class="nav" aria-label="Main">
        {links.map((l) => (
          <a key={l.href} href={l.href} class={path === l.href ? "on" : ""} aria-current={path === l.href ? "page" : undefined}>
            {l.label}
          </a>
        ))}
        <button
          type="button"
          class="avatar"
          aria-label="Account menu"
          aria-haspopup="menu"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          {me.email.charAt(0).toUpperCase()}
        </button>
        {open && (
          <div class="menu" role="menu">
            <div class="who">{me.email}</div>
            <button type="button" role="menuitem" onClick={() => void logout()}>
              Log out
            </button>
          </div>
        )}
      </nav>
    </header>
  );
}
