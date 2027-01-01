import { useLocation } from "preact-iso";
import { useEffect, useRef, useState } from "preact/hooks";
import { Me, useSession } from "../me";
import { runStatus } from "../time";
import { LinkLabel, mainLinks } from "./navLinks";

function RunStatus({ me }: { me: Me }) {
  const parts = runStatus(me.last_updated_at, me.next_run_at);
  if (!parts.length) return null;
  return (
    <p class="run-status" data-testid="run-status">
      <span>{parts[0]}</span>
      {parts[1] && (
        <>
          <span class="sep"> · </span>
          <span>{parts[1]}</span>
        </>
      )}
    </p>
  );
}

function AccountMenu({ me, logout }: { me: Me; logout: () => Promise<void> }) {
  const { path } = useLocation();
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);

  const lastPath = useRef(path);
  useEffect(() => {
    if (lastPath.current !== path) {
      lastPath.current = path;
      setOpen(false);
    }
  }, [path]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      button.current?.focus();
    };
    const onDown = (e: MouseEvent) => {
      if (!wrap.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onDown);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onDown);
    };
  }, [open]);

  return (
    <div class="account" ref={wrap}>
      <button
        ref={button}
        type="button"
        class="account-btn"
        aria-label="Account menu"
        aria-expanded={open}
        aria-controls="account-menu"
        onClick={() => setOpen(!open)}
      >
        <span class="avatar" aria-hidden="true">
          {me.email.charAt(0).toUpperCase()}
        </span>
      </button>
      {open && (
        <div class="menu" id="account-menu">
          <p class="who">
            <span>Signed in as</span>
            <b>{me.email}</b>
          </p>
          <a href="/how-it-works">How it works</a>
          <button type="button" onClick={() => void logout()}>
            Log out
          </button>
        </div>
      )}
    </div>
  );
}

/** The app bar. Signed out (or while starting up) it carries only the wordmark. */
export function TopBar() {
  const { me, logout } = useSession();
  const { path } = useLocation();
  return (
    <header class="topbar">
      <div class="topbar-in">
        <a class="wordmark" href="/">
          Lighthouse
        </a>
        {me && (
          <>
            <nav class="topnav" aria-label="Main">
              {mainLinks(me).map((l) => (
                <a key={l.href} href={l.href} aria-current={path === l.href ? "page" : undefined}>
                  <LinkLabel link={l} />
                </a>
              ))}
            </nav>
            <span class="topbar-sounding" aria-hidden="true" />
            <div class="topbar-end">
              <RunStatus me={me} />
              <AccountMenu me={me} logout={logout} />
            </div>
          </>
        )}
      </div>
    </header>
  );
}
