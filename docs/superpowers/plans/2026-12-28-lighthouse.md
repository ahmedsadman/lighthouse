# Lighthouse Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build Lighthouse — a self-hosted app that finds relocation-supported and remote jobs for approved users via one shared scheduled run, cheap in-code filtering, and LLM classification on the owner's OpenRouter key.

**Architecture:** One Python package (`src/lighthouse`) run as two processes: `web` (FastAPI API + static Preact build) and `worker` (DB-driven scheduler loop running the pipeline: purge → variants → fetch → match → gate → classify → deliver → closure). SQLite (WAL) shared via a volume. Pure, heavily tested modules for normalization, title index, gate, geo/eligibility; thin I/O layers for sources, LLM and storage.

**Tech Stack:** Python ≥3.12 (uv), FastAPI, SQLAlchemy 2 async + aiosqlite, Alembic, httpx, argon2-cffi, pydantic / pydantic-settings, selectolax, pytest + pytest-asyncio + respx; Preact + TypeScript + Vite + preact-iso, vitest + @testing-library/preact, @fontsource/dm-sans + @fontsource/jetbrains-mono; Docker Compose.

**Spec:** `docs/superpowers/specs/2026-12-28-lighthouse-design.md` — read it alongside this plan; section numbers below (§n) refer to it.

## Global Constraints

- Python `>=3.12`; dependencies managed with `uv` (`uv add`, `uv run pytest`).
- All timestamps stored as UTC; helper `lighthouse.clock.utcnow()` is the only source of "now" in app code (tests inject a fixed clock).
- Env vars and defaults exactly as spec §3: `OPENROUTER_API_KEY` (required), `OPENROUTER_MODEL`, `POLL_INTERVAL_HOURS=48`, `SESSION_IDLE_MINUTES=30`, `SECRET_KEY` (required), `DATABASE_URL=sqlite+aiosqlite:///data/lighthouse.db`, `HIMALAYAS_API_KEY=""`, `RETENTION_DAYS=90`, `LOOKBACK_DAYS=60`.
- Schema must match spec §14 (table/column names, CHECK values). Code stays portable: no SQLite-only SQL in application queries (PRAGMAs in `db.py` only).
- Anti-goal rule everywhere: when a filter/matcher/dedup is unsure, **keep the job**.
- LLM is called only by the worker (run pipeline). The web process never calls OpenRouter.
- Session cookie name `lh_session`, httpOnly, SameSite=Lax, Secure when served over HTTPS.
- UI: Sage tokens exactly as spec §13; light mode only; DM Sans.
- Commit messages: Conventional Commits; **never** add `Co-Authored-By` lines or any mention of AI/Claude/Anthropic/generated-by.
- One deliberate refinement of spec §9.1, flagged to the owner: variants are generated at the start of the next run (pipeline step 2), not in the web process on save. Saving a title stores the typed title + built-in synonyms immediately. User-visible behavior is unchanged (settings apply next run); all LLM spend lands in run totals. Admin "Regenerate" deletes a title's `llm` chips so the next run regenerates them.

## Review Focus

1. **Malformed source data** (missing title/url, HTML-only description, unparseable or future `posted_at`, duplicate IDs within one response) → that posting is skipped or the date treated as unknown; the source and run continue. Tests: Task 9 and Task 10.
2. **Messy real-world titles** ("Backend Engineer (m/w/d)", "Développeur Backend", "C++ Engineer", "Sr. Full Stack Dev – Remote", emoji) → normalization never raises; gender suffixes like `m/w/d`, `f/m/x` are dropped; `c++` survives. Tests: Task 4.
3. **Incomplete profiles** (no residence, no timezone, no citizenships, no locations) → eligibility never raises; with unknown residence, regional remote jobs are shown (cannot exclude); with no citizenships, authorization is judged by residence only, and jobs with no requirements are shown. Tests: Task 5.
4. **LLM misbehavior** (invalid JSON, schema mismatch, timeout, 5xx) → that job's `cls_attempts` increments, status stays `pending` until 3 attempts, then `failed`; the run continues. 401/402/403 stop classification and mark the run `partial`. Tests: Task 8 and Task 12.
5. **Double actions / races** (Run now clicked twice, `/extend` after expiry, toggling viewed on a closed or purged job) → second Run now returns 409; expired session returns 401 and the UI redirects to login; viewing a missing job returns 404. Tests: Task 3, Task 14, Task 15, Task 17.

---

## File Structure

```
pyproject.toml  alembic.ini  Dockerfile  docker-compose.yml  .env.example  .gitignore
migrations/env.py  migrations/versions/0001_initial.py
src/lighthouse/
  config.py        Settings (pydantic-settings)
  clock.py         utcnow()
  db.py            engine/session factory, PRAGMAs, Base
  models.py        ORM models for every §14 table
  logging.py       JSON log formatter
  cli.py           create-admin, reset-password, import-ats, add-board
  worker.py        scheduler decide() + main loop
  auth/passwords.py  auth/sessions.py  auth/deps.py
  api/app.py  api/auth_routes.py  api/settings_routes.py  api/jobs_routes.py  api/admin_routes.py  api/schemas.py
  matching/normalize.py  matching/vocab.py  matching/index.py  matching/geo.py  matching/data/countries.json
  pipeline/gate.py  pipeline/dedup.py  pipeline/eligibility.py  pipeline/llm.py
  pipeline/store.py  pipeline/purge.py  pipeline/closure.py  pipeline/run.py
  sources/base.py  sources/http.py  sources/greenhouse.py  sources/ashby.py  sources/lever.py
  sources/himalayas.py  sources/arbeitnow.py  sources/hn.py  sources/wwr.py  sources/ats_import.py
scripts/benchmark_models.py
tests/…            (mirrors src; fixtures under tests/fixtures/)
frontend/
  package.json  vite.config.ts  tsconfig.json  index.html
  src/main.tsx  src/app.tsx  src/api.ts  src/session.ts  src/theme.css
  src/pages/{Login,Register,Jobs,Settings,Admin,About}.tsx
  src/components/{TopBar,Badge,Chip,Notice,JobsTable,FilterBar}.tsx
  src/**/*.test.tsx
```

---

### Task 1: Project scaffold, config, database, models, initial migration

**Files:**
- Create: `pyproject.toml`, `.gitignore` (include `.superpowers/`, `data/`, `.env`, `node_modules/`, `frontend/dist/`), `.env.example`, `alembic.ini`, `migrations/env.py`, `migrations/versions/0001_initial.py`, `src/lighthouse/{__init__,config,clock,db,models}.py`
- Test: `tests/conftest.py`, `tests/test_config.py`, `tests/test_models.py`

