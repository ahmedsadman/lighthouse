import { LocationProvider, Route, Router, useLocation } from "preact-iso";
import { useCallback, useEffect, useMemo, useState } from "preact/hooks";
import { ApiError, onUnauthorized, request, setAuthenticated } from "./api";
import { Notice } from "./components/Notice";
import { Page } from "./components/Page";
import { TabBar } from "./components/TabBar";
import { TopBar } from "./components/TopBar";
import { Me, MeContext, useSession } from "./me";
import { startSessionKeepAlive } from "./session";
import { About } from "./pages/About";
import { Admin } from "./pages/Admin";
import { Jobs } from "./pages/Jobs";
import { Login } from "./pages/Login";
import { Register } from "./pages/Register";
import { Settings } from "./pages/Settings";

type MeState = { kind: "loading" } | { kind: "anon" } | { kind: "blocked" } | { kind: "ok"; me: Me };

const PUBLIC_PATHS = ["/login", "/register", "/about"];

/** Startup: the bar and the outline of a page while the session is checked. */
function Booting() {
  return (
    <div class="app">
      <TopBar />
      <Page title="" busy>
        <p class="vh" role="status">Loading…</p>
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

  // The session ended (or never existed): show the login page unless the current page is public.
  const signedOut = useCallback(() => {
    setState((s) => (s.kind === "anon" ? s : { kind: "anon" }));
    if (!PUBLIC_PATHS.includes(location.pathname)) route("/login");
  }, [route]);

  const refresh = useCallback(async () => {
    try {
      const me = await request<Me>("GET", "/api/me");
      setAuthenticated(true);
      setState({ kind: "ok", me });
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) setState({ kind: "blocked" });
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
    onUnauthorized(signedOut);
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

  useEffect(() => {
    if (state.kind === "ok" && (path === "/login" || path === "/register")) route("/", true);
  }, [state.kind, path, route]);

  useEffect(() => {
    if (state.kind === "anon" && !PUBLIC_PATHS.includes(path)) route("/login", true);
  }, [state.kind, path, route]);

  if (state.kind === "loading") return <Booting />;

  if (state.kind === "blocked") {
    return (
      <div class="app">
        <TopBar />
        <Page title="Account blocked" class="auth">
          <div class="card auth-card">
            <Notice tone="red">Your account has been suspended or rejected.</Notice>
            <button type="button" class="btn" onClick={() => void logout()}>Log out</button>
          </div>
        </Page>
      </div>
    );
  }

  const routes = (
    <Router>
      <Route path="/login" component={Login} />
      <Route path="/register" component={Register} />
      <Route path="/about" component={About} />
      <Route path="/" component={Jobs} />
      <Route path="/settings" component={Settings} />
      <Route path="/admin" component={AdminRoute} />
      <Route default component={Jobs} />
    </Router>
  );

  return (
    <MeContext.Provider value={session}>
      <div class={state.kind === "ok" ? "app with-tabbar" : "app"}>
        <TopBar />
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
