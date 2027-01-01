import type { ComponentChildren } from "preact";
import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { ApiError, humanError, request } from "../api";
import { FieldError } from "../components/FieldError";
import { Page } from "../components/Page";
import { YoeStepper } from "../components/YoeStepper";
import { useDebouncedSave, useMounted } from "../hooks";
import { countryName, Focus } from "../jobs/model";
import { useMe } from "../me";
import { formatStamp, hoursUntil } from "../time";

const MAX_ITEMS = 20;
const FALLBACK_ZONES = [
  "UTC",
  "Europe/London",
  "Europe/Berlin",
  "America/New_York",
  "America/Los_Angeles",
  "Asia/Dhaka",
  "Asia/Kolkata",
  "Asia/Tokyo",
  "Australia/Sydney",
];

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

/** Where an error is shown: under the control that caused it. */
type Field = "focus" | "titles" | "locations" | "residence" | "citizenship" | "timezone" | "minYoe";
type Errors = Partial<Record<Field, string>>;
type ProfileField = "residence" | "citizenship" | "timezone";

const FOCUS_OPTIONS: { value: Focus; label: string; desc: string }[] = [
  { value: "relocation", label: "Move abroad", desc: "On-site jobs with relocation or visa support where you'd move" },
  { value: "remote", label: "Remote from home", desc: "Remote jobs open to the country you live in" },
  { value: "both", label: "Both", desc: "Every job that fits, in one list" },
];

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
  if (Number.isNaN(new Date(iso).getTime())) return "Changes apply from the next update.";
  return `Changes apply from the next update — in ${hoursUntil(iso)}h (${formatStamp(iso)}).`;
}

/** A failed add or save, in words a person can act on. */
function errorText(e: unknown, action: string, duplicate: string): string {
  if (e instanceof ApiError) {
    if (e.status === 409) return duplicate;
    if (e.status === 422)
      return e.message && e.message !== "Unprocessable Entity"
        ? e.message
        : `Couldn't ${action}: that value isn't accepted.`;
  }
  return humanError(e, action);
}

function placeLabel(l: Location, name: (code: string) => string): string {
  return l.city ? `${l.city}, ${name(l.country)}` : `${name(l.country)} (any city)`;
}

const XIcon = () => (
  <svg class="btn-icon" viewBox="0 0 24 24" aria-hidden="true">
    <path d="M6 6l12 12M18 6L6 18" />
  </svg>
);

function Tag({ label, removeLabel, onRemove }: { label: string; removeLabel: string; onRemove: () => void }) {
  return (
    <li class="tag">
      <span class="tag-t">{label}</span>
      <button type="button" class="tag-x" aria-label={removeLabel} onClick={onRemove}>
        <XIcon />
      </button>
    </li>
  );
}

function Section({
  id,
  title,
  hint,
  children,
}: {
  id: string;
  title: string;
  hint?: ComponentChildren;
  children: ComponentChildren;
}) {
  return (
    <section class="set-sec">
      <h2 id={`${id}-h`}>{title}</h2>
      {hint && (
        <p class="set-hint" id={`${id}-hint`}>
          {hint}
        </p>
      )}
      {children}
    </section>
  );
}

type SaveResult = "idle" | "saved" | "failed";

