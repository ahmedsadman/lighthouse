import { useState } from "preact/hooks";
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

  function select(t: Tab) {
    setTab(t);
    window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}#${t}`);
  }

  return (
    <div>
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
    </div>
  );
}
