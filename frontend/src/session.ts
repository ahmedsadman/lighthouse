export function startSessionKeepAlive(extend: () => Promise<void>, intervalMs = 60_000): () => void {
  const tick = () => {
    extend().catch(() => {
      /* a 401 is handled by the API client; other errors retry next tick */
    });
  };
  tick();
  const id = setInterval(tick, intervalMs);
  return () => clearInterval(id);
}

const AUTH_PATHS = ["/login", "/register"];
const BASE = "https://lighthouse.invalid";

/** A place to return to after logging in: a path on this site (with its query and hash), or null for anything
 * else (other origins, protocol-relative or backslash tricks, the auth pages themselves). */
export function safeReturnPath(raw: string | null | undefined): string | null {
  // eslint-disable-next-line no-control-regex -- control characters are exactly what this rejects
  if (!raw || !raw.startsWith("/") || raw.startsWith("//") || /[\\\u0000-\u001f\u007f]/.test(raw)) return null;
  let url: URL;
  try {
    url = new URL(raw, BASE);
  } catch {
    return null;
  }
  if (url.origin !== BASE || AUTH_PATHS.includes(url.pathname)) return null;
  return url.pathname + url.search + url.hash;
}

/** The login page for a visitor who was at `from` (path + query): it returns there after logging in, and says the
 * session expired when `expired` (a signed-in session ended, not a first visit or a logout). */
export function loginPath(from: string, expired: boolean): string {
  const params = new URLSearchParams();
  if (expired) params.set("expired", "1");
  const next = safeReturnPath(from);
  if (next && next !== "/") params.set("next", next);
  const query = params.toString();
  return query ? `/login?${query}` : "/login";
}

/** Where the login page sends a person once they are in: its safe `?next=`, or the Jobs page. */
export function returnTarget(search: string): string {
  return safeReturnPath(new URLSearchParams(search).get("next")) ?? "/";
}
