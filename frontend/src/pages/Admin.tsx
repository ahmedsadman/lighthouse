import { useEffect, useRef, useState } from "preact/hooks";
import { Page } from "../components/Page";
import { useSession } from "../me";
import { AdminRuns } from "./AdminRuns";
import { AdminUsers, useUsers } from "./AdminUsers";

type Tab = "users" | "runs";
const TABS: Tab[] = ["users", "runs"];

function tabFromHash(): Tab {
  return window.location.hash === "#runs" ? "runs" : "users";
}

export function Admin() {
  const [tab, setTab] = useState<Tab>(tabFromHash);
  const users = useUsers();
  const pending = users.users.filter((u) => u.status === "pending").length;
  const { me, refresh } = useSession();
  const tabRefs = useRef<Record<Tab, HTMLButtonElement | null>>({ users: null, runs: null });

  // Keep the pending count in the top bar in step with approvals made here (only when this list changes).
  useEffect(() => {
    if (users.loaded && me?.pending_approvals != null && me.pending_approvals !== pending) void refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [users.loaded, pending]);

  // #users / #runs deep links also work while the page is open (e.g. the pending count in the top bar)
  useEffect(() => {
    const onHash = () => setTab(tabFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  function select(t: Tab, focus = false) {
    setTab(t);
    window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}#${t}`);
    if (focus) tabRefs.current[t]?.focus();
  }

  function onKeyDown(e: KeyboardEvent) {
    const at = TABS.indexOf(tab);
    const to =
      e.key === "ArrowRight"
        ? TABS[(at + 1) % TABS.length]
        : e.key === "ArrowLeft"
          ? TABS[(at - 1 + TABS.length) % TABS.length]
          : e.key === "Home"
            ? TABS[0]
            : e.key === "End"
              ? TABS[TABS.length - 1]
              : null;
    if (!to) return;
    e.preventDefault();
    select(to, true);
  }

  const tabProps = (t: Tab) => ({
    ref: (el: HTMLButtonElement | null) => {
      tabRefs.current[t] = el;
    },
    type: "button" as const,
    role: "tab" as const,
    id: `tab-${t}`,
    "aria-selected": tab === t,
    "aria-controls": `panel-${t}`,
    tabIndex: tab === t ? 0 : -1,
    class: tab === t ? "on" : "",
    onClick: () => select(t),
  });

  return (
    <Page title="Admin" class="admin">
      <h1>Admin</h1>
      <div class="tabs" role="tablist" aria-label="Admin sections" onKeyDown={onKeyDown}>
        <button {...tabProps("users")}>Users{pending > 0 && <span class="num"> · {pending} pending</span>}</button>
        <button {...tabProps("runs")}>Runs</button>
      </div>
      <div role="tabpanel" id="panel-users" aria-labelledby="tab-users" hidden={tab !== "users"}>
        {tab === "users" && <AdminUsers state={users} />}
      </div>
      <div role="tabpanel" id="panel-runs" aria-labelledby="tab-runs" hidden={tab !== "runs"}>
        {tab === "runs" && <AdminRuns />}
      </div>
    </Page>
  );
}
