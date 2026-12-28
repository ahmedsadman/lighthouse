import { LocationProvider, Route, Router, useLocation } from "preact-iso";
import { useCallback, useEffect, useState } from "preact/hooks";
import { ApiError, onUnauthorized, request } from "./api";
import { Notice } from "./components/Notice";
import { TopBar } from "./components/TopBar";
import { Me, MeContext } from "./me";
import { startSessionKeepAlive } from "./session";
import { About } from "./pages/About";
import { Admin } from "./pages/Admin";
import { Jobs } from "./pages/Jobs";
import { Login } from "./pages/Login";
import { Register } from "./pages/Register";
import { Settings } from "./pages/Settings";

type MeState = { kind: "loading" } | { kind: "anon" } | { kind: "blocked" } | { kind: "ok"; me: Me };

const PUBLIC_PATHS = ["/login", "/register", "/about"];

function Footer() {
  return (
    <footer class="footer">
      <a href="/about">About</a>
    </footer>
  );
}

function Shell() {
  const { path, route } = useLocation();
  const [state, setState] = useState<MeState>({ kind: "loading" });

  const refresh = useCallback(async () => {
    try {
      setState({ kind: "ok", me: await request<Me>("GET", "/api/me") });
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) setState({ kind: "blocked" });
      else if (err instanceof ApiError && err.status === 401) setState({ kind: "anon" });
      else throw err;
    }
  }, []);

  const logout = useCallback(async () => {
    try {
      await request("POST", "/api/auth/logout");
    } finally {
      setState({ kind: "anon" });
      route("/login");
    }
  }, [route]);

  useEffect(() => {
    onUnauthorized(() => {
      setState({ kind: "anon" });
      if (!PUBLIC_PATHS.includes(location.pathname)) route("/login");
    });
    return () => onUnauthorized(null);
  }, [route]);

  useEffect(() => {
    refresh().catch(() => setState({ kind: "anon" }));
  }, [refresh]);

  const loggedIn = state.kind === "ok";
  useEffect(() => {
    if (!loggedIn) return;
    return startSessionKeepAlive(() => request("POST", "/api/session/extend"));
  }, [loggedIn]);

  useEffect(() => {
    if (state.kind === "anon" && !PUBLIC_PATHS.includes(path)) route("/login", true);
  }, [state.kind, path, route]);

  if (state.kind === "loading") return <div class="shell" aria-busy="true" />;

  if (state.kind === "blocked") {
    return (
      <div class="shell">
        <main class="card auth-card">
          <Notice tone="red">Your account has been suspended or rejected.</Notice>
          <button type="button" class="btn" onClick={() => void logout()}>Log out</button>
        </main>
      </div>
    );
  }

  const routes = (
    <Router>
      <Route path="/login" component={() => <Login onLoggedIn={refresh} />} />
      <Route path="/register" component={Register} />
      <Route path="/about" component={About} />
      <Route path="/" component={Jobs} />
      <Route path="/settings" component={Settings} />
      <Route path="/admin" component={() => (state.kind === "ok" && state.me.is_admin ? <Admin /> : <Jobs />)} />
      <Route default component={() => <Jobs />} />
    </Router>
  );

  if (state.kind === "ok") {
    const value = { me: state.me, refresh, logout };
    return (
      <MeContext.Provider value={value}>
        <div class="shell">
          <TopBar />
          {routes}
          <Footer />
        </div>
      </MeContext.Provider>
    );
  }
  return (
    <div class="shell">
      {routes}
      <Footer />
    </div>
  );
}

export function App() {
  return (
    <LocationProvider>
      <Shell />
    </LocationProvider>
  );
}
