import { useState } from "preact/hooks";
import { ApiError, humanError, request } from "../api";
import { FieldError } from "../components/FieldError";
import { Notice } from "../components/Notice";
import { AuthCard, describedBy, emailProblem, MIN_PASSWORD, newPasswordProblem } from "./auth";

type Field = "email" | "password";

export function Register() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  // a field is checked once the person has left it (or tried to submit), then on every change
  const [touched, setTouched] = useState<Record<Field, boolean>>({ email: false, password: false });
  const [emailTaken, setEmailTaken] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  const problems: Record<Field, string | null> = { email: emailProblem(email), password: newPasswordProblem(password) };
  const shown = (f: Field) => (touched[f] ? problems[f] : null);
  const emailErr = emailTaken || !!shown("email");
  const passwordErr = shown("password");

  async function submit(e: Event) {
    e.preventDefault();
    setTouched({ email: true, password: true });
    setError(null);
    const first = (["email", "password"] as const).find((f) => problems[f]);
    if (first) {
      document.getElementById(first)?.focus();
      return;
    }
    setBusy(true);
    try {
      await request("POST", "/api/auth/register", { email: email.trim(), password });
      setDone(true);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setEmailTaken(true);
        document.getElementById("email")?.focus();
      } else if (err instanceof ApiError && err.status === 422) {
        setError(
          `Couldn't create your account: check the email address and use at least ${MIN_PASSWORD} characters for the password.`,
        );
      } else {
        setError(humanError(err, "create your account"));
      }
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <AuthCard title="Registered">
        <h1>Registered</h1>
        <Notice tone="amber">
          Thanks, your account is waiting for approval. You can log in and set up your search meanwhile.
        </Notice>
        <p class="auth-alt">
          <a href="/login">Go to log in</a>
        </p>
      </AuthCard>
    );
  }

  return (
    <AuthCard title="Create account">
      <h1>Create account</h1>
      <p class="auth-note">New accounts are approved by the admin before you can see jobs.</p>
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
            aria-invalid={emailErr ? "true" : undefined}
            aria-describedby={describedBy(emailErr && "email-err")}
            onInput={(e) => {
              setEmail(e.currentTarget.value);
              setEmailTaken(false);
            }}
            onBlur={(e) => e.currentTarget.value && setTouched((t) => ({ ...t, email: true }))}
          />
          {emailTaken ? (
            <FieldError id="email-err">
              An account with this email already exists. <a href="/login">Log in instead.</a>
            </FieldError>
          ) : (
            <FieldError id="email-err" text={shown("email")} />
          )}
        </div>
        <div class="field">
          <label for="password">Password</label>
          <p class="field-hint" id="password-hint">
            At least {MIN_PASSWORD} characters
          </p>
          <input
            id="password"
            type="password"
            autocomplete="new-password"
            minLength={MIN_PASSWORD}
            required
            value={password}
            aria-invalid={passwordErr ? "true" : undefined}
            aria-describedby={describedBy("password-hint", passwordErr && "password-err")}
            onInput={(e) => setPassword(e.currentTarget.value)}
            onBlur={(e) => e.currentTarget.value && setTouched((t) => ({ ...t, password: true }))}
          />
          <FieldError id="password-err" text={passwordErr} />
        </div>
        <button class="btn primary auth-submit" type="submit" disabled={busy}>
          {busy ? "Creating account…" : "Create account"}
        </button>
      </form>
      <p class="auth-alt">
        Already registered? <a href="/login">Log in</a>
      </p>
      <p class="auth-alt auth-how">
        <a href="/how-it-works">How it works</a>
      </p>
    </AuthCard>
  );
}
