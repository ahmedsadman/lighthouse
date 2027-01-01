import type { ComponentChildren } from "preact";

/** An error under the control it is about; link it from the control with `aria-describedby={id}`. */
export function FieldError({ id, text, children }: { id: string; text?: string | null; children?: ComponentChildren }) {
  if (!text && !children) return null;
  return (
    <p class="field-err" id={id} role="alert">
      <svg class="btn-icon" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7.5v5.5M12 16.5v.01" />
      </svg>
      <span>{children ?? text}</span>
    </p>
  );
}
