import { createContext } from "preact";
import { useContext } from "preact/hooks";

export interface Me {
  id: number;
  email: string;
  is_admin: boolean;
  status: string;
  residence_country: string | null;
  timezone: string | null;
  min_yoe: number | null;
  citizenships: string[];
  next_run_at: string | null;
  last_updated_at: string | null;
}

export interface MeContextValue {
  me: Me;
  refresh: () => Promise<void>;
  logout: () => Promise<void>;
}

export const MeContext = createContext<MeContextValue | null>(null);

export function useMe(): MeContextValue {
  const ctx = useContext(MeContext);
  if (!ctx) throw new Error("useMe used outside a logged-in session");
  return ctx;
}
