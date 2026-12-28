# Lighthouse

Lighthouse is a self-hosted job finder for relocation and remote roles. A scheduled worker pulls postings from public sources (ATS job boards, Himalayas, Arbeitnow, We Work Remotely, Hacker News "Who is hiring"), matches them against each user's target titles, filters by location and eligibility, classifies the remaining postings with an LLM (via OpenRouter), and shows the results in a small web UI.

It runs as two processes from one codebase: `web` (FastAPI API, auth, admin, and the built Preact frontend) and `worker` (the run loop). They share a SQLite database on a volume.

## Quick start (Docker)

```sh
cp .env.example .env
```

Edit `.env` and set the two required variables:

- `OPENROUTER_API_KEY`: your OpenRouter key.
- `SECRET_KEY`: a long random string, for example `openssl rand -hex 32`.

Then:

```sh
docker compose up -d --build
docker compose exec web python -m lighthouse.cli create-admin you@example.com
docker compose exec web python -m lighthouse.cli import-ats \
  https://raw.githubusercontent.com/storesignalhq/ats-job-boards/main/boards.csv
```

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
```

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `OPENROUTER_API_KEY` | — (required) | Key for all LLM calls |
| `OPENROUTER_MODEL` | recommended model | Model for classification and title variants |
| `POLL_INTERVAL_HOURS` | 48 | Time between scheduled runs |
| `SESSION_IDLE_MINUTES` | 30 | Session expiry after last activity |
| `SECRET_KEY` | — (required) | Session/cookie signing |
| `DATABASE_URL` | `sqlite+aiosqlite:///data/lighthouse.db` | Database location (relative to the working directory; `/app/data/lighthouse.db` in Docker) |
| `HIMALAYAS_API_KEY` | empty | Optional; raises Himalayas rate limits |
| `RETENTION_DAYS` | 90 | Purge age |
| `LOOKBACK_DAYS` | 60 | Max posting age accepted at fetch time |

`BIND_ADDR` (Docker only, default `127.0.0.1`) controls which host address the web port is published on. The Docker image also sets `LIGHTHOUSE_ALEMBIC_INI` and `LIGHTHOUSE_FRONTEND_DIST`; you should not need to change them.

## OpenRouter spending limit

Set a spending limit on the API key in the OpenRouter dashboard. Lighthouse only calls OpenRouter from the worker, and when the limit is hit it stops classifying and marks the run as partial instead of failing; the remaining postings are picked up by a later run.

## Reverse proxy and HTTPS

Lighthouse does not terminate TLS. Put it behind your own reverse proxy (Caddy, nginx, Traefik, ...) that proxies to port 8000 and sets `X-Forwarded-Proto`. The web process runs uvicorn with `--proxy-headers --forwarded-allow-ips='*'`, so the session cookie is marked `Secure` when the original request was HTTPS. Because it trusts forwarded headers from any address, port 8000 must not be reachable directly from untrusted networks. Compose therefore publishes it on `127.0.0.1` by default, which is right for a reverse proxy on the same host. Set `BIND_ADDR=0.0.0.0` in `.env` only if you understand that trust (for example the proxy runs on another machine and a firewall limits who can reach the port).

## Local development

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), Node.js with npm.

```sh
cp .env.example .env   # set OPENROUTER_API_KEY and SECRET_KEY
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

## Data sources and attribution

- Himalayas: job data is provided by [Himalayas](https://himalayas.app) and attributed to it. Its terms forbid redistribution to other job boards; fine for private use, revisit before making an instance public.
- ATS board list: the [ats-job-boards](https://github.com/storesignalhq/ats-job-boards) dataset, licensed CC BY 4.0.
- Arbeitnow: free for personal use; Arbeitnow asks for payment for commercial use.
- Greenhouse, Lever, Ashby, We Work Remotely and Hacker News are read from their public feeds or APIs.
