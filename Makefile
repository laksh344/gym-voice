SHELL := /bin/sh
.DEFAULT_GOAL := help
UV ?= uv
RUN = $(UV) run --locked --all-packages

.PHONY: help backend-setup backend-test backend-typecheck lint lint-python lint-swift format hooks-install hooks-check licence-check db-migrate db-test-migrations eval-smoke ios-test

help: ## List every public target.
	@awk 'BEGIN { FS = ":.*## " } /^[a-z][a-z-]*:.*## / { printf "%-22s %s\n", $$1, $$2 }' $(MAKEFILE_LIST)

backend-setup: ## Install the locked Python 3.13 workspace with uv.
	$(UV) sync --locked --all-packages

backend-test: ## Run scaffold tests (DB/RLS/product tests are not implemented).
	$(RUN) pytest backend/tests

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

db-migrate: ## Unavailable: migration 0001 is not implemented.
	@printf '%s\n' 'ERROR: db-migrate is not implemented: Alembic and migration 0001 are required. See docs/DEVELOPMENT.md.' >&2; exit 2

db-test-migrations: ## Unavailable: migration, constraint and RLS tests are not implemented.
	@printf '%s\n' 'ERROR: db-test-migrations is not implemented: disposable DB and constraint/RLS tests are required. See docs/DEVELOPMENT.md.' >&2; exit 2

eval-smoke: ## Unavailable: EVALUATION 7.1 agent smoke runner is not implemented.
	@printf '%s\n' 'ERROR: eval-smoke is not implemented: agent runtime and scenario runner are required. See docs/DEVELOPMENT.md.' >&2; exit 2

ios-test: ## Unavailable: Xcode workspace and simulator test scheme are not implemented.
	@printf '%s\n' 'ERROR: ios-test is not implemented: a Mac, Xcode workspace and simulator test scheme are required. See docs/DEVELOPMENT.md.' >&2; exit 2
