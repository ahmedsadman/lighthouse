# Lighthouse

Lighthouse is a self-hosted job finder for relocation and remote roles. A scheduled worker pulls postings from public sources (ATS job boards, Himalayas, Arbeitnow, We Work Remotely, Hacker News "Who is hiring"), matches them against each user's target titles, filters by location and eligibility, classifies the remaining postings with an LLM (via OpenRouter), and shows the results in a small web UI.

It runs as two processes from one codebase: `web` (FastAPI API, auth, admin, and the built Preact frontend) and `worker` (the run loop). They share a SQLite database on a volume.

The worker starts each run in a fresh child process and waits for it, so all of a run's memory goes back to the system when the run ends and the idle worker stays small (about 70 MB). If the run process dies (for example killed by the kernel when the machine runs out of memory), the run is marked failed with the exit code or signal in Admin → Runs. Stopping the worker (`docker compose stop`, Ctrl-C) stops the current run too; it is marked failed and the next run starts on schedule. In production, a deploy that stops a run restarts it (see [Deployment](#deployment)).

## Quick start (Docker)

This is the local setup. Production is deployed with Kamal (see [Deployment](#deployment)).

```sh
cp .env.example .env
```

Edit `.env` and set the one required variable:

- `OPENROUTER_API_KEY`: your OpenRouter key.

Then:

```sh
docker compose up -d --build
docker compose exec web python -m lighthouse.cli create-admin you@example.com
```

Shortcuts for the common commands are in the `Makefile`: `make dev` builds and starts the containers, `make logs`, `make down`, `make backup`, `make create-admin EMAIL=...`; run `make` to list them all.

The UI is at <http://localhost:8000> (the port is published on 127.0.0.1 only by default; see below). `web` applies database migrations on start; `worker` refuses to run until the database is at the latest migration.

The database lives in the named Docker volume `lighthouse-data` (mounted at `/app/data` in both containers), which survives `docker compose down`; `docker compose down -v` deletes it. To back it up, take a consistent SQLite snapshot:

```sh
docker compose exec web python -c "import sqlite3; s = sqlite3.connect('/app/data/lighthouse.db'); d = sqlite3.connect('/app/data/backup.db'); s.backup(d)"
docker compose cp web:/app/data/backup.db ./backup.db
docker compose exec web rm /app/data/backup.db
```

Other admin commands:

```sh
docker compose exec web python -m lighthouse.cli reset-password you@example.com
docker compose exec web python -m lighthouse.cli add-board greenhouse some-company-slug
# optional: the company-board list is imported automatically; this forces a refresh now (file path or URL)
docker compose exec web python -m lighthouse.cli import-ats \
  https://raw.githubusercontent.com/storesignalhq/ats-job-boards/main/boards.csv
```

## Company boards

Greenhouse, Ashby and Lever only publish per-company boards, so Lighthouse keeps a list of company slugs and fetches each active one every run. The list fills itself:

- **Dataset.** At the start of a run the worker downloads `ATS_DATASET_URL` (the open [ats-job-boards](https://github.com/storesignalhq/ats-job-boards) dataset by default) when the list has no dataset boards yet or the last check is older than `ATS_DATASET_REFRESH_DAYS`. Only new boards are added: nothing is deleted, boards you added or that were discovered are left alone, and a board switched off for being dead is never switched back on. A failed download never fails the run; it is shown in the run's details and the current list is kept. `import-ats` forces a refresh; an empty `ATS_DATASET_URL` turns the download off.
- **Discovery.** Postings from the other sources (Himalayas, Arbeitnow, We Work Remotely, Hacker News) are scanned for Greenhouse, Ashby and Lever board links in their URL and text. Unknown boards are added as `discovered` and fetched from the next run on, so the list keeps growing with companies that are actually hiring for your users' roles.
- **Manual.** `add-board` adds a board yourself.

A board that answers 404/410 three runs in a row is switched off, whatever its origin.

Boards are fetched one at a time by default (`FETCH_CONCURRENCY=1`): each board's jobs are stored before the next board is requested, so the worker's memory stays flat however long the list grows. Requests to the same host are paced, and an HTTP 429 (or 503) is retried a few times after the server's `Retry-After` or an increasing backoff, slowing that host down for the rest of the run. A full pass over ~9,000 boards at concurrency 1 takes roughly 1–2+ hours, which is fine for the default 48-hour run interval. Raise `FETCH_CONCURRENCY` only on a machine with memory to spare; boards still rate-limited after the retries are counted as "rate-limited" in Admin → Runs.

The dataset makes no promise of future updates (its snapshot says "Verified on 2026-12-05"). Admin → Runs shows a "Company boards" card with the active count, how many were discovered and when the dataset last changed, with an amber note when it has not changed for more than 90 days. Discovery keeps working either way.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `OPENROUTER_API_KEY` | — (required) | Key for all LLM calls |
| `OPENROUTER_MODEL` | `deepseek/deepseek-v4.1-flash-1214` | Model for classification and title variants |
| `OPENROUTER_REASONING` | `off` | `off` disables the model's hidden thinking (billed as output); `default` leaves it to the model; `minimal`, `low`, `medium`, `high` request an effort level |
| `OPENROUTER_PROVIDER_SORT` | `price` | OpenRouter provider routing: `price` (cheapest first), `throughput`, `latency`, or empty for OpenRouter's default balancing. Only providers that support strict JSON output are used |
| `POLL_INTERVAL_HOURS` | 48 | Time between scheduled runs |
| `SESSION_IDLE_MINUTES` | 30 | Session expiry after last activity |
| `SECRET_KEY` | empty | Reserved; currently unused (sessions are opaque random tokens stored hashed in the database) |
| `DATABASE_URL` | `sqlite+aiosqlite:///data/lighthouse.db` | Database location (relative to the working directory; `/app/data/lighthouse.db` in Docker) |
| `HIMALAYAS_API_KEY` | empty | Optional; raises Himalayas rate limits |
| `RETENTION_DAYS` | 90 | Purge age |
| `LOOKBACK_DAYS` | 60 | Max posting age accepted at fetch time |
| `ATS_DATASET_URL` | `https://raw.githubusercontent.com/storesignalhq/ats-job-boards/main/boards.csv` | Company-board dataset downloaded by the worker; empty disables it (see Company boards) |
| `ATS_DATASET_REFRESH_DAYS` | 30 | Days between dataset checks |
| `TRUST_CF_CONNECTING_IP` | `false` | Rate-limit logins by `CF-Connecting-IP`; only behind Cloudflare with the origin locked to it (see Reverse proxy and HTTPS) |
| `FETCH_CONCURRENCY` | 1 | Company boards fetched at the same time. 1 fetches one board at a time and keeps the worker's memory lowest (see Company boards) |

`BIND_ADDR` (Docker only, default `127.0.0.1`) controls which host address the web port is published on. The Docker image also sets `LIGHTHOUSE_ALEMBIC_INI` and `LIGHTHOUSE_FRONTEND_DIST`; you should not need to change them.

## OpenRouter spending limit

Set a spending limit on the API key in the OpenRouter dashboard. Lighthouse only calls OpenRouter from the worker, and when the limit is hit it stops classifying and marks the run as partial instead of failing; the remaining postings are picked up by a later run.

## Model benchmark

The default setup was chosen by running `scripts/benchmark_models.py` on 43 hand-labelled real postings (`tests/fixtures/benchmark/postings.jsonl`). Accuracy is the share of postings answered exactly right (work authorization is a set match on scope/value/kind; a failed call counts as wrong).

Final comparison (2026-12-29, cost as billed by OpenRouter):

| setup | reloc | visa | mode | scope | auth | reasoning tok/job | $ per 1,000 jobs |
|---|---|---|---|---|---|---|---|
| **deepseek/deepseek-v4.1-flash-1214, reasoning off, provider sort price** | 97.7% | 100.0% | 100.0% | 97.7% | 97.7% | 0 | 0.026 |
| deepseek/deepseek-v4.1-flash-1214, effort minimal (not honoured), provider sort price | 100.0% | 100.0% | 100.0% | 97.7% | 95.3% | 605 | 0.062 |
| openai/gpt-6-luna, effort minimal, OpenAI flex tier | 100.0% | 100.0% | 100.0% | 97.7% | 95.3% | 91 | 0.143 |

Why the settings matter more than the list price: DeepSeek V4.1 Flash is served by about 70 OpenRouter providers at very different prices, and OpenRouter's default routing spreads calls over pricier ones; with its thinking on, it also writes ~600 billed reasoning tokens per job. With default routing and reasoning, the same model cost $0.30 per 1,000 jobs. The cheapest providers often run quantized builds and prices can change, so re-run the benchmark if accuracy or cost drifts. Each run's admin details show the calls, reasoning tokens and providers used.

The first benchmark (2026-12-28, default routing and reasoning) compared six models; `openai/gpt-6-luna` and `anthropic/claude-haiku-5.5` were the most accurate, at about $0.33 and $0.57 per 1,000 jobs.

To re-run (this spends real money and asks for confirmation first; `--reasoning` and `--provider-sort` default to the settings above):

```
OPENROUTER_API_KEY=... uv run python scripts/benchmark_models.py --models deepseek/deepseek-v4.1-flash-1214 openai/gpt-6-luna
```

## Deployment

Production runs at **https://lighthouse.muhib.me** on a VPS, deployed with [Kamal](https://kamal-deploy.org) from the image in GHCR (`ghcr.io/ahmedsadman/lighthouse`). One image, two Kamal roles on the same host (`config/deploy.yml`): `web` (`bin/web`, behind kamal-proxy with TLS) and `worker` (`python -m lighthouse.worker`, no HTTP). Both share the `lighthouse-data` volume at `/app/data`.

**Pull requests** run the checks for the parts they touch (`.github/workflows/ci.yml`): ruff and pytest for the backend, prettier, eslint, vitest and the build for the frontend. Run the same thing locally with `make check`.

**Every push to `main` that touches the app deploys it** (`.github/workflows/deploy.yml`):

1. It works out what the push changed. `src/**`, `tests/**`, `migrations/**`, `pyproject.toml`, `uv.lock`, `alembic.ini`, `bin/**`, `frontend/**`, `Dockerfile`, `.dockerignore`, `config/deploy.yml`, `.kamal/**` or `.github/workflows/**` deploy. Anything else (`docs/`, `*.md`, `Makefile`) deploys nothing.
2. It runs the same checks as pull requests (`checks.yml`) for the changed parts.
3. It builds one `linux/amd64` image and pushes it to GHCR tagged `latest` and the commit SHA, with the `service` label Kamal requires. The SHA is also baked in as `APP_VERSION`.
4. It runs `kamal deploy --skip-push --version <sha>`: Kamal fetches the app's env from Athena (see [Production env](#production-env)), pulls the image on the VPS, starts the new containers, waits for the web health check (`/status`), switches traffic and stops the old ones. Nothing is built on the VPS.
5. It checks that `https://lighthouse.muhib.me/status` answers 200 and fails the run otherwise.

To deploy by hand: Actions → **deploy** → Run workflow. A manual run always deploys.

Deploys run one at a time, and GitHub keeps only one waiting: when pushes pile up, a waiting deploy is cancelled. If the newer push is docs-only, the cancelled push's change is not deployed by it. After a cancelled or failed deploy, run the workflow by hand.

**A deploy restarts the run it interrupted.** The worker stops the current run when it is stopped and records its own `APP_VERSION` on the run. The next worker restarts that run if its version differs, which means the run was stopped by a deploy. A plain stop, a reboot, a restart of the same release or a local unversioned worker does not restart it: the run is marked failed and the next one starts on schedule.

**Changing the env:** change the value in Athena, then run the deploy workflow by hand. Kamal fetches the env on each deploy.

**Re-running a deploy on the same commit** (a manual run after an env change, or re-running a failed deploy) restarts the containers with the same release version, so a run in progress is stopped and NOT restarted: check Admin → Runs and press Run now.

**Migrations run inside kamal-proxy's deploy health-check window** (`deploy_timeout`, 30 s by default). A slow migration needs `proxy.deploy_timeout` raised in `config/deploy.yml`.

**Concurrent deploys:** this repo and Roam both log the VPS in to GHCR with a job token, so two simultaneous deploys can make an image pull fail with "denied". Re-run the deploy.

**During a deploy, the old and new web briefly share the database:** the new one runs its migrations, then the old one keeps serving on the migrated schema for a few seconds. Additive migrations are fine; one that drops or renames a column must ship in two deploys (stop using it, then remove it).

**Running Kamal yourself** (logs, rollback): install Kamal 2.12.0 and set `SERVER_IP`, `KAMAL_REGISTRY_PASSWORD` (a GitHub token with `read:packages`), `ATHENA_URL` and `ATHENA_TOKEN` in your shell. Then, for example:

```sh
kamal app logs -r web
kamal app logs -r worker
kamal rollback <older sha>       # Kamal keeps the last few containers
```

Your SSH key must be accepted by the `deploy` user, and `curl` and `ruby` must be installed (`.kamal/secrets` uses them). A rollback only works back to a release with the same migrations: an older release fails to start against a newer schema. The next deploy moves it forward again.

### Production env

The app's variables live in Athena (project `lighthouse`, environment `prod`). On each deploy `.kamal/secrets` fetches them once (`ATHENA_URL`, `ATHENA_TOKEN`) and Kamal gives the app the names listed under `env.secret` in `config/deploy.yml`; extra keys in Athena are ignored. Today that is only `OPENROUTER_API_KEY`; every other setting uses the defaults from [Environment variables](#environment-variables). Don't set `DATABASE_URL`: the image's default is the right one.

A new variable goes in three places: Athena, a line in `.kamal/secrets`, and the `env.secret` list in `config/deploy.yml`. Then redeploy.

### First-time setup

1. Point DNS for `lighthouse.muhib.me` at the VPS (Cloudflare, proxied, SSL mode Full (strict)).
2. In Athena, create the project `lighthouse` with environment `prod`, add `OPENROUTER_API_KEY`, and create a read-only token for it.
3. In the GitHub repository, create the `production` environment with the secrets `SERVER_IP` (the VPS address, e.g. `203.0.113.10`), `SSH_PRIVATE_KEY` (a key the `deploy` user accepts), `ATHENA_URL` (no trailing slash) and `ATHENA_TOKEN` (the token from step 2). Pulling from GHCR uses the workflow's own token.
4. Merge to `main`; the first deploy runs (or run the deploy workflow by hand).
5. Create the admin:

```sh
kamal app exec -i --roles web 'python -m lighthouse.cli create-admin <email>'
```

## Reverse proxy and HTTPS

Lighthouse does not terminate TLS. Put it behind your own reverse proxy (Caddy, nginx, Traefik, ...) that proxies to port 8000 and sets `X-Forwarded-Proto`. The web process runs uvicorn with `--proxy-headers --forwarded-allow-ips='*'`, so the session cookie is marked `Secure` when the original request was HTTPS. Because it trusts forwarded headers from any address, port 8000 must not be reachable directly from untrusted networks. Compose therefore publishes it on `127.0.0.1` by default, which is right for a reverse proxy on the same host. The login rate limit keys on the peer address; set `TRUST_CF_CONNECTING_IP=true` only when the app runs behind Cloudflare and the origin accepts traffic from Cloudflare only (production does), and it keys on `CF-Connecting-IP` instead. Set `BIND_ADDR=0.0.0.0` in `.env` only if you understand that trust (for example the proxy runs on another machine and a firewall limits who can reach the port).

## Local development

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), Node.js with npm.

```sh
cp .env.example .env   # set OPENROUTER_API_KEY
uv sync
DATABASE_URL=sqlite+aiosqlite:///data/lighthouse.db uv run alembic upgrade head
uv run uvicorn --factory lighthouse.api.app:app_from_env --reload   # API on :8000
uv run python -m lighthouse.worker                                   # worker, in another terminal
```

Note that Alembic reads `DATABASE_URL` from the process environment only, not from `.env`.

Frontend dev server (proxies `/api` to `localhost:8000`):

```sh
cd frontend
npm ci
npm run dev
```

Tests:

```sh
uv run pytest
cd frontend && npm test
```

Or use the `Makefile`: `make test` runs both test suites, `make lint` runs ruff and eslint, `make format` formats and auto-fixes both code bases, and `make check` runs everything CI runs (lint, format check, tests, frontend build).

## Data sources and attribution

- Himalayas: job data is provided by [Himalayas](https://himalayas.app) and attributed to it. Its terms forbid redistribution to other job boards; fine for private use, revisit before making an instance public.
- ATS board list: the [ats-job-boards](https://github.com/storesignalhq/ats-job-boards) dataset, licensed CC BY 4.0.
- Arbeitnow: free for personal use; Arbeitnow asks for payment for commercial use.
- Greenhouse, Lever, Ashby, We Work Remotely and Hacker News are read from their public feeds or APIs.
- City names: GeoNames, CC BY 4.0, https://www.geonames.org/ (`cities15000`, cities with at least 15,000 people).
  The committed `src/lighthouse/matching/data/cities.tsv.gz` is generated from it; to regenerate (the output is
  deterministic), download and unzip `https://download.geonames.org/export/dump/cities15000.zip` into an empty
  directory and run `uv run python -I scripts/build_cities.py path/to/cities15000.txt`, or let the script fetch it
  with `uv run python -I scripts/build_cities.py --download`. Name rules, the deny list and the major-city rule
  (population at least 500,000 or a national capital) are in the script.
