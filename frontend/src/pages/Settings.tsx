import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { ApiError, request } from "../api";
import { Notice } from "../components/Notice";
import { useMe } from "../me";

const MAX_ITEMS = 20;
const FALLBACK_ZONES = ["UTC", "Europe/London", "Europe/Berlin", "America/New_York", "America/Los_Angeles", "Asia/Dhaka", "Asia/Kolkata", "Asia/Tokyo", "Australia/Sydney"];

interface Country {
  code: string;
  name: string;
}
interface Location {
  id: number;
  country: string;
  city: string | null;
}
interface Title {
  id: number;
  title: string;
}

function flag(code: string): string {
  if (!/^[A-Za-z]{2}$/.test(code)) return "";
  return String.fromCodePoint(...[...code.toUpperCase()].map((c) => 0x1f1e6 + c.charCodeAt(0) - 65));
}

function browserZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

function allZones(): string[] {
  const fn = (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf;
  try {
    const zones = fn ? fn("timeZone") : [];
    if (zones.length) return zones.includes("UTC") ? zones : ["UTC", ...zones];
  } catch {
    /* fall through */
  }
  return FALLBACK_ZONES;
}

function nextUpdateText(iso: string | null): string {
  if (!iso) return "Changes apply from the next update.";
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return "Changes apply from the next update.";
  const hours = Math.max(1, Math.round((t.getTime() - Date.now()) / 3600000));
  const when = t.toLocaleString("en-US", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
  return `Changes apply from the next update — in ${hours}h (${when}).`;
}

function errorText(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    if (e.status === 409) return "Already added";
    if (e.status === 422) return e.message && e.message !== "Unprocessable Entity" ? e.message : "Invalid value";
    return e.message || fallback;
  }
  return fallback;
}

function scrollTo(id: string) {
  return (e: Event) => {
    e.preventDefault();
    document.getElementById(id)?.scrollIntoView?.({ behavior: "smooth", block: "start" });
  };
}

const SECTIONS = [
  ["profile", "Profile"],
  ["locations", "Locations"],
  ["titles", "Job titles"],
  ["filters", "Filters"],
  ["account", "Account"],
] as const;

export function Settings() {
  const { me, refresh, logout } = useMe();
  const [countries, setCountries] = useState<Country[]>([]);
  const [citizenships, setCitizenships] = useState<string[]>(me.citizenships);
  const [residence, setResidence] = useState<string>(me.residence_country ?? "");
  const [timezone, setTimezone] = useState<string>(me.timezone ?? browserZone());
  const [minYoe, setMinYoe] = useState<number | null>(me.min_yoe);
  const [locations, setLocations] = useState<Location[]>([]);
  const [titles, setTitles] = useState<Title[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [locCountry, setLocCountry] = useState("");
  const [locCity, setLocCity] = useState("");
  const [titleInput, setTitleInput] = useState("");
  const [saving, setSaving] = useState(0);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [waiting, setWaiting] = useState(0); // changes made but not yet sent (debounce window)
  const addBusy = useRef(false);

  const profile = useRef({ citizenships, residence, timezone });
  const profileTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const yoeTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const profileChain = useRef<Promise<void>>(Promise.resolve());
  const yoeChain = useRef<Promise<void>>(Promise.resolve());
  const yoeCommitted = useRef<number | null>(me.min_yoe);
  const refreshRef = useRef(refresh);
  refreshRef.current = refresh;
  const alive = useRef(true);
  const yoeValue = useRef<number | null>(me.min_yoe);
  const profileDirty = useRef(false);
  const yoeDirty = useRef(false);
  const flushRef = useRef<() => void>(() => {});

  const zones = useMemo(() => {
    const z = allZones();
    return z.includes(timezone) ? z : [timezone, ...z];
  }, [timezone]);
  const names = useMemo(() => new Map(countries.map((c) => [c.code, c.name])), [countries]);
  const countryName = (code: string) => names.get(code) ?? code;

  /** Run a save, tracking the in-flight count and surfacing failures. Returns whether it succeeded. */
  async function track(fn: () => Promise<void>, fallback: string): Promise<boolean> {
    setSaving((n) => n + 1);
    setSaveError(null);
    try {
      await fn();
      return true;
    } catch (e) {
      if (alive.current) setSaveError(errorText(e, fallback));
      return false;
    } finally {
      if (alive.current) setSaving((n) => n - 1);
    }
  }

  useEffect(() => {
    alive.current = true;
    request<Country[]>("GET", "/api/countries").then(setCountries, () => setLoadError("Couldn't load the country list."));
    request<Location[]>("GET", "/api/me/locations").then(setLocations, () => setLoadError("Couldn't load your locations."));
    request<Title[]>("GET", "/api/me/titles").then(setTitles, () => setLoadError("Couldn't load your titles."));
    return () => {
      alive.current = false; // only gates state updates; the flush below must still send
      flushRef.current(); // send any change still inside its debounce window
    };
  }, []);

  function runProfile() {
    clearTimeout(profileTimer.current);
    if (profileDirty.current) {
      profileDirty.current = false;
      if (alive.current) setWaiting((n) => n - 1);
    }
    const p = profile.current;
    if (!p.residence) return; // the API needs a residence country; saved as soon as one is chosen
    profileChain.current = profileChain.current.then(async () => {
      const ok = await track(async () => {
        await request("PUT", "/api/me/profile", { residence_country: p.residence, timezone: p.timezone, citizenships: p.citizenships });
      }, "Couldn't save your profile");
      if (ok && alive.current) await refreshRef.current();
    });
  }

  function runYoe() {
    clearTimeout(yoeTimer.current);
    if (!yoeDirty.current) return;
    yoeDirty.current = false;
    if (alive.current) setWaiting((n) => n - 1);
    const v = yoeValue.current;
    yoeChain.current = yoeChain.current.then(async () => {
      const ok = await track(async () => {
        await request("PUT", "/api/me/min-yoe", { min_yoe: v });
        yoeCommitted.current = v;
      }, "Couldn't save the minimum experience");
      if (!ok && alive.current) setMinYoe(yoeCommitted.current);
      if (ok && alive.current) await refreshRef.current();
    });
  }

  flushRef.current = () => {
    if (profileDirty.current) runProfile();
    runYoe();
  };

  function queueProfile(immediate = false) {
    clearTimeout(profileTimer.current);
    if (immediate) return runProfile();
    if (!profileDirty.current) {
      profileDirty.current = true;
      setWaiting((n) => n + 1);
    }
    profileTimer.current = setTimeout(runProfile, 500);
  }

  // A user without a saved timezone gets the browser zone saved as soon as the profile is complete.
  useEffect(() => {
    if (me.timezone === null && me.residence_country) queueProfile(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function updateProfile(patch: Partial<typeof profile.current>) {
    profile.current = { ...profile.current, ...patch };
    if (patch.citizenships !== undefined) setCitizenships(patch.citizenships);
    if (patch.residence !== undefined) setResidence(patch.residence);
    if (patch.timezone !== undefined) setTimezone(patch.timezone);
    queueProfile();
  }

  function changeMinYoe(v: number | null) {
    setMinYoe(v);
    yoeValue.current = v;
    clearTimeout(yoeTimer.current);
    if (!yoeDirty.current) {
      yoeDirty.current = true;
      setWaiting((n) => n + 1);
    }
    yoeTimer.current = setTimeout(runYoe, 500);
  }

  async function addLocation() {
    if (!locCountry) return;
    if (addBusy.current) return;
    if (locations.length >= MAX_ITEMS) return setSaveError(`You can add up to ${MAX_ITEMS}`);
    addBusy.current = true;
    await track(async () => {
      const loc = await request<Location>("POST", "/api/me/locations", { country: locCountry, city: locCity.trim() || null });
      setLocations((l) => [...l, loc]);
      setLocCity("");
    }, "Couldn't add the location");
    addBusy.current = false;
  }

  async function removeLocation(id: number) {
    await track(async () => {
      await request("DELETE", `/api/me/locations/${id}`);
      setLocations((l) => l.filter((x) => x.id !== id));
    }, "Couldn't remove the location");
  }

  async function addTitle() {
    const title = titleInput.trim();
    if (!title) return;
    if (addBusy.current) return;
    if (titles.length >= MAX_ITEMS) return setSaveError(`You can add up to ${MAX_ITEMS}`);
    addBusy.current = true;
    await track(async () => {
      const t = await request<Title>("POST", "/api/me/titles", { title });
      setTitles((l) => [...l, t]);
      setTitleInput("");
    }, "Couldn't add the title");
    addBusy.current = false;
  }

  async function removeTitle(id: number) {
    await track(async () => {
      await request("DELETE", `/api/me/titles/${id}`);
      setTitles((l) => l.filter((x) => x.id !== id));
    }, "Couldn't remove the title");
  }

  const enter = (fn: () => void) => (e: KeyboardEvent) => {
    if (e.key === "Enter") {
      e.preventDefault();
      fn();
    }
  };

  const countryOptions = (placeholder: string, lockEmpty = false) => [
    <option value="" disabled={lockEmpty}>{placeholder}</option>,
    ...countries.map((c) => (
      <option value={c.code}>
        {flag(c.code)} {c.name}
      </option>
    )),
  ];

  return (
    <main class="page settings">
      <h1>Settings</h1>
      <p class="sub">Tell Lighthouse who you are and what you're looking for.</p>
      <Notice>
        <span>ⓘ&nbsp; {nextUpdateText(me.next_run_at)} Jobs already in your list stay.</span>
      </Notice>
      {loadError && <Notice tone="red">{loadError}</Notice>}
      <div class="layout">
        <nav class="side" aria-label="Settings sections">
          {SECTIONS.map(([id, label]) => (
            <a href={`#${id}`} onClick={scrollTo(id)}>
              {label}
            </a>
          ))}
        </nav>
        <div>
          <section class="card" id="profile">
            <h2>Profile</h2>
            <p class="hint">Used to hide jobs you can't legally take, and to match remote jobs to where you live.</p>
            <label class="l" for="cit-add">Citizenship(s)</label>
            <div class="input">
              {citizenships.map((c) => (
                <span class="chip sel">
                  {flag(c)} {countryName(c)}
                  <button type="button" class="x" aria-label={`Remove citizenship ${countryName(c)}`} onClick={() => updateProfile({ citizenships: citizenships.filter((x) => x !== c) })}>
                    ×
                  </button>
                </span>
              ))}
              <select
                id="cit-add"
                class="bare"
                value=""
                onChange={(e) => {
                  const v = (e.target as HTMLSelectElement).value;
                  if (v && !citizenships.includes(v)) updateProfile({ citizenships: [...citizenships, v] });
                }}
              >
                {countryOptions(citizenships.length ? "Add another…" : "Add a country…")}
              </select>
            </div>
            <div class="row2">
              <div>
                <label class="l" for="residence">Country you live in</label>
                <select id="residence" value={residence} onChange={(e) => updateProfile({ residence: (e.target as HTMLSelectElement).value })}>
                  {countryOptions("Choose a country…", !!residence)}
                </select>
              </div>
              <div>
                <label class="l" for="tz">Time zone</label>
                <select id="tz" value={timezone} onChange={(e) => updateProfile({ timezone: (e.target as HTMLSelectElement).value })}>
                  {zones.map((z) => (
                    <option value={z}>{z}</option>
                  ))}
                </select>
              </div>
            </div>
            {!residence && <p class="hint top-gap">Choose the country you live in to start saving your profile.</p>}
          </section>

          <section class="card" id="locations">
            <h2>Where you'd relocate to</h2>
            <p class="hint">Countries, optionally narrowed to cities. Relocation jobs are only shown for these places.</p>
            <div class="chips">
              {locations.map((l) => (
                <span class="chip sel">
                  {flag(l.country)} {countryName(l.country)} · {l.city ?? "anywhere"}
                  <button type="button" class="x" aria-label={`Remove location ${countryName(l.country)} ${l.city ?? "anywhere"}`} onClick={() => void removeLocation(l.id)}>
                    ×
                  </button>
                </span>
              ))}
            </div>
            <div class="add-row three">
              <select aria-label="Location country" value={locCountry} onChange={(e) => setLocCountry((e.target as HTMLSelectElement).value)}>
                {countryOptions("Country")}
              </select>
              <input aria-label="Location city" placeholder="City (optional)" maxLength={120} value={locCity} onInput={(e) => setLocCity((e.target as HTMLInputElement).value)} onKeyDown={enter(() => void addLocation())} />
              <button type="button" class="btn" disabled={!locCountry} onClick={() => void addLocation()}>
                Add
              </button>
            </div>
          </section>

          <section class="card" id="titles">
            <h2>Job titles</h2>
            <p class="hint">Add the roles you're after. Lighthouse automatically looks for common variations of each title (e.g. "developer" for "engineer"), ignoring seniority words like Senior or Lead.</p>
            <div class="chips">
              {titles.map((t) => (
                <span class="chip sel big">
                  {t.title}
                  <button type="button" class="x" aria-label={`Remove title ${t.title}`} onClick={() => void removeTitle(t.id)}>
                    ×
                  </button>
                </span>
              ))}
            </div>
            <div class="add-row two">
              <input aria-label="Job title" placeholder='Add a job title, e.g. "Data Engineer"' maxLength={120} value={titleInput} onInput={(e) => setTitleInput((e.target as HTMLInputElement).value)} onKeyDown={enter(() => void addTitle())} />
              <button type="button" class="btn primary" disabled={!titleInput.trim()} onClick={() => void addTitle()}>
                Add title
              </button>
            </div>
            <p class="hint top-gap">Not seeing a role you expected? Add it as its own title.</p>
          </section>

          <section class="card" id="filters">
            <h2>Filters</h2>
            <p class="hint">Applied to your jobs list instantly. Jobs that don't state experience are always shown.</p>
            <label class="l">Minimum years of experience</label>
            <div class="yoe-row">
              <div class="stepper" role="group" aria-label="Min YoE">
                <button type="button" aria-label="Decrease min YoE" disabled={minYoe === null || minYoe <= 0} onClick={() => changeMinYoe(Math.max(0, (minYoe ?? 0) - 1))}>
                  −
                </button>
                <span class="num stepper-val" data-testid="min-yoe">{minYoe === null ? "Any" : `${minYoe} yrs`}</span>
                <button type="button" aria-label="Increase min YoE" disabled={minYoe !== null && minYoe >= 40} onClick={() => changeMinYoe((minYoe ?? 0) + 1)}>
                  +
                </button>
                {minYoe !== null && (
                  <button type="button" class="link" onClick={() => changeMinYoe(null)}>
                    clear
                  </button>
                )}
              </div>
              <span class="muted">Applies instantly. Shows jobs asking for {minYoe ?? "N"}+ years, or a range reaching it (e.g. "2–4 years").</span>
            </div>
          </section>

          <section class="card" id="account">
            <h2>Account</h2>
            <p class="hint">Signed in as</p>
            <div class="account-row">
              <span class="num" data-testid="account-email">{me.email}</span>
              <button type="button" class="btn" onClick={() => void logout()}>
                Log out
              </button>
            </div>
          </section>

          <div class="savebar" role="status">
            {saveError ? (
              <span class="err" role="alert">{saveError}</span>
            ) : (
              <span class="muted">
                {saving > 0 || waiting > 0 ? "Saving…" : !residence ? "Choose the country you live in to save your profile" : "Saved automatically"}
              </span>
            )}
          </div>
        </div>
      </div>
    </main>
  );
}
