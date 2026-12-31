.DEFAULT_GOAL := help
.PHONY: help dev up down restart ps logs logs-web logs-worker shell create-admin reset-password backup test

COMPOSE := docker compose
CLI := $(COMPOSE) exec web python -m lighthouse.cli

help: ## List the commands
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "} {printf "  make %-16s %s\n", $$1, $$2}'

dev: ## Build the images and start web + worker in the background (UI on http://localhost:8000)
	$(COMPOSE) up -d --build

up: ## Start the containers without rebuilding
	$(COMPOSE) up -d

down: ## Stop and remove the containers (the database volume is kept)
	$(COMPOSE) down

restart: ## Restart web and worker
	$(COMPOSE) restart

ps: ## Show container status
	$(COMPOSE) ps

logs: ## Follow the logs of both containers
	$(COMPOSE) logs -f --tail=100

logs-web: ## Follow the web logs
	$(COMPOSE) logs -f --tail=100 web

logs-worker: ## Follow the worker logs
	$(COMPOSE) logs -f --tail=100 worker

shell: ## Open a shell in the web container
	$(COMPOSE) exec web sh

create-admin: ## Create an admin account: make create-admin EMAIL=you@example.com
	@test -n "$(EMAIL)" || { echo "usage: make create-admin EMAIL=you@example.com"; exit 2; }
	$(CLI) create-admin $(EMAIL)

reset-password: ## Reset a password: make reset-password EMAIL=you@example.com
	@test -n "$(EMAIL)" || { echo "usage: make reset-password EMAIL=you@example.com"; exit 2; }
	$(CLI) reset-password $(EMAIL)

backup: ## Save a consistent database snapshot to ./backups/
	@mkdir -p backups
	$(COMPOSE) exec -T web python -c "import sqlite3; s = sqlite3.connect('/app/data/lighthouse.db'); d = sqlite3.connect('/app/data/backup.db'); s.backup(d); d.close()"
	$(COMPOSE) cp web:/app/data/backup.db backups/lighthouse-$$(date +%Y%m%d-%H%M%S).db
	$(COMPOSE) exec -T web rm /app/data/backup.db
	@ls -1t backups | head -1

test: ## Run the backend and frontend tests
	uv run pytest -q
	cd frontend && npm test
