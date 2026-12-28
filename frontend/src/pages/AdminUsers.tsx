import { Fragment } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { ApiError, request } from "../api";
import { Notice } from "../components/Notice";
import { useMe } from "../me";
import { relativeAgo } from "../time";

export interface AdminUser {
  id: number;
  email: string;
  status: "pending" | "approved" | "rejected" | "suspended";
  is_admin: boolean;
  residence_country: string | null;
  created_at: string;
  last_active_at: string | null;
  online: boolean;
  title_count: number;
  location_count: number;
}
interface Variant {
  title_id: number;
  title: string;
  chips: { chip: string; origin: "builtin" | "llm" }[];
}

export interface UsersState {
  users: AdminUser[];
  loaded: boolean;
  error: string | null;
  reload: () => Promise<void>;
}

export function useUsers(): UsersState {
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const seq = useRef(0);
  const alive = useRef(true);

  async function reload() {
    const mine = ++seq.current;
    try {
      const data = await request<AdminUser[]>("GET", "/api/admin/users");
      if (!alive.current || mine !== seq.current) return;
      setUsers(data);
      setError(null);
    } catch {
      if (!alive.current || mine !== seq.current) return;
      setError("Couldn't load users.");
    }
    if (alive.current && mine === seq.current) setLoaded(true);
  }

  useEffect(() => {
    alive.current = true;
    void reload();
    return () => {
      alive.current = false;
    };
  }, []);

  return { users, loaded, error, reload };
}

const STATUS: Record<AdminUser["status"], [string, string]> = {
  pending: ["pend", "Pending"],
  approved: ["ok", "Approved"],
  rejected: ["bad", "Rejected"],
  suspended: ["bad", "Suspended"],
};

function registered(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
}

function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

function searching(u: AdminUser): string {
  if (u.title_count === 0 && u.location_count === 0) return "— not set up yet";
  return `${plural(u.title_count, "title")} · ${plural(u.location_count, "location")}`;
}

