import type { ComponentChildren } from "preact";
import { useLayoutEffect } from "preact/hooks";

/** Sets the tab title: "Jobs · Lighthouse", or just "Lighthouse" for an empty title. */
export function usePageTitle(title: string): void {
  useLayoutEffect(() => {
    document.title = title ? `${title} · Lighthouse` : "Lighthouse";
  }, [title]);
}

interface Props {
  /** Tab title, without the app name. */
  title: string;
  /** Extra classes for page-specific layout (e.g. "settings", "auth"). */
  class?: string;
  busy?: boolean;
  children: ComponentChildren;
}

/** The shared page container: the one main landmark, page margins and width, and the tab title. */
export function Page({ title, class: extra, busy, children }: Props) {
  usePageTitle(title);
  return (
    <main id="main" class={extra ? `page ${extra}` : "page"} aria-busy={busy || undefined}>
      {children}
    </main>
  );
}
