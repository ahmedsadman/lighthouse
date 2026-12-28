import { useLocation } from "preact-iso";
import { useEffect, useRef, useState } from "preact/hooks";
import { useMe } from "../me";

export function TopBar() {
  const { me, logout } = useMe();
  const { path } = useLocation();
  const [open, setOpen] = useState(false);
  const navRef = useRef<HTMLElement>(null);

  const lastPath = useRef(path);
  useEffect(() => {
    if (lastPath.current !== path) {
      lastPath.current = path;
      setOpen(false);
    }
  }, [path]);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    const onDown = (e: MouseEvent) => {
      if (!navRef.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onDown);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onDown);
    };
  }, [open]);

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
      <nav class="nav" ref={navRef} aria-label="Main">
        {links.map((l) => (
          <a key={l.href} href={l.href} class={path === l.href ? "on" : ""} aria-current={path === l.href ? "page" : undefined}>
            {l.label}
          </a>
        ))}
        <button
          type="button"
          class="avatar"
          aria-label="Account menu"
         
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          {me.email.charAt(0).toUpperCase()}
        </button>
        {open && (
          <div class="menu">
            <div class="who">{me.email}</div>
            <button type="button" onClick={() => void logout()}>
              Log out
            </button>
          </div>
        )}
      </nav>
    </header>
  );
}
