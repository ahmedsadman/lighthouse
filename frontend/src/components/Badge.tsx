import type { ComponentChildren } from "preact";

export function Badge({ tone = "unspecified", children }: { tone?: "relocation" | "remote" | "unspecified"; children: ComponentChildren }) {
  return <span class={`badge ${tone === "unspecified" ? "" : tone}`}>{children}</span>;
}