**Interfaces:**
- Produces:
  - `config.Settings` fields: `openrouter_api_key: str`, `openrouter_model: str = "deepseek/deepseek-v4.1-flash"` (placeholder until Task 21), `poll_interval_hours: int = 48`, `session_idle_minutes: int = 30`, `secret_key: str`, `database_url: str`, `himalayas_api_key: str = ""`, `retention_days: int = 90`, `lookback_days: int = 60`; `get_settings() -> Settings` (cached).
  - `clock.utcnow() -> datetime` (tz-aware UTC).
  - `db.Base`, `db.make_engine(url: str) -> AsyncEngine` (sets `foreign_keys=ON`, `journal_mode=WAL`, `busy_timeout=5000` on connect for SQLite), `db.make_session_factory(engine) -> async_sessionmaker[AsyncSession]`.
  - `models`: `User, Session, UserCitizenship, SearchLocation, SearchTitle, TitleChip, TitleWordCount, AtsBoard, Job, PurgedJob, Run, UserJob` — columns, CHECKs and indexes exactly as spec §14 (JSON columns use `sqlalchemy.JSON`).
  - `tests/conftest.py` fixtures: `engine` (temp-file SQLite, `Base.metadata.create_all`), `session` (AsyncSession), `fixed_now` (monkeypatches `clock.utcnow` to `2026-12-28T09:00:00Z`).

- [ ] **Step 1:** `git init` (only if the owner confirmed; see handoff), `uv init --package --name lighthouse`, add deps: `fastapi uvicorn[standard] sqlalchemy aiosqlite alembic httpx argon2-cffi pydantic-settings selectolax`; dev: `pytest pytest-asyncio respx`. Set `asyncio_mode = "auto"` in pytest config.
- [ ] **Step 2: Write failing tests**

```python
def test_defaults(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("SECRET_KEY", "s")
    s = Settings()
    assert (s.poll_interval_hours, s.session_idle_minutes, s.retention_days, s.lookback_days) == (48, 30, 90, 60)


def test_missing_required_env_fails(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


async def test_all_tables_created(engine):
    names = set(await table_names(engine))
    assert names >= {
        "users",
        "sessions",
        "user_citizenships",
        "search_locations",
        "search_titles",
        "title_chips",
        "title_word_counts",
        "ats_boards",
        "jobs",
        "purged_jobs",
        "runs",
        "user_jobs",
    }


async def test_user_status_check_rejects_unknown(session):
    session.add(User(email="a@b.c", password_hash="x", status="weird"))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_pragmas(engine):
    assert await pragma(engine, "foreign_keys") == 1 and await pragma(engine, "journal_mode") == "wal"


def test_migration_matches_models(tmp_path):  # alembic upgrade head on empty DB, then compare_metadata == []
    ...
```

- [ ] **Step 3:** Run `uv run pytest tests/test_config.py tests/test_models.py -v` → FAIL (modules missing).
- [ ] **Step 4:** Implement config, clock, db, models; write `0001_initial.py` (autogenerate, then hand-check against §14 incl. partial index `ix_jobs_pending` and expression indexes).
- [ ] **Step 5:** Run tests → PASS.
- [ ] **Step 6:** Commit `feat: project scaffold, config, models and initial migration`.

---

### Task 2: Passwords and sessions

**Files:**
- Create: `src/lighthouse/auth/passwords.py`, `src/lighthouse/auth/sessions.py`
- Test: `tests/auth/test_passwords.py`, `tests/auth/test_sessions.py`

**Interfaces:**
- Consumes: `models.Session, models.User`, `clock.utcnow`, `Settings.session_idle_minutes`.
- Produces:
  - `hash_password(pw: str) -> str`, `verify_password(pw: str, hashed: str) -> bool` (argon2).
  - `async create_session(db, user_id: int, idle: timedelta) -> str` (returns raw token; stores SHA-256 hex as `sessions.id`, `expires_at = now + idle`).
  - `async get_session_user(db, token: str) -> User | None` (None if missing/expired).
  - `async extend_session(db, token: str, idle: timedelta, min_step: timedelta = timedelta(minutes=5)) -> bool` — False if expired/missing; writes only when `now + idle - expires_at > min_step`, updating `expires_at` and `users.last_active_at` together.
  - `async delete_session(db, token: str) -> None`.

- [ ] **Step 1: Write failing tests**

```python
def test_hash_roundtrip(): h = hash_password("correct horse"); assert verify_password("correct horse", h) and not verify_password("x", h)

async def test_token_not_stored_raw(session, user):
    tok = await create_session(session, user.id, timedelta(minutes=30))
    assert (await session.get(Session, tok)) is None and (await session.get(Session, sha256(tok))) is not None

async def test_expired_session_returns_none(session, user, fixed_now): ...  # advance clock 31 min → None

async def test_extend_throttled(session, user, fixed_now):
    tok = await create_session(session, user.id, timedelta(minutes=30))
    advance(fixed_now, minutes=1); assert await extend_session(session, tok, timedelta(minutes=30))
    assert row_expires(tok) == T0 + 30min          # no write: moved only 1 min
    advance(fixed_now, minutes=6); await extend_session(...)
    assert row_expires(tok) == T0 + 7min + 30min and user.last_active_at == T0 + 7min

async def test_extend_after_expiry_false(...): ...
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: password hashing and throttled sliding sessions`.

---

### Task 3: App factory, auth API, access dependencies, admin CLI basics

**Files:**
- Create: `src/lighthouse/api/app.py`, `api/auth_routes.py`, `api/schemas.py`, `auth/deps.py`, `src/lighthouse/cli.py`
- Test: `tests/api/conftest.py` (AsyncClient via `ASGITransport`, app built with test session factory), `tests/api/test_auth.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: Task 2 functions.
- Produces:
  - `create_app(settings: Settings, session_factory) -> FastAPI` (mounts routers; serves `frontend/dist` at `/` with SPA fallback if the directory exists).
  - Routes: `POST /api/auth/register {email, password}` → 201 `{status:"pending"}` (409 if email exists, 422 if password < 8 chars or bad email); `POST /api/auth/login` → 200 + `lh_session` cookie (401 on bad credentials); `POST /api/auth/logout` → 204; `POST /api/session/extend` → 204 or 401.
  - Deps: `current_user` (401 if no/expired session), `require_active` (403 for `rejected`/`suspended`), `require_admin` (403 unless `is_admin`).
  - CLI (`python -m lighthouse.cli`): `create-admin EMAIL` (prompts password; creates `status=approved, is_admin=1`), `reset-password EMAIL`.

- [ ] **Step 1: Write failing tests** — `test_register_creates_pending_user`, `test_register_duplicate_409`, `test_short_password_422`, `test_login_sets_httponly_cookie`, `test_login_wrong_password_401`, `test_extend_204_then_401_after_expiry` (Review Focus 5), `test_logout_invalidates_cookie`, `test_suspended_user_403_on_active_routes`, `test_non_admin_403_on_admin_dep`, `test_cli_create_admin_is_approved_admin`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: auth API, access control and admin CLI`.

