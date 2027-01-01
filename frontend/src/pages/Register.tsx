import { useState } from "preact/hooks";
import { ApiError, request } from "../api";
import { Notice } from "../components/Notice";
import { Page } from "../components/Page";

export function Register() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  async function submit(e: Event) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await request("POST", "/api/auth/register", { email, password });
      setDone(true);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) setError("An account with this email already exists.");
      else if (err instanceof ApiError && err.status === 422) setError("Enter a valid email and a password of at least 8 characters.");
      else setError("Could not register. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <Page title="Registered" class="auth">
        <div class="card auth-card">
          <h1>Registered</h1>
          <Notice tone="amber">Thanks — your account is waiting for approval. You can log in and set up your search meanwhile.</Notice>
          <p class="auth-alt"><a href="/login">Go to log in</a></p>
        </div>
      </Page>
    );
  }

  return (
    <Page title="Create account" class="auth">
      <div class="card auth-card">
        <h1>Create account</h1>
        {error && <Notice tone="red">{error}</Notice>}
        <form onSubmit={submit}>
          <div class="field">
            <label for="email">Email</label>
            <input id="email" type="email" autocomplete="username" required value={email} onInput={(e) => setEmail(e.currentTarget.value)} />
          </div>
          <div class="field">
            <label for="password">Password</label>
            <input id="password" type="password" autocomplete="new-password" minLength={8} required value={password} onInput={(e) => setPassword(e.currentTarget.value)} />
          </div>
          <button class="btn primary" type="submit" disabled={busy}>Register</button>
        </form>
        <p class="auth-alt">Already registered? <a href="/login">Log in</a></p>
      </div>
    </Page>
  );
}