export function Settings() {
  const { me, refresh, logout } = useMe();
  const [countries, setCountries] = useState<Country[]>([]);
  const [citizenships, setCitizenships] = useState<string[]>(me.citizenships);
  const [residence, setResidence] = useState<string>(me.residence_country ?? "");
  const [timezone, setTimezone] = useState<string>(me.timezone ?? browserZone());
  const [minYoe, setMinYoe] = useState<number | null>(me.min_yoe);
  const [focus, setFocus] = useState<Focus>(me.focus ?? "both");
  const [locations, setLocations] = useState<Location[]>([]);
  const [titles, setTitles] = useState<Title[]>([]);
  const [loadError, setLoadError] = useState<Partial<Record<"countries" | "locations" | "titles", string>>>({});
  const [locCountry, setLocCountry] = useState("");
  const [locCity, setLocCity] = useState("");
  const [titleInput, setTitleInput] = useState("");
  const [saving, setSaving] = useState(0);
  const [result, setResult] = useState<SaveResult>("idle");
  const [errors, setErrors] = useState<Errors>({});
  const [profileWaiting, setProfileWaiting] = useState(false);
  const addBusy = useRef(false);
  const alive = useMounted(); // only gates state updates: saves still pending at unmount are sent

  const profile = useRef({ citizenships, residence, timezone });
  /** The profile control changed last: a failed profile save is shown under it. */
  const profileField = useRef<ProfileField>("timezone");

  const zones = useMemo(() => {
    const z = allZones();
    return z.includes(timezone) ? z : [timezone, ...z];
  }, [timezone]);
  const names = useMemo(() => new Map(countries.map((c) => [c.code, c.name])), [countries]);
  const nameOf = (code: string) => names.get(code) ?? countryName(code);

  function setError(field: Field, text: string | undefined) {
    setErrors((e) => (e[field] === text ? e : { ...e, [field]: text }));
  }

  /** Run a save, tracking the in-flight count; a failure is shown under `field`. Returns whether it succeeded. */
  async function track(field: Field, fn: () => Promise<void>, describe: (e: unknown) => string): Promise<boolean> {
    setSaving((n) => n + 1);
    setError(field, undefined);
    try {
      await fn();
      if (alive.current) setResult("saved");
      return true;
    } catch (e) {
      if (alive.current) {
        setError(field, describe(e));
        setResult("failed");
      }
      return false;
    } finally {
      if (alive.current) setSaving((n) => n - 1);
    }
  }

  useEffect(() => {
    request<Country[]>("GET", "/api/countries").then(setCountries, () =>
      setLoadError((e) => ({ ...e, countries: "Couldn't load the list of countries. Reload the page to try again." })),
    );
    request<Location[]>("GET", "/api/me/locations").then(setLocations, () =>
      setLoadError((e) => ({ ...e, locations: "Couldn't load your places. Reload the page to try again." })),
    );
    request<Title[]>("GET", "/api/me/titles").then(setTitles, () =>
      setLoadError((e) => ({ ...e, titles: "Couldn't load your job titles. Reload the page to try again." })),
    );
  }, []);

  const profileSave = useDebouncedSave({
    delay: 500,
    initial: profile.current,
    // The API needs a residence country; until one is chosen changes wait, unsaved, and the status says so.
    save: async (p) => {
      if (alive.current) setProfileWaiting(!p.residence);
      if (!p.residence) return false;
      const put = () =>
        request("PUT", "/api/me/profile", {
          residence_country: p.residence,
          timezone: p.timezone,
          citizenships: p.citizenships,
        });
      return track(profileField.current, put, (e) => humanError(e, "save this change"));
    },
    onSaved: async () => {
      if (alive.current) await refresh();
    },
  });

  const yoeSave = useDebouncedSave<number | null>({
    delay: 500,
    initial: me.min_yoe,
    save: (v) =>
      track(
        "minYoe",
        () => request("PUT", "/api/me/min-yoe", { min_yoe: v }),
        (e) => humanError(e, "save the minimum experience"),
      ),
    onSaved: async () => {
      if (alive.current) await refresh();
    },
    onFailed: (committed) => {
      if (alive.current) setMinYoe(committed);
    },
  });

  const focusSave = useDebouncedSave<Focus>({
    delay: 300,
    initial: me.focus ?? "both",
    save: (v) =>
      track(
        "focus",
        () => request("PUT", "/api/me/focus", { focus: v }),
        (e) => humanError(e, "save what you're looking for"),
      ),
    onSaved: async () => {
      if (alive.current) await refresh();
    },
    onFailed: (committed) => {
      if (alive.current) setFocus(committed);
    },
  });

  // A user without a saved timezone gets the browser zone saved as soon as the profile is complete.
  useEffect(() => {
    if (me.timezone === null && me.residence_country) profileSave.saveNow(profile.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function updateProfile(field: ProfileField, patch: Partial<typeof profile.current>) {
    profile.current = { ...profile.current, ...patch };
    profileField.current = field;
    if (patch.citizenships !== undefined) setCitizenships(patch.citizenships);
    if (patch.residence !== undefined) setResidence(patch.residence);
    if (patch.timezone !== undefined) setTimezone(patch.timezone);
    profileSave.schedule(profile.current);
  }

  function changeMinYoe(v: number | null) {
    setMinYoe(v);
    yoeSave.schedule(v);
  }

  function changeFocus(v: Focus) {
    setFocus(v);
    focusSave.schedule(v);
  }

  async function addLocation() {
    if (addBusy.current) return;
    if (!locCountry) return setError("locations", "Choose a country first.");
    if (locations.length >= MAX_ITEMS)
      return setError("locations", `You can add up to ${MAX_ITEMS} places. Remove one to add another.`);
    addBusy.current = true;
    await track(
      "locations",
      async () => {
        const loc = await request<Location>("POST", "/api/me/locations", {
          country: locCountry,
          city: locCity.trim() || null,
        });
        setLocations((l) => [...l, loc]);
        setLocCity("");
      },
      (e) => errorText(e, "add the place", "You've already added this place."),
    );
    addBusy.current = false;
  }

  async function removeLocation(id: number) {
    await track(
      "locations",
      async () => {
        await request("DELETE", `/api/me/locations/${id}`);
        setLocations((l) => l.filter((x) => x.id !== id));
      },
      (e) => humanError(e, "remove the place"),
    );
  }

  async function addTitle() {
    if (addBusy.current) return;
    const title = titleInput.trim();
    if (!title) return setError("titles", "Type a job title first.");
    if (titles.length >= MAX_ITEMS)
      return setError("titles", `You can add up to ${MAX_ITEMS} titles. Remove one to add another.`);
    addBusy.current = true;
    await track(
      "titles",
      async () => {
        const t = await request<Title>("POST", "/api/me/titles", { title });
        setTitles((l) => [...l, t]);
        setTitleInput("");
      },
      (e) => errorText(e, "add the title", "You've already added this title."),
    );
    addBusy.current = false;
  }

  async function removeTitle(id: number) {
    await track(
      "titles",
      async () => {
        await request("DELETE", `/api/me/titles/${id}`);
        setTitles((l) => l.filter((x) => x.id !== id));
      },
      (e) => humanError(e, "remove the title"),
    );
  }

  const enter = (fn: () => void) => (e: KeyboardEvent) => {
    if (e.key === "Enter") {
      e.preventDefault();
      fn();
    }
  };

  /** Country names only: no flags (emoji flags show as letter pairs on Windows). */
  const countryOptions = (placeholder: string, lockEmpty = false, exclude: string[] = []) => [
    <option value="" disabled={lockEmpty}>
      {placeholder}
    </option>,
    ...countries.filter((c) => !exclude.includes(c.code)).map((c) => <option value={c.code}>{c.name}</option>),
  ];

  /** aria-describedby for a control: its hint and, when shown, its error. */
  const describedBy = (field: Field, ...ids: string[]) =>
    [...ids, errors[field] ? `${field}-err` : ""].filter(Boolean).join(" ") || undefined;

  const busy = saving > 0 || profileSave.pending || yoeSave.pending || focusSave.pending;
  let status: { tone: "busy" | "ok" | "bad" | "idle"; text: string };
  if (busy) status = { tone: "busy", text: "Saving…" };
  else if (result === "failed") status = { tone: "bad", text: "Not saved. See the message below." };
  else if (profileWaiting && !residence)
    status = { tone: "idle", text: "Choose the country you live in to save your profile" };
  else if (result === "saved") status = { tone: "ok", text: "Saved" };
  else status = { tone: "idle", text: "Changes save automatically" };

  return (
    <Page title="Settings" class="settings read">
      <div class="set-col">
        <div class="set-head">
          <h1>Settings</h1>
          <p class={`save-state ${status.tone}`} role="status" data-testid="save-state">
            {status.tone === "busy" && <span class="spinner" aria-hidden="true" />}
            {status.tone === "ok" && (
              <svg class="btn-icon" viewBox="0 0 24 24" aria-hidden="true">
                <path d="M5 12.5l4.5 4.5L19 7.5" />
              </svg>
            )}
            <span>{status.text}</span>
          </p>
        </div>
        <p class="set-note">{nextUpdateText(me.next_run_at)} Jobs already in your list stay.</p>
        {loadError.countries && (
          <p class="field-err" role="alert">
            {loadError.countries}
          </p>
        )}

        <Section
          id="focus"
          title="What are you looking for?"
          hint="The Jobs page opens on this view, and you can switch there any time. Applies right away."
        >
          <div
            class="focus-opts"
            role="radiogroup"
            aria-labelledby="focus-h"
            aria-describedby={describedBy("focus", "focus-hint")}
          >
            {FOCUS_OPTIONS.map((o) => (
              <label class="focus-opt" key={o.value}>
                <input
                  type="radio"
                  name="focus"
                  value={o.value}
                  checked={focus === o.value}
                  onChange={() => changeFocus(o.value)}
                />
                <span class="focus-t">{o.label}</span>
                <span class="focus-d">{o.desc}</span>
              </label>
            ))}
          </div>
          <FieldError id="focus-err" text={errors.focus} />
        </Section>

        <Section
          id="titles"
          title="Job titles"
          hint={`The roles you're after. Lighthouse also looks for common variations of each (e.g. "developer" for "engineer") and ignores seniority words like Senior or Lead.`}
        >
          {loadError.titles ? (
            <p class="field-err" role="alert">
              {loadError.titles}
            </p>
          ) : titles.length ? (
            <ul class="tags" aria-label="Your job titles">
              {titles.map((t) => (
                <Tag label={t.title} removeLabel={`Remove title ${t.title}`} onRemove={() => void removeTitle(t.id)} />
              ))}
            </ul>
          ) : (
            <p class="set-empty">No job titles yet. Add at least one to get matches.</p>
          )}
          <label class="set-label" for="title-input">
            Add a job title
          </label>
          <div class="add-row">
            <input
              id="title-input"
              aria-label="Job title"
              placeholder='e.g. "Data Engineer"'
              maxLength={120}
              value={titleInput}
              aria-invalid={errors.titles ? true : undefined}
              aria-describedby={describedBy("titles")}
              onInput={(e) => {
                setTitleInput((e.target as HTMLInputElement).value);
                if (errors.titles) setError("titles", undefined);
              }}
              onKeyDown={enter(() => void addTitle())}
            />
            <button type="button" class="btn" onClick={() => void addTitle()}>
              Add title
            </button>
          </div>
          <FieldError id="titles-err" text={errors.titles} />
          <p class="set-hint after">Not seeing a role you expected? Add it as its own title.</p>
        </Section>

        <Section
          id="locations"
          title="Where you'd move"
          hint="Countries, or cities within them. Move-abroad jobs are only shown for these places."
        >
          {loadError.locations ? (
            <p class="field-err" role="alert">
              {loadError.locations}
            </p>
          ) : locations.length ? (
            <ul class="tags" aria-label="Places you'd move to">
              {locations.map((l) => (
                <Tag
                  label={placeLabel(l, nameOf)}
                  removeLabel={`Remove location ${placeLabel(l, nameOf)}`}
                  onRemove={() => void removeLocation(l.id)}
                />
              ))}
            </ul>
          ) : (
            <p class="set-empty">No places yet. Add a country to see jobs that move you there.</p>
          )}
          <div class="add-row place">
            <div class="add-f country">
              <label class="set-label" for="loc-country">
                Country
              </label>
              <select
                id="loc-country"
                value={locCountry}
                aria-invalid={errors.locations ? true : undefined}
                aria-describedby={describedBy("locations")}
                onChange={(e) => {
                  setLocCountry((e.target as HTMLSelectElement).value);
                  if (errors.locations) setError("locations", undefined);
                }}
              >
                {countryOptions("Choose a country…")}
              </select>
            </div>
            <div class="add-f city">
              <label class="set-label" for="loc-city">
                City <span class="opt">(optional, else any city)</span>
              </label>
              <input
                id="loc-city"
                maxLength={120}
                value={locCity}
                onInput={(e) => setLocCity((e.target as HTMLInputElement).value)}
                onKeyDown={enter(() => void addLocation())}
              />
            </div>
            <button type="button" class="btn" onClick={() => void addLocation()}>
              Add place
            </button>
          </div>
          <FieldError id="locations-err" text={errors.locations} />
        </Section>

        <Section
          id="profile"
          title="Where you live and citizenship"
          hint="Used to hide jobs you can't legally take, and to match remote jobs to where you live."
        >
          <label class="set-label" for="residence">
            Country you live in
          </label>
          <select
            id="residence"
            value={residence}
            aria-invalid={errors.residence ? true : undefined}
            aria-describedby={describedBy("residence", residence ? "" : "residence-need")}
            onChange={(e) => updateProfile("residence", { residence: (e.target as HTMLSelectElement).value })}
          >
            {countryOptions("Choose a country…", !!residence)}
          </select>
          {!residence && (
            <p class="set-hint after" id="residence-need">
              Choose the country you live in to start saving your profile.
            </p>
          )}
          <FieldError id="residence-err" text={errors.residence} />

          <label class="set-label gap" for="cit-add">
            Citizenship
          </label>
          {citizenships.length > 0 && (
            <ul class="tags" aria-label="Your citizenships">
              {citizenships.map((c) => (
                <Tag
                  label={nameOf(c)}
                  removeLabel={`Remove citizenship ${nameOf(c)}`}
                  onRemove={() => updateProfile("citizenship", { citizenships: citizenships.filter((x) => x !== c) })}
                />
              ))}
            </ul>
          )}
          <select
            id="cit-add"
            value=""
            aria-invalid={errors.citizenship ? true : undefined}
            aria-describedby={describedBy("citizenship")}
            onChange={(e) => {
              const v = (e.target as HTMLSelectElement).value;
              if (v && !citizenships.includes(v)) updateProfile("citizenship", { citizenships: [...citizenships, v] });
            }}
          >
            {countryOptions(citizenships.length ? "Add another country…" : "Add a country…", false, citizenships)}
          </select>
          <FieldError id="citizenship-err" text={errors.citizenship} />
        </Section>

        <Section
          id="tz"
          title="Time zone"
          hint={`Used for remote jobs open only to certain time zones, such as "UTC−3 to UTC+3".`}
        >
          <select
            id="tz-select"
            aria-labelledby="tz-h"
            value={timezone}
            aria-invalid={errors.timezone ? true : undefined}
            aria-describedby={describedBy("timezone", "tz-hint")}
            onChange={(e) => updateProfile("timezone", { timezone: (e.target as HTMLSelectElement).value })}
          >
            {zones.map((z) => (
              <option value={z}>{z}</option>
            ))}
          </select>
          <FieldError id="timezone-err" text={errors.timezone} />
        </Section>

        <Section id="yoe" title="Experience">
          <div
            class="yoe"
            role="group"
            aria-labelledby="yoe-label"
            aria-describedby={describedBy("minYoe", "yoe-hint")}
          >
            <div class="yoe-row">
              <span id="yoe-label" class="yoe-label">
                Default minimum experience
              </span>
              <YoeStepper value={minYoe} onChange={changeMinYoe} />
            </div>
          </div>
          <p class="set-hint after" id="yoe-hint">
            Applies instantly, and is the same setting as the filter in Jobs. Shows jobs asking for {minYoe ?? "N"}+
            years, or a range reaching it (e.g. "2–4 years"); jobs that don't state experience always show.
          </p>
          <FieldError id="minYoe-err" text={errors.minYoe} />
        </Section>

        <Section id="account" title="Account">
          <div class="account-row">
            <p>
              Signed in as{" "}
              <b class="acct-email" data-testid="account-email">
                {me.email}
              </b>
            </p>
            <button type="button" class="btn" onClick={() => void logout()}>
              Log out
            </button>
          </div>
        </Section>
      </div>
    </Page>
  );
}
