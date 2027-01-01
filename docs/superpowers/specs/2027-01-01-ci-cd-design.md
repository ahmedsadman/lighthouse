# CI/CD with GitHub Actions, Kamal and Athena — Design

Date: 2027-01-01 · Status: approved by owner in conversation · Inspiration: `~/Dev/roam` (`.github/workflows/`,
`config/deploy.*.yml`, `.kamal/secrets`), minus its mobile parts

## Why
Lighthouse runs only on the owner's machine (`docker compose`). It should run on the owner's VPS at
**https://lighthouse.muhib.me**, deployed the way roam is: pull requests are checked, every push to `main` that
touches the app is checked, built into an image and deployed with Kamal, and the production env lives in Athena (the
owner's self-hosted secrets manager), not in files on the VPS or in GitHub.

Goals: checks on every PR; hands-off deploys from `main`; a linter and formatter for both backend and frontend;
production secrets only in Athena; a deploy never silently costs a 48-hour run cycle.

Non-goals: mobile anything; staging environments; moving the local database (production **starts with an empty
database**, owner's choice); a Python type checker; backup automation on the VPS.

Anti-goals: a deploy that leaves two workers running runs at once; secrets printed in workflow logs or committed; a
format pass mixed into functional commits (unreadable history).

## Constraints
- 1 GB VPS shared with roam, Athena, Dozzle and other containers (worker peak ~256 MB, parent idle ~50 MB). Same VPS and
  `deploy` SSH user as roam; kamal-proxy already runs there and owns ports 80/443.
- Public GitHub repo (`ahmedsadman/lighthouse`): forks' PRs get no secrets (CI needs none); only `main` deploys.
  Athena's README: whoever can push to `main` is inside the trust boundary; deploy secrets belong on a GitHub
  `production` environment.
- Cloudflare in front (proxied, SSL Full (strict)), as for roam; kamal-proxy gets the Let's Encrypt certificate. The
  VPS already accepts ports 80/443 only from Cloudflare (owner, 2027-01-01), so Cloudflare's headers can be trusted.
- Tests never touch the network or read `.env`. No `Co-Authored-By`/AI attribution in commits.

## Approaches
1. **One image, one Kamal service with two roles (chosen).** `web` (uvicorn, behind kamal-proxy) and `worker` (the
   scheduler, no proxy) run from the same image, sharing one volume. Kamal's native way to run several processes of
   one app.
2. Two Kamal configs like roam (`deploy.server.yml` + `deploy.web-ui.yml`). Roam needs two because it has two images;
   lighthouse has one, so this duplicates config and splits one app's deploy into two.
3. Build on the VPS (`kamal deploy` without `--skip-push`, or compose over SSH). Rejected: roam deliberately never
   builds on the VPS (1 GB RAM; the frontend build alone is heavy).

Lint/format tools: **ruff** (lint + format) for Python; **eslint + prettier** for the frontend, matching roam. Biome
(one tool) was considered and dropped for consistency with roam.

## 1. Checks (`.github/workflows/checks.yml`, reusable, `workflow_call`)
Inputs `backend` and `frontend` (booleans, default true), so callers run only the parts that changed.
- **backend** (Python 3.12 from `.python-version`, `astral-sh/setup-uv`, `uv sync --frozen`):
  `uv run ruff check .` → `uv run ruff format --check .` → `uv run pytest -q`.
- **frontend** (`working-directory: frontend`, Node 22 = the Dockerfile's, npm cache on `frontend/package-lock.json`):
  `npm ci` → `npm run format:check` → `npm run lint` → `npm test` → `npm run build`.
  `build` is `tsc --noEmit && vite build`, so it is also the type check (Vite itself does not check types); no
  separate `tsc` step.
- `permissions: contents: read`. Action versions as in roam (`actions/checkout@v7`, `actions/setup-node@v7`, …).

## 2. Pull requests (`.github/workflows/ci.yml`)
`on: pull_request`. `dorny/paths-filter@v4` decides the parts:
- backend: `src/**`, `tests/**`, `migrations/**`, `pyproject.toml`, `uv.lock`, `alembic.ini`, `.github/workflows/**`;
- frontend: `frontend/**`, `.github/workflows/**`.
Calls `checks.yml` with those. Concurrency per ref with `cancel-in-progress: true`.

## 3. Deploy (`.github/workflows/deploy.yml`)
`on: push: branches: [main]` and `workflow_dispatch` (no inputs: there is one image, a manual run always deploys).
Concurrency group `deploy-production`, `cancel-in-progress: false`.
1. **detect-changes**: on push, paths-filter over everything that reaches the image or the deploy: the backend and
   frontend paths above plus `Dockerfile`, `.dockerignore`, `config/deploy.yml`, `.kamal/**`. Docs-only pushes
   (`docs/**`, `*.md`, `.impeccable/**`, `Makefile`) deploy nothing. Manual dispatch always deploys.
   Outputs `deploy`, `backend`, `frontend`.
2. **checks**: `checks.yml` with the changed parts (both on manual dispatch).
3. **build** (`packages: write`): buildx, login to GHCR with `GITHUB_TOKEN`, build `.` for `linux/amd64`, push
   `ghcr.io/ahmedsadman/lighthouse:${{ github.sha }}` and `:latest`, label `service=lighthouse` (Kamal only deploys
   images labelled with its service), build arg `APP_VERSION=${{ github.sha }}` (baked into the image as an env var,
   see 5.2), GHA cache.
4. **deploy** (`environment: production`, `packages: read`): Ruby 3.4, `gem install kamal -v 2.12.0`,
   `webfactory/ssh-agent` with `SSH_PRIVATE_KEY`, then `kamal deploy --skip-push --version "$GITHUB_SHA"`.
   Env: `SERVER_IP`, `KAMAL_REGISTRY_PASSWORD=${{ secrets.GITHUB_TOKEN }}`, `ATHENA_URL`, `ATHENA_TOKEN`.
5. **Health check**: up to 3 attempts 10 s apart, `https://lighthouse.muhib.me/status` must return 200.

Known gap, accepted as in roam (roam tried "deploy everything since the last successful deploy" and went back to
per-push detection): GitHub keeps one deploy running and one waiting, so a waiting deploy is cancelled by a newer push;
if the newer push is docs-only, the cancelled push's change never deploys. The README says so: run the deploy by hand
when a deploy was cancelled or failed.

GitHub secrets (on the `production` environment): `SERVER_IP`, `SSH_PRIVATE_KEY`, `ATHENA_URL`, `ATHENA_TOKEN`.
Host key handling as roam does it (roam let Kamal accept the host key itself, commit `cf0577f`).

## 4. Kamal (`config/deploy.yml`, `.kamal/secrets`)
- `service: lighthouse`, `image: ahmedsadman/lighthouse`, registry `ghcr.io` / `ahmedsadman` /
  `KAMAL_REGISTRY_PASSWORD`, `builder.arch: amd64`, `ssh.user: deploy`, host `<%= ENV.fetch("SERVER_IP") %>`.
- Roles:
  - `web`: `cmd` = today's compose command (`alembic upgrade head && exec uvicorn --factory
    lighthouse.api.app:app_from_env --host 0.0.0.0 --port 8000 --workers 1 --proxy-headers
    --forwarded-allow-ips='*'`). Migrations stay here; the worker already refuses to start runs while a migration is
    pending.
  - `worker`: `cmd: python -m lighthouse.worker` (also the image's default), `proxy: false`.
- `proxy` (web only): `host: lighthouse.muhib.me`, `ssl: true`, `app_port: 8000`, `healthcheck.path: /status`.
- `volumes: ["lighthouse-data:/app/data"]` for both roles (named Docker volume, created empty on first deploy; the
  image's `/app/data` is owned by uid 1000 so the volume inherits it).
- Labels: `dev.dozzle.group: lighthouse`, `dev.dozzle.name` per role (`lighthouse-web`, `lighthouse-worker`).
- `.kamal/secrets`: roam's pattern: `KAMAL_REGISTRY_PASSWORD=$KAMAL_REGISTRY_PASSWORD`, one `curl` to
  `$ATHENA_URL/api/secrets?format=json` with `ATHENA_TOKEN`, shell-escaped, then one `kamal secrets extract` line per
  variable. `env.secret` in `config/deploy.yml` lists the same names.
- Env in Athena (`lighthouse` project, `prod` environment): `OPENROUTER_API_KEY` (required). Everything else uses the
  app's defaults (`.env.example`). Overriding another setting later = add it in Athena, a line in `.kamal/secrets`,
  the name under `env.secret`, then redeploy. `DATABASE_URL` stays at its default (`/app/data/lighthouse.db`, the
  volume). The comment at the top of `.kamal/secrets` says this.

## 5. App changes
### 5.1 `GET /status`
Public, no auth, no session. Runs `SELECT 1` on the database: 200 `{"status": "ok"}`, or 503 `{"status":
"unavailable"}` when the database does not answer. Registered before the SPA catch-all (which currently serves
`index.html` for every non-`/api` path). Used by kamal-proxy and the deploy health check. The compose healthcheck
switches to it too (instead of expecting 401 from `/api/me`).

### 5.2 Restart a run stopped by a deploy
Today a deploy stops the worker, the worker forwards SIGTERM to the run process, the run is marked failed with
`error_summary` starting "worker stopped during run", and the next scheduled run comes 48 h after the stopped one
started.

New rule: **a run stopped by a deploy restarts; a run stopped for any other reason does not.** The worker cannot tell
why it got SIGTERM, so the release version tells them apart (owner's choice, 2027-01-01):
- The image carries its version: `ARG APP_VERSION` → `ENV APP_VERSION` in the Dockerfile (CI passes the commit SHA;
  local compose builds leave it empty).
- When the worker stops a run (SIGTERM forwarded, `stopped=True` today), the run records that it was stopped by a
  worker shutdown **and the version of the worker that stopped it**. Recorded explicitly (e.g. a migration adding a
  nullable `runs.stopped_by_version`, or a stop marker plus version; builder's choice), not matched against free
  text.
- In the scheduler (`decide`/`load_state`): when no run is running or queued, and the **latest run** (highest id) was
  stopped by a worker shutdown, and both its recorded version and the current worker's `APP_VERSION` are non-empty and
  **different**, start a new run right away with the same trigger (a scheduled run restarts as scheduled, so the 48 h
  interval counts from the restart). Once per stopped run: the new run becomes the latest.
- So a deploy restarts the run; a VPS reboot, `kamal app stop`/`boot` or a restart of the same release, and
  `make down`/`make restart` locally (empty version) leave it stopped: stopping the worker still halts a costly run.
  Crashes, out-of-memory kills and stale-heartbeat recoveries never restart.
- Classifications are stored per job, so a restarted run mostly re-fetches; it does not pay again for jobs already
  classified.

### 5.3 At most one run during the deploy overlap
During a deploy the old and the new worker containers may run at the same time for a while (builder: verify
Kamal 2.12's order for a role without proxy). The design must guarantee that two workers never start two runs: a
database-level guard (e.g. an atomic claim of the queued/scheduled run, or a partial unique index allowing one
`running` run) rather than relying on timing. With the guard, the sequence is: new worker sees a running run with a
fresh heartbeat → waits; old worker stops, marks the run stopped → new worker restarts it (5.2).
Kamal's stop timeout must exceed the worker's 8 s `STOP_GRACE_SECONDS` so the stopped run is recorded before the
container is killed (Kamal's default drain timeout is 30 s; confirm).

### 5.4 Client IP behind Cloudflare
Login/register rate limiting keys on `request.client.host`. With `ssl: true`, kamal-proxy does not forward incoming
`X-Forwarded-For` by default, so behind Cloudflare → kamal-proxy the app would see a Cloudflare edge address for every
visitor (one shared limit). Since the origin only accepts Cloudflare (Constraints), the rate limiter keys on
`CF-Connecting-IP` when present, else on `request.client.host` as today (local and compose setups). Tested.

## 6. Linter and formatter
- **ruff** in the dev dependency group; `[tool.ruff]` in `pyproject.toml` with `line-length = 120` (the code's current
  width) and `target-version = "py312"`; lint rules `E, F, I, B, UP` (builder may drop a rule whose fixes would be
  churn without value, and says so in the commit). `ruff format` is the formatter.
- **frontend TypeScript 7 → 6.0** (owner's choice, 2027-01-01): typescript-eslint supports TypeScript `>=4.8.4
  <6.1.0`, and the frontend is on 7.1 (the native port, which has no JS compiler API). Pin `typescript` to `~6.0`
  like roam; `npm run build` keeps `tsc --noEmit && vite build`. Fix any type errors the version change surfaces.
- **frontend**: `eslint` (flat config `frontend/eslint.config.js`: `@eslint/js` recommended, `typescript-eslint`
  recommended, `eslint-plugin-react-hooks` rules-of-hooks + exhaustive-deps (they work on Preact hooks by naming),
  `eslint-config-prettier` last) and `prettier` (`frontend/.prettierrc.json`: settings chosen to match the current
  code so the first pass is small; `.prettierignore` for `dist`). Scripts: `lint`, `lint:fix`, `format`,
  `format:check`. No `eslint-plugin-react-refresh` (React-only).
- Commit order: (1) add tools and config, (2) **one commit that only applies the formatters and auto-fixes**, (3)
  hand fixes for remaining lint findings. Every commit keeps the tests green.
- Makefile: `lint` (ruff check + eslint), `format` (ruff format + ruff check --fix + prettier --write + eslint --fix),
  `check` (lint, format checks, tests, frontend build). `test` stays.

## 7. Docs
README gets a **Deployment** section like roam's: what deploys when, manual dispatch, changing env (Athena, then run
deploy by hand), running Kamal locally (`SERVER_IP`, `KAMAL_REGISTRY_PASSWORD`, `ATHENA_URL`, `ATHENA_TOKEN`; logs,
rollback), first-time setup, and creating the admin (`kamal app exec -i --roles web 'python -m lighthouse.cli
create-admin <email>'`). Migrations note: old and new web briefly share the database; a destructive migration ships in
two deploys.

## First-time setup (owner, outside the code)
1. DNS: `lighthouse.muhib.me` → the VPS in Cloudflare (proxied, SSL Full (strict)).
2. Athena: project `lighthouse`, environment `prod`, `OPENROUTER_API_KEY`; a read-only token for it.
3. GitHub: `production` environment with `SERVER_IP`, `SSH_PRIVATE_KEY`, `ATHENA_URL`, `ATHENA_TOKEN`.
4. Merge; the first deploy runs. Then create the admin with `kamal app exec` (README).

## Left to the builder
Exact action versions and step names; the stopped-run marker's form; the run guard's mechanism; prettier settings
that match the code; which ruff rules survive; the README wording.
