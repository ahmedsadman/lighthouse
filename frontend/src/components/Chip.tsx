import type { ComponentChildren } from "preact";

export function Chip({ children }: { children: ComponentChildren }) {
  return <span class="chip">{children}</span>;
}