---

### Task 4: Title normalization, vocabularies and the title index

**Files:**
- Create: `src/lighthouse/matching/normalize.py`, `matching/vocab.py`, `matching/index.py`
- Test: `tests/matching/test_normalize.py`, `tests/matching/test_index.py`

**Interfaces:**
- Produces:
  - `normalize(text: str) -> frozenset[str]` — spec §9.2; also drops gender suffix tokens (`m/w/d`, `m/f/d`, `f/m/x`, `w/m/d`, `h/f`) and punctuation-only tokens; accents folded (`développeur` → `developpeur`).
  - `vocab.SENIORITY: frozenset[str]`, `vocab.FILLER_WORDS = frozenset({"development","application","applications"})`, `vocab.GENERIC_WORDS: frozenset[str]` (≥ 30 generic title words: engineer, developer, manager, analyst, specialist, assistant, consultant, lead, officer, coordinator, …), `vocab.BUILTIN_SYNONYMS: list[frozenset[str]]` (phrase groups, e.g. {"software engineer","software developer","swe","sde"}).
  - `Owner = tuple[int, int]` (user_id, title_id).
  - `@dataclass(frozen=True) TitleIndex: entries: dict[str, list[tuple[frozenset[str], frozenset[Owner]]]]`.
  - `reduced_forms(words: frozenset[str]) -> set[frozenset[str]]` — the variant plus versions with filler words removed, only when ≥ 2 non-filler words remain.
  - `build_index(chips: Iterable[tuple[int, int, str]], word_freq: Mapping[str, int]) -> TitleIndex` — merges identical word-sets across owners; anchor = `min(words, key=lambda w: (GENERIC_RANK if w in GENERIC_WORDS else word_freq.get(w, 0), w))` where `GENERIC_RANK = 10**9`.
  - `match_title(text: str, index: TitleIndex) -> set[Owner]`.
  - `count_words(titles: Iterable[str]) -> Counter[str]`, `chip_vocabulary(chips: Iterable[str]) -> set[str]`.
  - `builtin_chips(title: str) -> list[str]` — typed title + synonym phrases from any group the normalized title matches.

- [ ] **Step 1: Write failing tests**

```python
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Senior Back-End Engineer, Payments", {"backend", "engineer", "payments"}),
        ("Sr. Full Stack Dev – Remote", {"full-stack", "dev", "remote"}),
        ("Backend Engineer (m/w/d)", {"backend", "engineer"}),
        ("C++ Engineer II", {"c++", "engineer"}),
        ("Développeur Backend 🚀", {"developpeur", "backend"}),
        ("", set()),
    ],
)
def test_normalize(raw, expected):
    assert normalize(raw) == frozenset(expected)


CHIPS = [
    (1, 1, "software engineer"),
    (1, 2, "backend engineer"),
    (1, 3, "full stack developer"),
    (2, 4, "software engineer"),
    (2, 5, "data engineer"),
    (3, 6, "registered nurse"),
    (3, 6, "ICU nurse"),
]
FREQ = {
    "engineer": 41000,
    "software": 12000,
    "developer": 9000,
    "data": 3000,
    "backend": 2500,
    "nurse": 1800,
    "full-stack": 1500,
    "registered": 900,
    "icu": 120,
}


def test_matches_from_spec_demo():
    idx = build_index(CHIPS, FREQ)
    assert match_title("Senior Backend Software Engineer, Payments", idx) == {(2, 4), (1, 1), (1, 2)}
    assert match_title("ICU Registered Nurse - Night Shift", idx) == {(3, 6)}
    assert match_title("Software Engineering Manager", idx) == set()
    assert match_title("Marketing Manager", idx) == set()


def test_shared_chip_stored_once():
    assert len(build_index(CHIPS, FREQ).entries["software"]) == 1


def test_anchor_never_generic_without_freq():
    assert "engineer" not in build_index([(1, 1, "data engineer")], {}).entries


def test_filler_reduction():
    assert match_title("Backend Engineer", build_index([(1, 1, "backend development engineer")], {})) == {(1, 1)}


def test_filler_not_reduced_below_two():
    assert match_title("Engineer", build_index([(1, 1, "development engineer")], {})) == set()


def test_anchor_choice_never_changes_results(): ...  # same CHIPS with FREQ={} and with FREQ inverted → identical matches for 10 titles
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: title normalization and anchored title index`.

---

### Task 5: Geo reference data and per-user eligibility

**Files:**
- Create: `src/lighthouse/matching/geo.py`, `matching/data/countries.json` (all ISO-3166 countries: `name`, `aliases`, `regions`), `src/lighthouse/pipeline/eligibility.py`
- Test: `tests/matching/test_geo.py`, `tests/pipeline/test_eligibility.py`

**Interfaces:**
- Produces:
  - Region tags (closed set, also used in the LLM schema, Task 8): `REGIONS = ("europe","eu","eea","schengen","emea","americas","north_america","latin_america","apac","asia","middle_east","africa","oceania")`.
  - `geo.regions_of(country: str) -> frozenset[str]`; `geo.country_names(country: str) -> list[str]` (name + aliases, e.g. DE → Germany, Deutschland); `geo.utc_offset_hours(tz: str, at: datetime) -> float | None`.
  - `@dataclass(frozen=True) UserProfile: user_id: int; residence_country: str | None; timezone: str | None; citizenships: frozenset[str]; targets: tuple[tuple[str, str | None], ...]`.
  - `@dataclass(frozen=True) ClassifiedJob`: `relocation_support: bool | None, visa_sponsorship: str | None, work_auth_requirements: list[dict], work_mode: str | None, remote_scope_type: str | None, remote_scope_values: list, locations: list[dict], source_tags: tuple[str, ...]`.
  - `@dataclass(frozen=True) Eligibility: match_kind: Literal["relocation","remote"]; remote_label: Literal["worldwide","your_region","unspecified"] | None`.
  - `authorized(user: UserProfile, requirements: list[dict]) -> bool` — empty → True; any requirement satisfied → True. Satisfied when `scope=country` and value ∈ citizenships ∪ {residence}, or `scope in (bloc, region)` and value ∈ `regions_of(c)` for some c in citizenships ∪ {residence}.
  - `remote_label(job: ClassifiedJob, user: UserProfile, at: datetime) -> str | None` — None = excluded. Timezone values are `[min_offset, max_offset]` pairs; inclusive overlap with the user's current offset.
  - `evaluate(job: ClassifiedJob, user: UserProfile, at: datetime) -> Eligibility | None` — relocation checked first (spec §10.3); else remote if `work_mode == "remote"`.
  - `location_prefilter(location_raw: str | None, looks_remote: bool, user: UserProfile) -> bool` — True if remote, location empty/None, or text mentions any target country name/alias or target city (case-insensitive, whole word).

