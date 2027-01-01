import { LocationProvider, Route, Router, useLocation } from "preact-iso";
import { useCallback, useEffect, useMemo, useState } from "preact/hooks";
import { ApiError, onUnauthorized, request, setAuthenticated } from "./api";
import { Page } from "./components/Page";
import { TabBar } from "./components/TabBar";
import { TopBar } from "./components/TopBar";
import { Me, MeContext, useSession } from "./me";
import { loginPath, returnTarget, startSessionKeepAlive } from "./session";
import { HowItWorks } from "./pages/HowItWorks";
import { Admin } from "./pages/Admin";
import { Jobs } from "./pages/Jobs";
import { Login } from "./pages/Login";
import { Register } from "./pages/Register";
import { Settings } from "./pages/Settings";

/** Why an account can't use the app: the server says which in its 403 ("Account suspended"). */
type BlockedReason = "suspended" | "rejected" | null;

type MeState =
  { kind: "loading" } | { kind: "anon" } | { kind: "blocked"; reason: BlockedReason } | { kind: "ok"; me: Me };

const PUBLIC_PATHS = ["/login", "/register", "/about", "/how-it-works"];
const AUTH_PATHS = ["/login", "/register"];

function blockedReason(message: string): BlockedReason {
  if (/suspended/i.test(message)) return "suspended";
  if (/rejected/i.test(message)) return "rejected";
  return null;
}

const BLOCKED: Record<"suspended" | "rejected" | "unknown", { title: string; why: string }> = {
  suspended: {
    title: "Account suspended",
    why: "The admin of this Lighthouse has suspended your account, so you can't see jobs or change your search for now.",
  },
  rejected: {
    title: "Registration not approved",
    why: "The admin of this Lighthouse didn't approve this account, so it can't see jobs.",
  },
  unknown: {
    title: "Account not active",
    why: "This account can't see jobs right now.",
  },
};

/** A suspended or rejected account: which one, what to do next, and a way out. */
function Blocked({ reason, logout }: { reason: BlockedReason; logout: () => Promise<void> }) {
  const { title, why } = BLOCKED[reason ?? "unknown"];
  return (
    <div class="app">
      <TopBar />
      <Page title={title} class="auth">
        <div class="card auth-card">
          <h1>{title}</h1>
          <p>{why}</p>
          <p>Contact the admin of this Lighthouse if you think this is a mistake.</p>
          <button type="button" class="btn auth-submit" onClick={() => void logout()}>
            Log out
          </button>
        </div>
      </Page>
    </div>
  );
}

/** Startup: the bar and the outline of a page while the session is checked. */
function Booting() {
  return (
    <div class="app">
      <TopBar />
      <Page title="" busy>
        <p class="vh" role="status">
          Loading…
        </p>
        <div class="skeleton" aria-hidden="true">
          <span class="sk sk-h" />
          <span class="sk" />
          <span class="sk sk-short" />
          <span class="sk" />
          <span class="sk sk-short" />
        </div>
      </Page>
    </div>
  );
}

function AdminRoute() {
  const { me } = useSession();
  return me?.is_admin ? <Admin /> : <Jobs />;
}

function Shell() {
  const { path, route } = useLocation();
  const [state, setState] = useState<MeState>({ kind: "loading" });

  // The session ended (`expired`: a signed-in session, so say so) or never existed: show the login page unless the
  // current page is public, coming back to this page after logging in.
  const signedOut = useCallback(
    (expired = false) => {
      setState((s) => (s.kind === "anon" ? s : { kind: "anon" }));
      if (!PUBLIC_PATHS.includes(location.pathname))
        route(loginPath(location.pathname + location.search, expired), true);
    },
    [route],
  );

  const refresh = useCallback(async () => {
    try {
      const me = await request<Me>("GET", "/api/me");
      setAuthenticated(true);
      setState({ kind: "ok", me });
    } catch (err) {
      if (err instanceof ApiError && err.status === 403)
        setState({ kind: "blocked", reason: blockedReason(err.message) });
      else if (err instanceof ApiError && err.status === 401) signedOut();
      else throw err;
    }
  }, [signedOut]);

  const logout = useCallback(async () => {
    setAuthenticated(false); // a 401 from logout itself is not a session expiry
    try {
      await request("POST", "/api/auth/logout");
    } catch {
      /* session is dropped locally regardless */
    } finally {
      setState({ kind: "anon" });
      route("/login");
    }
  }, [route]);

  useEffect(() => {
    onUnauthorized(() => signedOut(true));
    return () => onUnauthorized(null);
  }, [signedOut]);

  useEffect(() => {
    refresh().catch(() => setState({ kind: "anon" }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []); // once: `refresh` changes identity with the route

  const session = useMemo(
    () => ({ me: state.kind === "ok" ? state.me : null, refresh, logout }),
    [state, refresh, logout],
  );

  const loggedIn = state.kind === "ok";
  useEffect(() => {
    if (!loggedIn) return;
    return startSessionKeepAlive(() => request("POST", "/api/session/extend"));
  }, [loggedIn]);

  // Reads the live location, not `path`: the login page may already have moved on to its return target.
  useEffect(() => {
    if (state.kind === "ok" && AUTH_PATHS.includes(location.pathname)) route(returnTarget(location.search), true);
  }, [state.kind, path, route]);

  useEffect(() => {
    if (state.kind === "anon" && !PUBLIC_PATHS.includes(location.pathname)) {
      route(loginPath(location.pathname + location.search, false), true);
    }
  }, [state.kind, path, route]);

  if (state.kind === "loading") return <Booting />;

  if (state.kind === "blocked") return <Blocked reason={state.reason} logout={logout} />;

  const routes = (
    <Router>
      <Route path="/login" component={Login} />
      <Route path="/register" component={Register} />
      <Route path="/how-it-works" component={HowItWorks} />
      <Route path="/about" component={HowItWorks} />
      <Route path="/" component={Jobs} />
      <Route path="/settings" component={Settings} />
      <Route path="/admin" component={AdminRoute} />
      <Route default component={Jobs} />
    </Router>
  );

  return (
    <MeContext.Provider value={session}>
      <div class={state.kind === "ok" ? "app with-tabbar" : "app"}>
        {/* login and register carry the wordmark in their own title block */}
        {!(state.kind === "anon" && AUTH_PATHS.includes(path)) && <TopBar />}
        {routes}
        {state.kind === "ok" && <TabBar me={state.me} />}
      </div>
    </MeContext.Provider>
  );
}

export function App() {
  return (
    <LocationProvider>
      <Shell />
    </LocationProvider>
  );
}