function VariantsPanel({ user, onError }: { user: AdminUser; onError: (m: string) => void }) {
  const [items, setItems] = useState<Variant[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const alive = useRef(true);

  async function load(initial = true): Promise<boolean> {
    try {
      const data = await request<Variant[]>("GET", `/api/admin/users/${user.id}/variants`);
      if (alive.current) setItems(data);
      return true;
    } catch {
      if (alive.current && initial) setFailed(true);
      return false;
    }
  }
  useEffect(() => {
    alive.current = true;
    void load();
    return () => {
      alive.current = false;
    };
  }, [user.id]);

  async function regenerate(id: number) {
    try {
      await request("POST", `/api/admin/titles/${id}/regenerate`);
      if (!alive.current) return;
      setNote("Will regenerate on the next run");
      if (!(await load(false)) && alive.current) setNote("Regenerate requested, but the list couldn't be refreshed.");
    } catch (e) {
      setNote(null);
      onError(e instanceof ApiError && e.message ? e.message : "Couldn't regenerate variants.");
    }
  }

  return (
    <tr class="drawer">
      <td colSpan={6}>
        {failed ? (
          <span class="err">Couldn't load variants.</span>
        ) : items === null ? (
          <span class="muted">Loading…</span>
        ) : items.length === 0 ? (
          <span class="muted">No titles.</span>
        ) : (
          <>
            <p class="muted" style="margin:0 0 6px">
              Variants will be regenerated on the next run.{note && <> <b>{note}</b></>}
            </p>
            {items.map((v) => (
            <div class="variant-row" key={v.title_id}>
              <b>{v.title}</b>
              <div class="chips">
                {v.chips.map((c) => (
                  <span key={c.chip} class={`chip ${c.origin}`} title={c.origin === "llm" ? "Generated" : "Built-in"}>
                    {c.chip}
                  </span>
                ))}
                {v.chips.length === 0 && <span class="muted">No variants yet</span>}
              </div>
              <button class="btn sm" onClick={() => regenerate(v.title_id)} aria-label={`Regenerate ${v.title}`}>
                Regenerate
              </button>
            </div>
            ))}
          </>
        )}
      </td>
    </tr>
  );
}

export function AdminUsers({ state }: { state: UsersState }) {
  const { me } = useMe();
  const { users, loaded, error, reload } = state;
  const [actionError, setActionError] = useState<string | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);

  async function act(u: AdminUser, action: "approve" | "reject" | "suspend" | "make-admin" | "delete", confirmText?: string) {
    if (busy || (confirmText && !window.confirm(confirmText))) return;
    setBusy(true);
    setActionError(null);
    try {
      if (action === "delete") await request("DELETE", `/api/admin/users/${u.id}`);
      else await request("POST", `/api/admin/users/${u.id}/${action}`);
      if (open === u.id && action === "delete") setOpen(null);
    } catch (e) {
      setActionError(e instanceof ApiError && e.message ? e.message : `Couldn't ${action.replace("-", " ")} ${u.email}.`);
    }
    await reload();
    setBusy(false);
  }

  function actions(u: AdminUser) {
    if (u.id === me.id) return <span class="muted">—</span>;
    const approve = (
      <button class="btn sm primary" disabled={busy} onClick={() => act(u, "approve")}>
        Approve
      </button>
    );
    const del = (
      <button class="btn sm ghost danger" disabled={busy} onClick={() => act(u, "delete", `Delete ${u.email} and all their data?`)}>
        Delete
      </button>
    );
    if (u.status === "pending")
      return (
        <>
          {approve}{" "}
          <button class="btn sm ghost danger" disabled={busy} onClick={() => act(u, "reject", `Reject ${u.email}?`)}>
            Reject
          </button>
        </>
      );
    if (u.status === "approved")
      return (
        <>
          {!u.is_admin && (
            <button class="btn sm ghost" disabled={busy} onClick={() => act(u, "make-admin")}>
              Make admin
            </button>
          )}{" "}
          <button class="btn sm ghost danger" disabled={busy} onClick={() => act(u, "suspend", `Suspend ${u.email}?`)}>
            Suspend
          </button>
        </>
      );
    return (
      <>
        {approve} {del}
      </>
    );
  }

  return (
    <div>
      {error && <Notice tone="red">{error}</Notice>}
      {actionError && <Notice tone="red">{actionError}</Notice>}
      <div class="tcard">
        <table>
          <thead>
            <tr>
              <th>User</th>
              <th>Status</th>
              <th>Registered</th>
              <th>Last active</th>
              <th>Searching for</th>
              <th class="right">Actions</th>
            </tr>
          </thead>
          <tbody>
            {users.length === 0 && loaded && !error && (
              <tr>
                <td colSpan={6} class="muted">
                  No users.
                </td>
              </tr>
            )}
            {users.map((u) => {
              const [cls, label] = STATUS[u.status] ?? ["", u.status];
              return (
                <Fragment key={u.id}>
                  <tr class={u.status === "pending" ? "pending" : ""}>
                    <td class="uemail">
                      <b>{u.email}</b>
                      <span>
                        {u.is_admin ? "admin · " : ""}
                        {u.residence_country ? `lives in ${u.residence_country}` : "—"}
                      </span>
                    </td>
                    <td>
                      <span class={`st ${cls}`}>{label}</span>
                    </td>
                    <td class="muted">{registered(u.created_at)}</td>
                    <td class="muted">
                      {u.online ? <span class="st run">Online now</span> : u.last_active_at ? relativeAgo(u.last_active_at) : "—"}
                    </td>
                    <td class="muted">{searching(u)}</td>
                    <td class="right">
                      <button class="btn sm ghost" aria-expanded={open === u.id} onClick={() => setOpen(open === u.id ? null : u.id)}>
                        Variants
                      </button>{" "}
                      {actions(u)}
                    </td>
                  </tr>
                  {open === u.id && <VariantsPanel key={`v${u.id}`} user={u} onError={setActionError} />}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