- [ ] **Step 1: Write failing tests** (users: BD citizen living in BD, tz Asia/Dhaka, targets DE·Berlin, NL·any)

```python
def test_regions():
    assert {"eu", "europe", "schengen", "emea"} <= regions_of("DE") and "asia" in regions_of("BD")


def test_relocation_berlin_sponsor():
    assert evaluate(job(locations=[{"city": "Berlin", "country": "DE"}], visa_sponsorship="yes"), U, AT) == Eligibility(
        "relocation", None
    )


def test_relocation_wrong_city_hidden():
    assert evaluate(job(locations=[{"city": "Hamburg", "country": "DE"}], visa_sponsorship="yes"), U, AT) is None


def test_relocation_country_level_job_matches_city_target(): ...  # city None → shown
def test_eu_authorization_excludes_bd_citizen():
    assert (
        evaluate(
            job(
                ...,
                relocation_support=True,
                work_auth_requirements=[{"scope": "bloc", "value": "eu", "kind": "existing_work_authorization"}],
            ),
            U,
            AT,
        )
        is None
    )


def test_eu_authorization_allows_german_citizen(): ...
def test_arbeitnow_tag_counts_as_sponsorship():
    assert (
        evaluate(
            job(locations=[DE], visa_sponsorship="not_mentioned", source_tags=("arbeitnow_visa",)), U_de_target, AT
        ).match_kind
        == "relocation"
    )


def test_remote_in_target_country_with_sponsorship_is_relocation(): ...
@pytest.mark.parametrize(
    "scope,values,label",
    [
        ("worldwide", [], "worldwide"),
        ("regions", ["apac"], "your_region"),
        ("countries", ["US"], None),
        ("timezones", [[3, 8]], "your_region"),
        ("timezones", [[-8, -4]], None),
        ("unspecified", [], "unspecified"),
    ],
)
def test_remote_labels(scope, values, label): ...
def test_incomplete_profile_never_raises():  # Review Focus 3
    bare = UserProfile(9, None, None, frozenset(), ())
    assert evaluate(remote_job("regions", ["europe"]), bare, AT) == Eligibility("remote", "your_region")
    assert evaluate(remote_job("unspecified", []), bare, AT).remote_label == "unspecified"


def test_prefilter():
    assert (
        location_prefilter("Berlin, Germany", False, U)
        and location_prefilter(None, False, U)
        and not location_prefilter("Paris, France", False, U)
    )
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement (`countries.json` generated once by a throwaway script from `pycountry` + hand-written region mapping; commit the JSON only). **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: geo reference data and per-user eligibility rules`.

---

### Task 6: Keyword gate and dedup key

**Files:**
- Create: `src/lighthouse/pipeline/gate.py`, `pipeline/dedup.py`
- Test: `tests/pipeline/test_gate.py`, `tests/pipeline/test_dedup.py`

**Interfaces:**
- Produces:
  - `RELOCATION_PHRASES: tuple[str, ...]`, `REMOTE_PHRASES: tuple[str, ...]` (spec §10.1 lists; single editable module).
  - `looks_remote(text: str) -> bool`.
  - `gate(title: str, description: str, source_remote_flag: bool | None, source_tags: tuple[str, ...]) -> list[str]` → subset of `["relocation","remote"]`; empty list = fail.
  - `dedup_key(company: str | None, title: str, location: str | None) -> str | None` — None if company or location missing (never merge on partial data); else `f"{norm_company}|{' '.join(sorted(normalize(title)))}|{norm_location}"` where company strips legal suffixes (GmbH, Inc, Ltd, B.V., AB, …) and location is lowercased with punctuation/whitespace collapsed.

- [ ] **Step 1: Write failing tests** — `test_visa_sponsorship_passes`, `test_blue_card_passes`, `test_kennismigrant_passes`, `test_negative_phrase_still_passes` ("we do not offer visa sponsorship" → `["relocation"]`), `test_remote_flag_passes`, `test_remote_phrase_passes` ("work from anywhere"), `test_arbeitnow_tag_passes`, `test_plain_onsite_fails`, `test_both_paths`; `test_dedup_same_job_two_sources_equal` ("Kestrel Pay GmbH"/"Kestrel Pay", "Sr. Backend Engineer"/"Backend Engineer", "Berlin, DE"/"berlin de"), `test_dedup_different_location_differs`, `test_dedup_missing_company_none`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: keyword gate and strict cross-source dedup key`.

---

### Task 7: Settings API

**Files:**
- Create: `src/lighthouse/api/settings_routes.py` (extend `api/schemas.py`)
- Test: `tests/api/test_settings.py`

**Interfaces:**
- Consumes: deps from Task 3; `builtin_chips`, `normalize` from Task 4.
- Produces routes (all require `current_user` + `require_active`):
  - `GET /api/me` → `{id, email, is_admin, status, residence_country, timezone, min_yoe, citizenships[], next_run_at, last_updated_at}` (`next_run_at` = last scheduled run start + interval, or null; `last_updated_at` = last finished run).
  - `PUT /api/me/profile {residence_country, timezone, citizenships[]}` — ISO-2 validated against `countries.json`, IANA tz validated via `zoneinfo`.
  - `PUT /api/me/min-yoe {min_yoe: int|null}` (0–40).
  - `GET/POST /api/me/locations {country, city|null}`, `DELETE /api/me/locations/{id}` (409 on duplicate).
  - `GET/POST /api/me/titles {title}`, `DELETE /api/me/titles/{id}` — POST stores the title and `builtin_chips(title)` as `title_chips(origin="builtin")`; responses never include chips.

- [ ] **Step 1: Write failing tests** — `test_me_shape`, `test_profile_rejects_bad_country_422`, `test_profile_rejects_bad_timezone_422`, `test_location_duplicate_409`, `test_add_title_stores_builtin_chips_but_hides_them` (response keys == `{"id","title"}`; DB has ≥ 1 chip with origin builtin), `test_delete_title_cascades_chips`, `test_pending_user_can_edit_settings`, `test_cannot_delete_other_users_location_404`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: settings API for profile, locations, titles and min YoE`.

---

### Task 8: OpenRouter client (classification + title variants)

**Files:**
- Create: `src/lighthouse/pipeline/llm.py`
- Test: `tests/pipeline/test_llm.py` (respx)

