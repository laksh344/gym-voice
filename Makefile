SHELL := /bin/sh
.DEFAULT_GOAL := help
UV ?= uv
RUN = $(UV) run --locked --all-packages

ALEMBIC = $(RUN) alembic -c backend/alembic.ini
# Database settings are deliberately not set here. docker compose and the Python
# processes both read FORMA_DB_* from .env (shell values win), so they always agree.

.PHONY: help backend-setup backend-run backend-test backend-typecheck lint lint-python lint-swift format hooks-install hooks-check licence-check schema-sql db-up db-down db-reset db-migrate db-roles db-notices db-test-migrations eval-smoke ios-test

help: ## List every public target.
	@awk 'BEGIN { FS = ":.*## " } /^[a-z][a-z-]*:.*## / { printf "%-22s %s\n", $$1, $$2 }' $(MAKEFILE_LIST)

backend-setup: ## Install the locked Python 3.13 workspace with uv.
	$(UV) sync --locked --all-packages

backend-run: ## Run the API locally with reload (needs make db-up for /health/ready).
	$(RUN) uvicorn app.main:create_app --factory --reload --app-dir backend

backend-test: ## Run unit and tooling tests; no database needed.
	$(RUN) pytest backend/tests -m "not integration"

backend-typecheck: ## Run strict Pyright over backend/app.
	$(RUN) pyright --project backend/pyproject.toml

lint: lint-python lint-swift ## Check Python and any present Swift source without edits.

lint-python: ## Check Python lint and formatting.
	$(RUN) ruff check .
	$(RUN) ruff format --check .

lint-swift: ## Check Swift on macOS; report when source is absent.
	@sh scripts/swift.sh lint

format: ## Apply Python and any present Swift formatting.
	$(RUN) ruff format .
	@sh scripts/swift.sh format

hooks-install: ## Install the pinned pre-commit hooks into this checkout.
	$(RUN) pre-commit install

hooks-check: ## Run pre-commit against every tracked file.
	$(RUN) pre-commit run --all-files --show-diff-on-failure

licence-check: ## Check Python dependency licences and block asset imports.
	$(RUN) python scripts/check_licences.py

schema-sql: ## Regenerate migration SQL files from docs/DATABASE_SCHEMA.md.
	$(RUN) python scripts/extract_schema_sql.py

db-up: ## Start local Postgres 17 + pgvector in Docker and wait until healthy.
	docker compose up -d --wait

db-down: ## Stop local Postgres; data volume is kept.
	docker compose down

db-reset: ## Destroy the local Postgres volume and start fresh.
	docker compose down -v
	docker compose up -d --wait

db-migrate: ## Apply Alembic migrations as the owner account (FORMA_DB_USER).
	$(ALEMBIC) upgrade head

db-roles: ## Provision the API login role (forma_api, NOINHERIT); run after db-migrate.
	$(RUN) python scripts/provision_roles.py

db-notices: ## Publish consent notice versions (owner; immutable once published); run after db-migrate.
	$(RUN) python -m app.consent.publish

db-test-migrations: ## Schema drift check, then migration, RLS, privilege and auth API tests on a throwaway DB.
	$(RUN) python scripts/extract_schema_sql.py --check
	$(RUN) pytest backend/tests -m integration

eval-smoke: ## Unavailable: EVALUATION 7.1 agent smoke runner is not implemented.
	@printf '%s\n' 'ERROR: eval-smoke is not implemented: agent runtime and scenario runner are required. See docs/DEVELOPMENT.md.' >&2; exit 2

ios-test: ## Unavailable: Xcode workspace and simulator test scheme are not implemented.
	@printf '%s\n' 'ERROR: ios-test is not implemented: a Mac, Xcode workspace and simulator test scheme are required. See docs/DEVELOPMENT.md.' >&2; exit 2
