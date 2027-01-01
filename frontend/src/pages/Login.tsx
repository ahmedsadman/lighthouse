import { useLocation } from "preact-iso";
import { useState } from "preact/hooks";
import { ApiError, humanError, request } from "../api";
import { FieldError } from "../components/FieldError";
import { Notice } from "../components/Notice";
import { useSession } from "../me";
import { returnTarget } from "../session";
import { AuthCard, describedBy, emailProblem } from "./auth";

type Field = "email" | "password";

export function Login() {
  const { refresh: onLoggedIn } = useSession();
  const { route, query } = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<Partial<Record<Field, string>>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const expired = query.expired === "1";

  function problems() {
    const out: Partial<Record<Field, string>> = {};
    const e = emailProblem(email);
    if (e) out.email = e;
    if (!password) out.password = "Enter your password.";
    return out;
  }

  async function submit(e: Event) {
    e.preventDefault();
    const found = problems();
    setErrors(found);
    setError(null);
    const first = (["email", "password"] as const).find((f) => found[f]);
    if (first) {
      document.getElementById(first)?.focus();
      return;
    }
    setBusy(true);
    try {
      await request("POST", "/api/auth/login", { email: email.trim(), password });
      await onLoggedIn();
      route(returnTarget(location.search), true);
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 401 ? "Incorrect email or password." : humanError(err, "log you in"),
      );
    } finally {
      setBusy(false);
    }
  }

  // an error clears as soon as the field is fixed, not on every keystroke before that
  function edit(field: Field, value: string) {
    if (field === "email") setEmail(value);
    else setPassword(value);
    if (!errors[field]) return;
    const fixed = field === "email" ? !emailProblem(value) : !!value;
    if (fixed) setErrors({ ...errors, [field]: undefined });
  }

  return (
    <AuthCard title="Log in">
      <h1>Log in</h1>
      {expired && !error && <Notice tone="amber">Your session expired. Log in again to continue.</Notice>}
      {error && <Notice tone="red">{error}</Notice>}
      <form onSubmit={submit} noValidate>
        <div class="field">
          <label for="email">Email</label>
          <input
            id="email"
            type="email"
            autocomplete="username"
            required
            value={email}
            aria-invalid={errors.email ? "true" : undefined}
            aria-describedby={describedBy(errors.email && "email-err")}
            onInput={(e) => edit("email", e.currentTarget.value)}
          />
          <FieldError id="email-err" text={errors.email} />
        </div>
        <div class="field">
          <label for="password">Password</label>
          <input
            id="password"
            type="password"
            autocomplete="current-password"
            required
            value={password}
            aria-invalid={errors.password ? "true" : undefined}
            aria-describedby={describedBy(errors.password && "password-err")}
            onInput={(e) => edit("password", e.currentTarget.value)}
          />
          <FieldError id="password-err" text={errors.password} />
        </div>
        <button class="btn primary auth-submit" type="submit" disabled={busy}>
          {busy ? "Logging in…" : "Log in"}
        </button>
      </form>
      <p class="auth-alt">
        No account? <a href="/register">Create an account</a>
      </p>
      <p class="auth-alt auth-how">
        <a href="/how-it-works">How it works</a>
      </p>
    </AuthCard>
  );
}