**Interfaces:**
- Consumes: `REGIONS` (Task 5).
- Produces:
  - `class LLMStopError(Exception)` — 401/402/403 (bad key, no credit, key limit). `class LLMJobError(Exception)` — timeout, 5xx, invalid/mismatched JSON.
  - `@dataclass(frozen=True) LLMUsage: tokens_in: int; tokens_out: int; cost_usd: float`.
  - `class Classification(pydantic.BaseModel)` with fields of spec §11 (`relocation_support: bool`, `relocation_evidence: str | None`, `visa_sponsorship: Literal["yes","no","not_mentioned"]`, `visa_evidence: str | None`, `work_authorization_requirements: list[AuthReq]`, `titles: list[str]` (min 1), `company: str | None`, `locations: list[Loc]` (country ISO-2), `work_mode: Literal[...]`, `employment_type: Literal["full_time","part_time","contract","internship","unknown"]`, `remote_scope: RemoteScope | None` (`type` per §11; `values`: ISO-2 list, `REGIONS` items, or `[min,max]` offset pairs), `requirements: list[str]` (max 6), `yoe_min: int | None`, `yoe_max: int | None`, `posted_date: date | None`).
  - `@dataclass JobForLLM: title, company, location, source_remote_flag, description` (description capped at 24,000 chars).
  - `class LLMClient(api_key: str, model: str, http: httpx.AsyncClient)`:
    - `async classify(job: JobForLLM) -> tuple[Classification, LLMUsage]`
    - `async expand_title(title: str) -> tuple[list[str], LLMUsage]` (5–20 variants, lowercase, no seniority words)
  - Request: `POST https://openrouter.ai/api/v1/chat/completions` with `response_format={"type":"json_schema","json_schema":{"name":..., "strict":True,"schema":...}}` and `usage={"include": True}`; usage read from `response.usage` (`prompt_tokens`, `completion_tokens`, `cost`).
  - Prompt rules: relocation/visa only when explicit, with quoted evidence; extract authorization requirements as stated; never infer worldwide from silence (silence → `unspecified`).

- [ ] **Step 1: Write failing tests** — `test_classify_parses_and_reports_usage` (mocked response with `usage.cost=0.00031` → `LLMUsage(2400,250,0.00031)`), `test_request_uses_json_schema_and_usage_include` (inspect sent body), `test_invalid_json_raises_job_error`, `test_schema_mismatch_raises_job_error`, `test_timeout_raises_job_error`, `test_402_raises_stop_error`, `test_403_key_limit_raises_stop_error`, `test_401_raises_stop_error`, `test_expand_title_returns_variants`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: OpenRouter client with structured classification and usage accounting`.

---

### Task 9: Source framework, ATS fetchers, ATS dataset import

**Files:**
- Create: `src/lighthouse/sources/base.py`, `sources/http.py`, `sources/greenhouse.py`, `sources/ashby.py`, `sources/lever.py`, `sources/ats_import.py`; extend `cli.py` with `import-ats PATH_OR_URL` and `add-board ATS SLUG`
- Test: `tests/sources/test_ats.py`, `tests/sources/test_ats_import.py`, fixtures `tests/fixtures/{greenhouse,ashby,lever}_*.json` (trimmed real responses, incl. one malformed item each)

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) RawJob: source: str; source_job_id: str; url: str; title: str; company: str | None; location: str | None; description: str; posted_at: datetime | None; remote_flag: bool | None; tags: tuple[str, ...] = (); ats_board_id: int | None = None`.
  - `@dataclass FetchBatch: source: str; jobs: list[RawJob]; board_id: int | None = None; complete: bool = False; error: str | None = None; status: int | None = None; detected_host: str | None = None`.
  - `@dataclass FetchContext: http: httpx.AsyncClient; boards: list[BoardRef]; titles: list[str]; countries: frozenset[str]; lookback: timedelta; now: datetime; himalayas_key: str` with `BoardRef(id, ats, slug, host)`.
  - `class Source(Protocol): name: str; def fetch(self, ctx: FetchContext) -> AsyncIterator[FetchBatch]`.
  - `http.make_client() -> httpx.AsyncClient` (timeout 20 s, UA `Lighthouse/1.0`), `http.host_limiter(host: str) -> asyncio.Semaphore` (default 8 concurrent per host).
  - `html_to_text(html: str) -> str` in `base.py` (selectolax; keeps paragraph/list breaks).
  - `GreenhouseSource`, `AshbySource`, `LeverSource` — one `FetchBatch` per board; `complete=True` only on HTTP 200 + parsed body; 404 → `complete=False, status=404`; Lever retries on the EU host after a global 404 and, on success, sets `detected_host="eu"`.
  - `async import_ats(db, rows: Iterable[dict]) -> int` — upserts `origin="dataset"`, never modifies or deletes `origin="manual"` rows.

- [ ] **Step 1: Write failing tests** — per ATS: `test_parses_jobs` (exact title/url/id/location/remote flag from fixture), `test_skips_item_missing_title_or_url` (Review Focus 1), `test_unparseable_date_becomes_none`, `test_duplicate_ids_in_response_kept_once`, `test_404_board_not_complete`, `test_500_not_complete`; Lever `test_eu_fallback_sets_detected_host`; import: `test_import_upserts_dataset_rows`, `test_import_preserves_manual_rows`, `test_lookback_drops_old_dated_postings`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: source framework, Greenhouse/Ashby/Lever fetchers and ATS import`.

---

### Task 10: Feed sources — Himalayas, Arbeitnow, HN, We Work Remotely

**Files:**
- Create: `src/lighthouse/sources/{himalayas,arbeitnow,hn,wwr}.py`
- Test: `tests/sources/test_feeds.py`, fixtures `tests/fixtures/{himalayas,arbeitnow_visa,arbeitnow,hn_search,hn_item,wwr}.{json,xml}`

**Interfaces:**
- Consumes: Task 9 types.
- Produces (all `complete=False`; feeds never close jobs):
  - `HimalayasSource` — one request per entry in `ctx.titles` (already distinct, normalized) × country filter from `ctx.countries` plus a worldwide query; `remote_flag=True`; sends `HIMALAYAS_API_KEY` if set.
  - `ArbeitnowSource` — paginates `?visa_sponsorship=true` (tag `arbeitnow_visa`) then the general feed; a job seen in both keeps the tag.
  - `HNSource` — finds the current and previous month "Who is hiring" stories; each top-level comment → `RawJob(source="hn", source_job_id=<comment id>, title=<first line>, description=<full text>, company=None, location=None, posted_at=<comment time>)`.
  - `WWRSource` — RSS items → `RawJob` with `remote_flag=True`.

- [ ] **Step 1: Write failing tests** — `test_himalayas_one_request_per_distinct_title` (respx call count), `test_arbeitnow_visa_tag_applied_and_merged`, `test_hn_comment_becomes_job_with_full_text`, `test_hn_deleted_comment_skipped`, `test_wwr_parses_items`, `test_feed_http_error_yields_error_batch_and_no_raise`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: Himalayas, Arbeitnow, HN and WWR feed sources`.

