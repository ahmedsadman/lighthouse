export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/** The server's message for an API error, or `fallback`. */
export function apiMessage(e: unknown, fallback: string): string {
  return e instanceof ApiError && e.message ? e.message : fallback;
}

let unauthorizedHandler: (() => void) | null = null;
let authenticated = false;

export function onUnauthorized(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

/** Whether a session is established. Only then does a 401 mean the session ended (and fire the handler, once);
 * a 401 from login, register or logout is just an answer for the caller. */
export function setAuthenticated(value: boolean): void {
  authenticated = value;
}

export async function request<T = void>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    let message = res.statusText;
    try {
      const data = await res.json();
      if (typeof data?.detail === "string") message = data.detail;
    } catch {
      /* non-JSON error body */
    }
    if (res.status === 401 && authenticated) {
      authenticated = false;
      unauthorizedHandler?.();
    }
    throw new ApiError(res.status, message);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

/** A message a person can act on, for a failed attempt to `action` ("load your jobs"): connection trouble, a
 * server fault, or the server's own words for anything else. Never a bare status text. */
export function humanError(e: unknown, action: string): string {
  if (!(e instanceof ApiError)) return `Couldn't ${action}. Check your connection and try again.`;
  if (e.status >= 500) return `Couldn't ${action}: something went wrong on the server. Try again in a minute.`;
  if (e.status === 404) return `Couldn't ${action}: it's no longer in your list.`;
  return e.message && e.message !== "Bad Request"
    ? `Couldn't ${action}: ${e.message}`
    : `Couldn't ${action}. Try again.`;
}
