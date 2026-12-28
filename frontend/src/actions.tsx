import { createContext } from "preact";
import { useContext } from "preact/hooks";

export interface Actions {
  refresh: () => Promise<void>;
  logout: () => Promise<void>;
}

export const ActionsContext = createContext<Actions>({
  refresh: async () => {},
  logout: async () => {},
});

export function useActions(): Actions {
  return useContext(ActionsContext);
}