---

### Task 11: Storage helpers, closure and purge

**Files:**
- Create: `src/lighthouse/pipeline/store.py`, `pipeline/closure.py`, `pipeline/purge.py`
- Test: `tests/pipeline/test_store.py`, `tests/pipeline/test_closure.py`, `tests/pipeline/test_purge.py`

**Interfaces:**
- Consumes: models, `RawJob`, `dedup_key`.
- Produces:
  - `content_hash(job: RawJob) -> str` (SHA-256 of title + company + location + description).
  - `async lookup_known(db, keys: list[tuple[str, str]]) -> dict[tuple[str, str], tuple[int, str]]` → `(job_id, content_hash)`; batches of 500.
  - `async purged_keys(db, keys) -> set[tuple[str, str]]`.
  - `async touch_seen(db, job_ids: list[int], now) -> None` (sets `last_seen_at=now`, `closed_at=NULL`).
  - `async upsert_jobs(db, jobs: list[RawJob], now) -> dict[tuple[str, str], int]` — inserts new; for changed hash updates content, resets `gate_status/cls_status` to `pending`; `description_z = zlib.compress(...)`; sets `dedup_key`, `posted_at_approx = posted_at is None`.
  - `async close_missing(db, board_id: int, fetched_at: datetime) -> int` — spec §8.1.
  - `async close_board_jobs(db, board_id: int, now) -> int` — used when a board is deactivated.
  - `async record_board_result(db, batch: FetchBatch, now, deactivate_after: int = 3) -> None` — success resets failures (and stores `detected_host`); failure increments; reaching the threshold sets `active=0` and calls `close_board_jobs`.
  - `async purge_old(db, now, retention: timedelta) -> int` — deletes jobs older than retention by `COALESCE(posted_at, first_seen_at)` in batches of 1,000, inserting `purged_jobs` rows first; `user_jobs` go via cascade.

- [ ] **Step 1: Write failing tests** — `test_unchanged_job_only_touched`, `test_changed_job_resets_gate_and_cls`, `test_description_roundtrips_compressed`, `test_close_missing_marks_only_absent_open_jobs`, `test_reappearing_job_reopens`, `test_failed_fetch_closes_nothing` (via `record_board_result` with status 500), `test_board_deactivated_after_3_failures_closes_jobs`, `test_purge_uses_first_seen_when_undated`, `test_purge_cascades_user_jobs_and_records_tombstone`, `test_purged_key_detected`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: job storage, closure detection and 90-day purge`.

---

### Task 12: Run pipeline orchestration

**Files:**
- Create: `src/lighthouse/pipeline/run.py`, `src/lighthouse/logging.py`
- Test: `tests/pipeline/test_run.py` (fake sources yielding fixed `FetchBatch`es; fake `LLMClient` with scripted results/errors)

**Interfaces:**
- Consumes: everything in Tasks 4–11.
- Produces:
  - `@dataclass RunReport: run_id: int; status: str; jobs_fetched: int; jobs_classified: int; tokens_in: int; tokens_out: int; cost_usd: float; details: dict; error_summary: str | None`. `details` keys: `funnel` {`fetched`, `unchanged`, `new_or_changed`, `title_match`, `gate_passed`, `classified`, `dup_reused`, `new_user_rows`, `users_with_new`} and `sources` {name: {`fetched`,`new_or_changed`,`matched`,`errors`,`seconds`}}.
  - `async execute_run(session_factory, run_id: int, sources: Sequence[Source], llm: LLMClient, settings: Settings, heartbeat: Callable[[], Awaitable[None]]) -> RunReport` performing spec §8 steps 1–14 in order. Notes the plan pins:
    - Approved users only (`status='approved'`) feed indexes, Himalayas titles and eligibility.
    - Title matching uses `match_title(job.title)`, except `source == "hn"` where it uses `match_title(job.description)` (one comment may list several roles). Word counting uses titles only (HN first lines).
    - Step 2 uses `llm.expand_title` for titles with no `origin='llm'` chips; usage added to run totals.
    - Classification candidates = jobs where some approved user passed title match + prefilter + gate; cross-source duplicates copy the original's classification columns instead.
    - `LLMJobError` → `cls_attempts += 1`; `cls_status='failed'` at 3 attempts, else stays `pending`. `LLMStopError` → stop classifying, `status='partial'`, `error_summary` names the cause and pending count.
    - Pending jobs from earlier runs that still have a matching approved user are retried each run.
    - After the run: `title_word_counts` replaced with counts for `chip_vocabulary` words only; one log line `logger.info(json.dumps({"event":"run_finished", **asdict(report)}))` on logger `lighthouse.run`.

- [ ] **Step 1: Write failing tests** (scenario: users A (approved, backend engineer, DE·Berlin), B (approved, registered nurse, remote), C (pending, data engineer))

```python
async def test_only_needed_jobs_classified(...):
    # fetched: Berlin backend w/ sponsorship, Paris backend w/ sponsorship, remote nurse worldwide,
    #          marketing manager, data engineer remote (only C wants it)
    report = await execute_run(...)
    assert fake_llm.classified_titles == {"Backend Engineer (Berlin)", "Registered Nurse"}
    assert user_jobs(A) == {"Backend Engineer (Berlin)"} and user_jobs(B) == {"Registered Nurse"} and user_jobs(C) == set()
    assert report.details["funnel"]["title_match"] == 3  # Berlin, Paris, nurse; data-engineer job has no approved owner

async def test_second_run_unchanged_jobs_not_reclassified(...): assert fake_llm.calls == 0 on rerun
async def test_duplicate_reuses_classification(...): ...   # same job on greenhouse + himalayas → 1 LLM call, 1 user row
async def test_key_limit_marks_partial_and_keeps_pending(...):  # Review Focus 4
    fake_llm.script = [ok, LLMStopError("key limit")]
    r = await execute_run(...); assert r.status == "partial" and pending_count() >= 1
