import { useEffect, useMemo, useRef, useState } from "preact/hooks";

/** A ref that is true while the component is mounted: gate state updates that land after an await. */
export function useMounted(): { readonly current: boolean } {
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);
  return alive;
}

export interface LatestRequest {
  /** Start a request; returns its id. */
  begin: () => number;
  /** Whether `id` is still the latest request (older responses are ignored). */
  isCurrent: (id: number) => boolean;
}

/** Sequence guard for overlapping requests: only the response of the latest `begin()` should be applied. */
export function useLatestRequest(): LatestRequest {
  const seq = useRef(0);
  return useMemo(() => ({ begin: () => ++seq.current, isCurrent: (id: number) => id === seq.current }), []);
}

export interface DebouncedSaveOptions<T> {
  /** Debounce window in ms. */
  delay: number;
  /** The value the server holds now: the rollback target until a save succeeds. */
  initial: T;
  /** Sends a value. Throwing or resolving `false` is a failure. */
  save: (value: T) => Promise<unknown>;
  /** After a successful save; `latest` is false when a newer save has started since. Throwing counts as a failure. */
  onSaved?: (value: T, latest: boolean) => unknown;
  /** After a failure, with the last committed value to roll back to. */
  onFailed?: (committed: T, error: unknown, latest: boolean) => void;
  /** Send a change still inside its debounce window when the component unmounts (default true). */
  flushOnUnmount?: boolean;
}

export interface DebouncedSave<T> {
  /** Save `value` once the debounce window passes without another change. */
  schedule: (value: T) => void;
  /** Save `value` now, dropping any change waiting in the debounce window. */
  saveNow: (value: T) => void;
  /** A change is waiting in the debounce window. */
  pending: boolean;
}

/** Debounced autosave. Saves run one at a time, in order; the latest options are always used. */
export function useDebouncedSave<T>(options: DebouncedSaveOptions<T>): DebouncedSave<T> {
  const opts = useRef(options);
  opts.current = options;
  const mounted = useRef(true);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const chain = useRef<Promise<void>>(Promise.resolve());
  const committed = useRef(options.initial);
  const seq = useRef(0);
  const waiting = useRef<{ value: T } | null>(null);
  const [pending, setPending] = useState(false);

  function saveNow(value: T) {
    clearTimeout(timer.current);
    if (waiting.current) {
      waiting.current = null;
      if (mounted.current) setPending(false);
    }
    const id = ++seq.current;
    chain.current = chain.current.then(async () => {
      try {
        if ((await opts.current.save(value)) === false) {
          opts.current.onFailed?.(committed.current, undefined, id === seq.current);
          return;
        }
        committed.current = value;
        await opts.current.onSaved?.(value, id === seq.current);
      } catch (e) {
        opts.current.onFailed?.(committed.current, e, id === seq.current);
      }
    });
  }

  function schedule(value: T) {
    clearTimeout(timer.current);
    if (!waiting.current) setPending(true);
    waiting.current = { value };
    timer.current = setTimeout(() => saveNow(value), opts.current.delay);
  }

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      const w = waiting.current;
      if (w && opts.current.flushOnUnmount !== false) saveNow(w.value);
      else clearTimeout(timer.current);
    };
    // saveNow only touches refs and stable setters, so the mount-time closure is always current.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return { schedule, saveNow, pending };
}

/** Whether a media query matches, kept up to date (false where matchMedia is missing, as in tests). */
export function useMedia(query: string): boolean {
  const get = () => typeof window.matchMedia === "function" && window.matchMedia(query).matches;
  const [matches, setMatches] = useState(get);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const mql = window.matchMedia(query);
    const onChange = () => setMatches(mql.matches);
    onChange();
    mql.addEventListener("change", onChange);
    return () => mql.removeEventListener("change", onChange);
  }, [query]);
  return matches;
}
