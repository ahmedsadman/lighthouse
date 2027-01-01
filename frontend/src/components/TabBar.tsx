import { useLocation } from "preact-iso";
import type { Me } from "../me";
import { LinkLabel, mainLinks } from "./navLinks";

/** Phone navigation: the main sections as a bottom tab bar (hidden on wide screens). */
export function TabBar({ me }: { me: Me }) {
  const { path } = useLocation();
  return (
    <nav class="tabbar" aria-label="Main">
      {mainLinks(me).map((l) => (
        <a key={l.href} href={l.href} aria-current={path === l.href ? "page" : undefined}>
          <span class="tab-icon">
            <l.icon />
          </span>
          <LinkLabel link={l} />
        </a>
      ))}
    </nav>
  );
}
