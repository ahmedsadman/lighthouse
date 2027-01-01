import type { ComponentChildren } from "preact";
import { Page } from "../components/Page";

/** What Lighthouse is, in one line (PRODUCT.md). */
export const TAGLINE = "Finds jobs abroad with visa or relocation support, and remote jobs open to where you live.";

export const MIN_PASSWORD = 8;

export function emailProblem(value: string): string | null {
  const v = value.trim();
  if (!v) return "Enter your email.";
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(v)) return "Enter an email address like name@example.com.";
  return null;
}

export function newPasswordProblem(value: string): string | null {
  if (!value) return `Choose a password of at least ${MIN_PASSWORD} characters.`;
  if (value.length < MIN_PASSWORD) return `Use at least ${MIN_PASSWORD} characters (${value.length} so far).`;
  return null;
}

/** `aria-describedby` from the ids that are present. */
export function describedBy(...ids: (string | false | null | undefined)[]): string | undefined {
  const s = ids.filter(Boolean).join(" ");
  return s || undefined;
}

/** The signed-out page frame: the wordmark and what Lighthouse does, above the form. */
export function AuthCard({ title, children }: { title: string; children: ComponentChildren }) {
  return (
    <Page title={title} class="auth">
      <div class="card auth-card">
        <div class="auth-brand">
          <p class="wordmark">Lighthouse</p>
          <p class="auth-tagline">{TAGLINE}</p>
        </div>
        {children}
      </div>
    </Page>
  );
}
