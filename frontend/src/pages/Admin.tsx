import { useEffect, useState } from "preact/hooks";
import { Page } from "../components/Page";
import { useSession } from "../me";
import { AdminRuns } from "./AdminRuns";
import { AdminUsers, useUsers } from "./AdminUsers";

type Tab = "users" | "runs";

function initialTab(): Tab {
  return window.location.hash === "#runs" ? "runs" : "users";
}

export function Admin() {
  const [tab, setTab] = useState<Tab>(initialTab);
  const users = useUsers();
  const pending = users.users.filter((u) => u.status === "pending").length;
  const { me, refresh } = useSession();

  // Keep the pending count in the top bar in step with approvals made here (only when this list changes).
  useEffect(() => {
    if (users.loaded && me?.pending_approvals != null && me.pending_approvals !== pending) void refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [users.loaded, pending]);

  function select(t: Tab) {
    setTab(t);
    window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}#${t}`);
  }

  return (
    <Page title="Admin">
      <h1>Admin</h1>
      <div class="tabs" role="tablist">
        <button role="tab" aria-selected={tab === "users"} class={tab === "users" ? "on" : ""} onClick={() => select("users")}>
          Users{pending > 0 && <span class="count">{pending} pending</span>}
        </button>
        <button role="tab" aria-selected={tab === "runs"} class={tab === "runs" ? "on" : ""} onClick={() => select("runs")}>
          Runs
        </button>
      </div>
      {tab === "users" ? <AdminUsers state={users} /> : <AdminRuns />}
    </Page>
  );
}