async def test_job_error_retries_then_fails_after_3(...): ...
async def test_variants_generated_for_titles_without_llm_chips(...): ...
async def test_report_totals_include_expansion_usage(...): ...
async def test_word_counts_saved_only_for_chip_words(...): ...
async def test_purge_runs_first(...): ...
async def test_closure_only_for_complete_batches(...): ...
async def test_logs_one_run_finished_line(caplog): ...
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement as small stage functions (`_purge`, `_expand_variants`, `_build_indexes`, `_fetch_and_store`, `_gate`, `_classify`, `_deliver`, `_finish`) called in order. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: run pipeline orchestration with funnel report`.

---

### Task 13: Worker scheduler loop

**Files:**
- Create: `src/lighthouse/worker.py`
- Test: `tests/test_worker.py`

**Interfaces:**
- Consumes: `execute_run`, models `Run`.
- Produces:
  - `@dataclass(frozen=True) SchedulerState: queued_run_id: int | None; running_run_id: int | None; running_heartbeat: datetime | None; last_scheduled_start: datetime | None`.
  - `Action = tuple[Literal["recover"], int] | tuple[Literal["start"], int | None, Literal["manual","scheduled"]] | tuple[Literal["wait"]]`.
  - `decide(state: SchedulerState, now: datetime, interval: timedelta, stale_after: timedelta = timedelta(minutes=5)) -> Action` — order: stale running → `("recover", id)`; fresh running → wait; queued → `("start", id, "manual")`; `last_scheduled_start is None or now >= last + interval` → `("start", None, "scheduled")`; else wait.
  - `async load_state(db) -> SchedulerState`, `async run_forever(settings, session_factory, poll_seconds: int = 30) -> None` (recover = mark `failed` with `error_summary="worker restarted during run"`; refuses to start runs while Alembic revision ≠ head and logs it), entry point `python -m lighthouse.worker`.

- [ ] **Step 1: Write failing tests** — `test_first_boot_starts_scheduled`, `test_waits_until_interval`, `test_starts_at_interval`, `test_long_downtime_starts_exactly_one`, `test_manual_queued_starts_manual`, `test_running_fresh_waits_even_if_queued`, `test_stale_running_recovers`, `test_manual_runs_do_not_shift_schedule` (last_scheduled_start ignores manual runs).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: DB-driven worker scheduler`.

---

### Task 14: Jobs API

**Files:**
- Create: `src/lighthouse/api/jobs_routes.py`
- Test: `tests/api/test_jobs.py`

**Interfaces:**
- Produces:
  - `GET /api/jobs?kind=all|relocation|remote&hide_viewed=false&limit=50&offset=0` → `{items: JobRow[], total}`; pending users get `{items: [], total: 0}`.
  - `JobRow`: `{id, url, posted_at, posted_at_approx, title, extra_roles, company, location, match_kind, badge, remote_label, requirements[], yoe_min, yoe_max, source, viewed, closed, new}` where `title = titles[0]`, `extra_roles = len(titles)-1`, `location` = first classified location rendered "City, CC" (fallback `location_raw`), `badge ∈ {"relocation_visa","relocation","worldwide","your_region","unspecified"}` (`relocation_visa` when `visa_sponsorship=="yes"` or `arbeitnow_visa` tag), `new = run_id == latest finished run id and not viewed`.
  - Sort: `COALESCE(posted_at, first_seen_at) DESC`.
  - Min YoE filter from the user's `min_yoe` (spec §10.4): keep if both yoe null, else `(yoe_max if yoe_max is not None else yoe_min) >= min_yoe`.
  - `POST /api/jobs/{id}/view`, `DELETE /api/jobs/{id}/view` → 204; 404 if the user has no such row.

- [ ] **Step 1: Write failing tests**

```python
@pytest.mark.parametrize("yoe_min,yoe_max,setting,shown", [
  (5,None,5,True), (3,5,5,True), (7,None,5,True), (2,None,5,False), (1,3,5,False), (None,None,5,True), (2,None,None,True)])
async def test_min_yoe_rule(...): ...
async def test_sorted_newest_first_with_first_seen_fallback(...): ...
async def test_hide_viewed(...): ...
async def test_kind_filter(...): ...
async def test_new_flag_only_latest_run_unviewed(...): ...
async def test_badge_relocation_visa_for_arbeitnow_tag(...): ...
async def test_closed_flag(...): ...
async def test_extra_roles(...): ...
async def test_view_missing_job_404(...): ...     # Review Focus 5
async def test_pending_user_gets_empty_list(...): ...
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: jobs listing and viewed state API`.

---

### Task 15: Admin API

**Files:**
- Create: `src/lighthouse/api/admin_routes.py`
- Test: `tests/api/test_admin.py`

**Interfaces:**
- Produces (all `require_admin`):
  - `GET /api/admin/users` → rows `{id, email, status, is_admin, residence_country, created_at, last_active_at, online, title_count, location_count}`; order: pending first, then `created_at` desc; `online = last_active_at > now - 2 min`.
  - `POST /api/admin/users/{id}/{approve|reject|suspend|make-admin}` → 204 (`approve` sets `approved_at`); `DELETE /api/admin/users/{id}` → 204; an admin cannot suspend/delete themselves (409).
  - `GET /api/admin/users/{id}/variants` → `[{title_id, title, chips:[{chip, origin}]}]`; `POST /api/admin/titles/{id}/regenerate` → 204 (deletes `origin='llm'` chips).
  - `GET /api/admin/runs?limit=20` → run rows incl. `details`; `GET /api/admin/runs/{id}`.
  - `POST /api/admin/runs` → 201 `{id}` (inserts `status='queued', trigger='manual'`); 409 if any run is queued or running.
  - `GET /api/admin/stats` → `{next_run_at, interval_hours, spend_30d_usd, runs_30d, jobs_stored}`.

- [ ] **Step 1: Write failing tests** — `test_users_pending_first`, `test_approve_sets_status_and_time`, `test_admin_cannot_suspend_self_409`, `test_variants_visible_to_admin_only`, `test_regenerate_deletes_llm_chips_only`, `test_run_now_queues_manual`, `test_run_now_twice_409` (Review Focus 5), `test_stats_spend_sums_last_30_days`, `test_non_admin_403`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: admin API for users, variants, runs and stats`.

---

### Task 16: Frontend scaffold, theme, API client, session loop, auth pages

**Files:**
- Create: `frontend/{package.json,vite.config.ts,tsconfig.json,index.html}`, `frontend/src/{main.tsx,app.tsx,api.ts,session.ts,theme.css}`, `src/pages/{Login,Register,About}.tsx`, `src/components/{TopBar,Notice,Chip,Badge}.tsx`
- Test: `frontend/src/session.test.ts`, `frontend/src/app.test.tsx`

**Interfaces:**
- Consumes: Task 3 and 7 routes.
- Produces:
  - `api.ts`: `request<T>(method, path, body?) -> Promise<T>`; throws `ApiError {status}`; on 401 calls the registered `onUnauthorized` handler.
  - `session.ts`: `startSessionKeepAlive(extend: () => Promise<void>, intervalMs = 60_000) -> () => void` — calls once immediately, then every interval; returns stop.
  - `theme.css`: CSS variables for every Sage token in spec §13 (names `--bg --surface --border --row --text --muted --accent --accent-soft --accent-text --blue-bg --blue --amber-bg --amber --red-bg --red`), DM Sans + JetBrains Mono via @fontsource.
  - Routing (preact-iso): `/login`, `/register`, `/` (Jobs), `/settings`, `/admin`, `/about`; unauthenticated → `/login`; admin route hidden unless `me.is_admin`; rejected/suspended → notice-only screen.
  - Vite dev proxy `/api` → `http://localhost:8000`; build output `frontend/dist`.
  - About page: attributions for Himalayas and the storesignalhq ATS dataset (CC BY 4.0).

