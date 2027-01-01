import { createContext } from "preact";
import { useContext } from "preact/hooks";
import type { Focus } from "./jobs/model";

export interface Me {
  id: number;
  email: string;
  is_admin: boolean;
  status: string;
  residence_country: string | null;
  timezone: string | null;
  min_yoe: number | null;
  /** What the person is looking for; the Jobs kind filter defaults to it. */
  focus: Focus;
  citizenships: string[];
  next_run_at: string | null;
  last_updated_at: string | null;
  /** Admins only: users waiting for approval. */
  pending_approvals?: number | null;
}

/** The session: the signed-in user (null when anonymous or blocked) and the session actions. */
export interface Session {
  me: Me | null;
  refresh: () => Promise<void>;
  logout: () => Promise<void>;
}

export interface MeContextValue extends Session {
  me: Me;
}

export const MeContext = createContext<Session>({ me: null, refresh: async () => {}, logout: async () => {} });

export function useSession(): Session {
  return useContext(MeContext);
}

/** The session of a signed-in user (pages behind login). */
export function useMe(): MeContextValue {
  const ctx = useContext(MeContext);
  if (!ctx.me) throw new Error("useMe used outside a logged-in session");
  return ctx as MeContextValue;
}
