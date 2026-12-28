import type { ComponentChildren } from "preact";

export function Notice({ tone = "blue", children }: { tone?: "blue" | "amber" | "red"; children: ComponentChildren }) {
  return (
    <div class={`notice ${tone === "blue" ? "" : tone}`} role={tone === "red" ? "alert" : "status"}>
      {children}
    </div>
  );
}