- [ ] **Step 1: Write failing tests** — `test keepalive calls once on mount and every 60s` (vi fake timers: 0 → 1 call, +60s → 2, +120s → 3; stop prevents further), `test 401 redirects to /login`, `test register shows pending message`.
- [ ] **Step 2:** `npm test` → FAIL. **Step 3:** Implement. **Step 4:** `npm test` → PASS; `npm run build` succeeds.
- [ ] **Step 5:** Commit `feat: frontend scaffold, Sage theme, session keep-alive and auth pages`.

---

### Task 17: Jobs page

**Files:**
- Create: `frontend/src/pages/Jobs.tsx`, `src/components/{JobsTable,FilterBar}.tsx`
- Test: `frontend/src/pages/Jobs.test.tsx`

**Interfaces:**
- Consumes: `GET /api/jobs`, view/unview routes, `GET /api/me`, `PUT /api/me/min-yoe`.
- Produces UI per spec §13 and mockup `themes-2.html` option G: filter bar (segmented All/Relocation/Remote, Min YoE stepper writing the profile setting, Hide viewed toggle, "Updated Xh ago" from `me.last_updated_at`); columns Posted · Title (+ new dot, "+N roles") · Company · Location + badge · Requirements chips · YoE · Source · eye; viewed rows at 45% opacity; closed rows greyed with "Closed"; approximate dates italic with "~"; pending users see the amber "waiting for approval" notice and empty state (mockup `settings-admin.html` 1b).

- [ ] **Step 1: Write failing tests** — `clicking title opens url in new tab and marks viewed` (window.open spy + POST view), `eye toggles unview`, `hide viewed refetches with hide_viewed=true`, `renders badge text per badge value` (relocation_visa → "Relocation + visa"), `approx date rendered with tilde`, `pending user sees approval notice`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: jobs page`.

---

### Task 18: Settings page

**Files:**
- Create: `frontend/src/pages/Settings.tsx`
- Test: `frontend/src/pages/Settings.test.tsx`

**Interfaces:**
- Consumes: Task 7 routes.
- Produces UI per mockup `settings-v2.html`: notice "Changes apply from the next update — in Xh (date). Jobs already in your list stay."; side nav; Profile (citizenship multi-select chips, residence country, timezone defaulting to `Intl.DateTimeFormat().resolvedOptions().timeZone`); Locations (country + optional city → chips); Job titles (title chips only, hint "Not seeing a role you expected? Add it as its own title."); Filters (min YoE stepper). Autosave on change (debounced 500 ms), "Saved automatically" indicator.

- [ ] **Step 1: Write failing tests** — `adding a title posts and shows chip without variants`, `removing a location calls DELETE`, `timezone defaults to browser zone when unset`, `next-update notice shows hours from me.next_run_at`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: settings page`.

---

### Task 19: Admin pages

**Files:**
- Create: `frontend/src/pages/Admin.tsx` (tabs Users / Runs)
- Test: `frontend/src/pages/Admin.test.tsx`

**Interfaces:**
- Consumes: Task 15 routes.
- Produces UI per mockup `settings-admin.html` sections 2–3: Users table (pending highlighted first with Approve/Reject; status pill; registered; last active / "Online now"; counts; Make admin / Suspend / Delete with confirm; "Variants" drawer read-only with Regenerate); Runs tab (Run now button disabled with "Run in progress" when a run is queued/running; stat cards; run table; expandable row with funnel and per-source table; red reason line for partial/failed).

- [ ] **Step 1: Write failing tests** — `approve moves user out of pending`, `run now disabled while running` (409 → shows "Run in progress"), `expanding run shows funnel numbers from details`, `partial run shows error_summary`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: admin pages`.

---

### Task 20: Packaging — Docker, compose, README

**Files:**
- Create: `Dockerfile` (stage 1 node builds `frontend/dist`; stage 2 python + uv installs package, copies dist), `docker-compose.yml`, `README.md`; finalize `.env.example`
- Test: `tests/test_packaging.py` (smoke)

**Interfaces:**
- Produces:
  - `web`: `sh -c "alembic upgrade head && uvicorn lighthouse.api.app:app_from_env --host 0.0.0.0 --port 8000 --workers 1"`; `worker`: `python -m lighthouse.worker`; shared volume `./data:/app/data`; `env_file: .env`; worker `depends_on: web`.
  - `api.app.app_from_env()` factory reading `Settings` from env.
  - README: setup, env vars table (copy of spec §3), `create-admin`, `import-ats`, reverse-proxy/HTTPS note, OpenRouter key-limit advice.

- [ ] **Step 1: Write failing test** — `test_app_from_env_serves_index_and_api` (with built dist fixture dir: `GET /` → 200 HTML, `GET /api/me` → 401).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS; `docker compose build` succeeds; `docker compose up` → `curl localhost:8000/api/me` returns 401 and worker logs "waiting" or starts the first run.
- [ ] **Step 5:** Commit `build: docker images, compose and README`.

---

### Task 21: Model benchmark and default model

**Files:**
- Create: `scripts/benchmark_models.py`, `tests/fixtures/benchmark/postings.jsonl` (~50 real postings fetched via Tasks 9–10 fetchers, each with hand-labelled `expected`: `relocation_support`, `visa_sponsorship`, `work_authorization_requirements`, `work_mode`, `remote_scope.type`)
- Modify: `src/lighthouse/config.py` (default `openrouter_model`), `README.md`

**Interfaces:**
- Consumes: `LLMClient.classify`.
- Produces: `uv run python scripts/benchmark_models.py --models <ids...>` printing per model: accuracy on each labelled field, total tokens, total cost; candidates from spec §11.

- [ ] **Step 1:** Assemble and label the 50 postings (mix: explicit sponsorship, relocation-only, "must have EU work authorization", worldwide remote, region-limited remote, bare "Remote", negative "no sponsorship"). Ask the owner to spot-check labels.
- [ ] **Step 2:** **Owner approval required** before running (spends real money, est. < $0.20 total). Run the benchmark for all six models.
- [ ] **Step 3:** Set `openrouter_model` default to the cheapest model with 100% on `relocation_support`/`visa_sponsorship` and the best work-authorization accuracy; record the results table in README.
- [ ] **Step 4:** Run full suite `uv run pytest && (cd frontend && npm test)` → PASS.
- [ ] **Step 5:** Commit `chore: benchmark models and set default OPENROUTER_MODEL`.
