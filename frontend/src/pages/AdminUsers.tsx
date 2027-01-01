import { Fragment } from "preact";
import { useEffect, useState } from "preact/hooks";
import { humanError, request } from "../api";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { MenuItem, MoreMenu } from "../components/MoreMenu";
import { Notice } from "../components/Notice";
import { useLatestRequest, useMedia, useMounted } from "../hooks";
import { countryName } from "../jobs/model";
import { useMe } from "../me";
import { formatDate, relativeAgo } from "../time";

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
  const latest = useLatestRequest();
  const alive = useMounted();

  async function reload() {
    const mine = latest.begin();
    const current = () => alive.current && latest.isCurrent(mine);
    try {
      const data = await request<AdminUser[]>("GET", "/api/admin/users");
      if (!current()) return;
      setUsers(data);
      setError(null);
    } catch (e) {
      if (!current()) return;
      setError(humanError(e, "load the users"));
    }
    if (current()) setLoaded(true);
  }

  useEffect(() => {
    void reload();
    // Mount-only fetch; reload() reads state through refs and setters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return { users, loaded, error, reload };
}

type Action = "approve" | "reject" | "suspend" | "make-admin" | "delete";

const PHONE = "(max-width: 719.98px)";
const STATUS: Record<AdminUser["status"], [string, string]> = {
  pending: ["warn", "Pending"],
  approved: ["ok", "Approved"],
  rejected: ["bad", "Rejected"],
  suspended: ["bad", "Suspended"],
};

const ACTION_WORDS: Record<Action, string> = {
  approve: "approve",
  reject: "reject",
  suspend: "suspend",
  "make-admin": "make an admin of",
  delete: "delete",
};

/** What each confirmation says: the consequence, in plain words. */
const CONFIRM: Record<
  Exclude<Action, "approve">,
  { title: (e: string) => string; body: string; label: string; danger: boolean }
> = {
  reject: {
    title: (e) => `Reject ${e}?`,
    body: "They can't sign in. You can still approve them later from the user list.",
    label: "Reject",
    danger: true,
  },
  suspend: {
    title: (e) => `Suspend ${e}?`,
    body: "They're signed out now and can't sign in until you approve them again. Their settings and jobs are kept.",
    label: "Suspend",
    danger: true,
  },
  delete: {
    title: (e) => `Delete ${e}?`,
    body: "Their account, search settings and job history are deleted. This can't be undone.",
    label: "Delete",
    danger: true,
  },
  "make-admin": {
    title: (e) => `Make ${e} an admin?`,
    body: "Admins can approve, suspend and delete users and start runs that spend OpenRouter credit. Admin rights can't be removed from this page.",
    label: "Make admin",
    danger: false,
  },
};

function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

function searching(u: AdminUser): string {
  if (u.title_count === 0 && u.location_count === 0) return "Not set up yet";
  return `${plural(u.title_count, "title")} · ${plural(u.location_count, "location")}`;
}

function where(u: AdminUser): string {
  const country = countryName(u.residence_country);
  return country ? `lives in ${country}` : "no country set";
}

function lastActive(u: AdminUser) {
  if (u.online) return <span class="st live">Online now</span>;
  return u.last_active_at ? `Active ${relativeAgo(u.last_active_at)}` : "Never active";
}

function VariantsPanel({ user, onError, id }: { user: AdminUser; onError: (m: string) => void; id: string }) {
  const [items, setItems] = useState<Variant[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [notes, setNotes] = useState<Record<number, string>>({});
  const [working, setWorking] = useState<number | null>(null);
  const alive = useMounted();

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
    void load();
    // Refetch only when the user changes; load() is not a stable identity.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user.id]);

  async function regenerate(v: Variant) {
    setWorking(v.title_id);
    const note = (text: string | null) =>
      setNotes((n) => {
        const out = { ...n };
        if (text) out[v.title_id] = text;
        else delete out[v.title_id];
        return out;
      });
    try {
      await request("POST", `/api/admin/titles/${v.title_id}/regenerate`);
      if (!alive.current) return;
      note("Generated variants cleared; new ones are made on the next run.");
      if (!(await load(false)) && alive.current)
        note("Generated variants cleared, but the list couldn't be refreshed.");
    } catch (e) {
      note(null);
      onError(humanError(e, `regenerate the variants of “${v.title}”`));
    }
    if (alive.current) setWorking(null);
  }

  return (
    <div class="variants" id={id}>
      {failed ? (
        <p class="err">Couldn't load variants.</p>
      ) : items === null ? (
        <p class="muted">Loading…</p>
      ) : items.length === 0 ? (
        <p class="muted">No titles.</p>
      ) : (
        <>
          <p class="variants-legend">
            <span class="chip builtin">Built-in</span> added with the title
            <span class="chip llm">Generated</span> made by the LLM on a run
          </p>
          <ul class="variant-list">
            {items.map((v) => (
              <li class="variant-row" key={v.title_id}>
                <b>{v.title}</b>
                <div class="chips">
                  {v.chips.map((c) => (
                    <span key={c.chip} class={`chip ${c.origin}`}>
                      {c.chip}
                      <span class="vh"> ({c.origin === "llm" ? "generated" : "built-in"})</span>
                    </span>
                  ))}
                  {v.chips.length === 0 && <span class="muted">No variants yet</span>}
                </div>
                <button
                  type="button"
                  class="btn sm"
                  disabled={working === v.title_id}
                  onClick={() => regenerate(v)}
                  aria-label={`Regenerate ${v.title}`}
                >
                  Regenerate
                </button>
                {notes[v.title_id] && (
                  <p class="variant-note" role="status">
                    {notes[v.title_id]}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

export function AdminUsers({ state }: { state: UsersState }) {
  const { me } = useMe();
  const { users, loaded, error, reload } = state;
  const [actionError, setActionError] = useState<string | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState<{ user: AdminUser; action: Exclude<Action, "approve"> } | null>(null);
  const phone = useMedia(PHONE);

  const pending = users.filter((u) => u.status === "pending");
  const others = users.filter((u) => u.status !== "pending");

  async function act(u: AdminUser, action: Action) {
    if (busy) return;
    setConfirm(null);
    setBusy(true);
    setActionError(null);
    try {
      if (action === "delete") await request("DELETE", `/api/admin/users/${u.id}`);
      else await request("POST", `/api/admin/users/${u.id}/${action}`);
      if (open === u.id && action === "delete") setOpen(null);
    } catch (e) {
      setActionError(humanError(e, `${ACTION_WORDS[action]} ${u.email}`));
    }
    await reload();
    setBusy(false);
  }

  const ask = (user: AdminUser, action: Exclude<Action, "approve">) => setConfirm({ user, action });

  function moreItems(u: AdminUser): MenuItem[] {
    if (u.id === me.id) return [];
    if (u.status === "approved")
      return [
        ...(u.is_admin ? [] : [{ label: "Make admin", onSelect: () => ask(u, "make-admin") }]),
        { label: "Suspend", danger: true, onSelect: () => ask(u, "suspend") },
      ];
    return [{ label: "Delete", danger: true, onSelect: () => ask(u, "delete") }];
  }

  function actions(u: AdminUser) {
    const items = moreItems(u);
    const drawer = `variants-${u.id}`;
    return (
      <div class="row-actions">
        {u.id !== me.id && (u.status === "rejected" || u.status === "suspended") && (
          <button type="button" class="btn sm" disabled={busy} onClick={() => act(u, "approve")}>
            Approve
          </button>
        )}
        <button
          type="button"
          class="btn sm"
          aria-expanded={open === u.id}
          aria-controls={open === u.id ? drawer : undefined}
          onClick={() => setOpen(open === u.id ? null : u.id)}
        >
          Title variants
        </button>
        {items.length > 0 && <MoreMenu label={`More actions for ${u.email}`} items={items} />}
      </div>
    );
  }

  const status = (u: AdminUser) => {
    const [cls, label] = STATUS[u.status] ?? ["", u.status];
    return <span class={`st ${cls}`}>{label}</span>;
  };

  const c = confirm && CONFIRM[confirm.action];

  return (
    <div class="users">
      {error && <Notice tone="red">{error}</Notice>}
      {actionError && (
        <Notice tone="red">
          {actionError}
          <button type="button" class="linkbtn" style="margin-left:auto" onClick={() => setActionError(null)}>
            Dismiss
          </button>
        </Notice>
      )}

      {!loaded ? (
        <div class="skeleton" aria-hidden="true">
          <span class="sk sk-h" />
          <span class="sk" />
          <span class="sk sk-short" />
        </div>
      ) : (
        <>
          {pending.length > 0 && (
            <section class="queue" aria-labelledby="queue-h">
              <h2 id="queue-h" class="caps">
                Waiting for approval · {pending.length}
              </h2>
              <ul class="queue-list">
                {pending.map((u) => (
                  <li key={u.id} class="queue-item">
                    <div class="q-who">
                      <b>{u.email}</b>
                      <span>
                        Registered {formatDate(u.created_at)} · {where(u)} · {searching(u)}
                      </span>
                    </div>
                    <div class="q-actions">
                      <button
                        type="button"
                        class="btn primary"
                        disabled={busy}
                        onClick={() => act(u, "approve")}
                        aria-label={`Approve ${u.email}`}
                      >
                        Approve
                      </button>
                      <button
                        type="button"
                        class="btn"
                        disabled={busy}
                        onClick={() => ask(u, "reject")}
                        aria-label={`Reject ${u.email}`}
                      >
                        Reject
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          )}

          <section aria-labelledby="users-h">
            <h2 id="users-h" class="caps users-title">
              {pending.length > 0 ? "Other users" : "Users"} · {others.length}
            </h2>
            {others.length === 0 && !error ? (
              <p class="muted">No other users yet.</p>
            ) : phone ? (
              <ul class="user-cards">
                {others.map((u) => (
                  <li key={u.id} class="user-card">
                    <div class="uc-head">
                      <b>{u.email}</b>
                      {status(u)}
                    </div>
                    <p class="uc-meta">
                      {u.is_admin ? "Admin · " : ""}
                      {where(u)}
                    </p>
                    <p class="uc-meta">
                      {lastActive(u)} · registered {formatDate(u.created_at)}
                    </p>
                    <p class="uc-meta">{searching(u)}</p>
                    {actions(u)}
                    {open === u.id && (
                      <VariantsPanel key={`v${u.id}`} user={u} onError={setActionError} id={`variants-${u.id}`} />
                    )}
                  </li>
                ))}
              </ul>
            ) : (
              <div class="tcard">
                <table class="users-table">
                  <thead>
                    <tr>
                      <th scope="col">User</th>
                      <th scope="col">Status</th>
                      <th scope="col">Registered</th>
                      <th scope="col">Last active</th>
                      <th scope="col">Searching for</th>
                      <th scope="col" class="n">
                        Actions
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {others.map((u) => (
                      <Fragment key={u.id}>
                        <tr>
                          <td class="uemail">
                            <b>{u.email}</b>
                            <span>
                              {u.is_admin ? "Admin · " : ""}
                              {where(u)}
                            </span>
                          </td>
                          <td>{status(u)}</td>
                          <td class="num">{formatDate(u.created_at)}</td>
                          <td>{lastActive(u)}</td>
                          <td>{searching(u)}</td>
                          <td class="n">{actions(u)}</td>
                        </tr>
                        {open === u.id && (
                          <tr class="drawer">
                            <td colSpan={6}>
                              <VariantsPanel
                                key={`v${u.id}`}
                                user={u}
                                onError={setActionError}
                                id={`variants-${u.id}`}
                              />
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}

      {confirm && c && (
        <ConfirmDialog
          title={c.title(confirm.user.email)}
          confirmLabel={c.label}
          danger={c.danger}
          onConfirm={() => void act(confirm.user, confirm.action)}
          onCancel={() => setConfirm(null)}
        >
          <p>{c.body}</p>
        </ConfirmDialog>
      )}
    </div>
  );
}
