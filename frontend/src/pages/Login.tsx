import { useLocation } from "preact-iso";
import { useState } from "preact/hooks";
import { ApiError, request } from "../api";
import { useActions } from "../actions";
import { Notice } from "../components/Notice";

export function Login() {
  const { refresh: onLoggedIn } = useActions();
  const { route } = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: Event) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await request("POST", "/api/auth/login", { email, password }, { skipAuthRedirect: true });
      await onLoggedIn();
      route("/");
    } catch (err) {
      setError(err instanceof ApiError && err.status === 401 ? "Incorrect email or password." : "Could not log in. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main class="card auth-card">
      <h1>Log in</h1>
      {error && <Notice tone="red">{error}</Notice>}
      <form onSubmit={submit}>
        <div class="field">
          <label for="email">Email</label>
          <input id="email" type="email" autocomplete="username" required value={email} onInput={(e) => setEmail(e.currentTarget.value)} />
        </div>
        <div class="field">
          <label for="password">Password</label>
          <input id="password" type="password" autocomplete="current-password" required value={password} onInput={(e) => setPassword(e.currentTarget.value)} />
        </div>
        <button class="btn primary" type="submit" disabled={busy}>Log in</button>
      </form>
      <p class="auth-alt">No account? <a href="/register">Register</a></p>
    </main>
  );
}
