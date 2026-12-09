# Development

## Scope and command status

This covers the M1 repository scaffold plus the backend skeleton (ROADMAP section 3),
not the complete foundation milestone. Python 3.13 and Swift 6 are prescribed by AGENTS.md.
The backend has a FastAPI app with health endpoints, settings, PII-safe JSON logging
and problem+json errors, plus Alembic migration 0001 (the full DATABASE_SCHEMA.md).
No auth, consent, agent, engine, tool or provider integration is implemented.
The Swift folders contain only Git placeholders.

| Command | Current behavior |
| --- | --- |
| `make help` | List every public Make target and its purpose. |
| `make backend-setup` | `uv sync --locked --all-packages`; install the backend and development tools. |
| `make backend-run` | Run the API with reload on port 8000 (`/health`, `/health/ready`, `/docs`). |
| `make backend-test` | Unit and tooling tests; no database needed (`-m "not integration"`). |
| `make backend-typecheck` | Strict Pyright over `backend/app`. |
| `make lint` | Python checks plus Swift lint if Swift source is present. |
| `make lint-python` | Ruff lint and format checks, without edits. |
| `make lint-swift` | Report no Swift source; once present, require macOS and both Swift tools. |
| `make format` | Apply Ruff formatting and, when present, Swift formatting. |
| `make hooks-install` | Install Git pre-commit hooks in this checkout. |
| `make hooks-check` | Run pinned hooks against all tracked files. |
| `make licence-check` | Check Python dependency licences, explicit source notices and asset imports. |
| `make db-up` / `make db-down` | Start (and wait for healthy) / stop local Postgres 17 + pgvector in Docker. |
| `make db-reset` | Delete the local database volume and start a fresh one. |
| `make schema-sql` | Regenerate `backend/migrations/sql/0001_initial.sql` from DATABASE_SCHEMA.md. |
| `make db-migrate` | `alembic upgrade head` against `FORMA_DATABASE_URL`. |
| `make db-test-migrations` | Schema drift check, then migration and the 13 schema behaviour tests on a throwaway DB. |
| `make eval-smoke` | Fail: agent scenario runner is not implemented. |
| `make ios-test` | Fail: Xcode workspace and simulator test scheme are not implemented. |

Placeholder commands write the reason to stderr and exit nonzero. No `|| true`,
empty tests or dummy assertions are used to turn missing functionality green.

## WSL2 Ubuntu backend setup

Windows is the host, not a supported backend runtime. Keep a space-free archive
or source checkout at `C:\dev\forma-platform`. Use a Linux filesystem clone at
`~/dev/forma-platform` for day-to-day WSL development and its `.venv`.
Never share a Python virtual environment between Windows, Linux and macOS.

In PowerShell, install Ubuntu if needed, then complete its first-run account setup:

```powershell
wsl --install -d Ubuntu
wsl --list --verbose
```

The distribution must show version 2. In Ubuntu, install prerequisites:

```sh
sudo apt-get update
sudo apt-get install -y git make curl ca-certificates
curl -LsSf https://astral.sh/uv/0.11.4/install.sh | sh
. "$HOME/.local/bin/env"
mkdir -p ~/dev
git clone https://github.com/laksh344/gym-voice.git ~/dev/forma-platform
cd ~/dev/forma-platform
make backend-setup
make hooks-install
make lint
make backend-typecheck
make backend-test
make licence-check
make hooks-check
```

uv installs the required Python interpreter. `uv.lock` at the repository root is
the only dependency lockfile. Both local setup and CI use `--locked`, so stale
dependency declarations fail instead of silently rewriting the lock.
To intentionally update dependencies, edit pyproject.toml, run `uv lock`, review
the lock diff and licence inventory, and rerun the checks before committing.
Keep `.uv-version`, the workspace uv constraint, build backend and CI aligned.

For a local clone before pushing, use `/mnt/c/dev/forma-platform` as the clone
source. Set its `origin` to the GitHub URL before pushing; never store credentials
in a remote URL or configuration committed to Git.

## Local database (Docker)

Postgres runs in Docker, so no `sudo` or system packages are needed in WSL.
Install Docker Desktop on Windows and enable Settings → Resources → WSL Integration
for Ubuntu. Then, in the WSL checkout:

```sh
cp .env.example .env     # optional; defaults match docker-compose.yml
make db-up               # pgvector/pgvector:pg17, pinned by digest, on 127.0.0.1:5432
make db-migrate          # apply migration 0001
make db-test-migrations  # drift check + migration + 13 behaviour tests
make backend-run         # http://127.0.0.1:8000/health/ready
```

Credentials in `docker-compose.yml` and `.env.example` are throwaway local defaults.
Database settings have one source: `FORMA_DB_HOST/PORT/USER/PASSWORD/NAME`, read by
both `docker compose` and the backend (app, Alembic, tests) from `.env`, with values
exported in your shell taking precedence. The Makefile sets none of them. To move off
port 5432, set only `FORMA_DB_PORT` in `.env`. `FORMA_DATABASE_URL` and
`FORMA_TEST_ADMIN_URL` are optional full-URL overrides, used by CI.

Migration 0001 is generated, never hand-edited: DATABASE_SCHEMA.md's `sql` blocks,
concatenated in order, are written to `backend/migrations/sql/0001_initial.sql` by
`make schema-sql`. A test fails if the two differ. Schema changes after 0001 are new
Alembic revisions (expand → migrate → contract, AGENTS.md section 5).

Downgrading 0001 drops only the tables and functions it created (parsed from its SQL),
without `CASCADE`. If an unrelated object depends on one of them, the downgrade fails
and rolls back rather than deleting it. Extensions and the cluster-wide `forma_app`
role are kept because they may predate the migration.

Integration tests create a database named `forma_test_<random>` on the server from
`FORMA_TEST_ADMIN_URL` (or the `FORMA_DB_*` settings), migrate it, and drop it at the end. Each test runs in a
rolled-back transaction as role `forma_app` with `app.user_id` set, as the API will.
They fail, rather than skip, when the database is not reachable.

`forma_app` is `NOLOGIN` (DATABASE_SCHEMA section 9). Tests connect as the database
owner and `SET LOCAL ROLE forma_app`. A login role for the deployed API, granted
membership in `forma_app` and never `BYPASSRLS`, is part of the auth milestone.

## VS Code and Claude Code

Install VS Code on Windows and the Microsoft WSL extension. From Ubuntu, in the
Linux checkout, run `code .`. Confirm the window says **WSL: Ubuntu** and its
terminal runs Linux before starting work. Install/use the Claude Code extension
in that WSL window, or run `claude` there if the Linux CLI is installed. Complete
any interactive account sign-in yourself. Windows CLI installations do not stand
in for Linux installations. No provider credentials are needed for this scaffold.

## macOS / iOS later

When a Mac is available, install Xcode and its command-line tools, choose an
iPhone simulator and record compatible SwiftFormat/SwiftLint versions. The first
Swift package change must add a macOS CI job, Swift 6 concurrency checks and a
real test scheme before merging. Keep `.swiftformat` and `.swiftlint.yml` now;
do not invent a workspace or tests solely to make an iOS check appear green.
The deployment target is iOS 26.0 (D-008 approved D-004, ADR-001).

## CI and hooks

The workflow runs on Ubuntu for PRs and pushes to main. Its job, "Linux scaffold
checks", is the required status check on `main`; rename it only together with the
branch protection rule. It runs locked setup, lint, strict type checking, unit tests,
migration 0001 and the integration tests against a `pgvector/pgvector:pg17` service
container (same digest as docker-compose.yml), hooks and licence checks.
GitHub Actions and upstream hooks are pinned to commits. Local hooks use the
same locked Ruff and Make commands. Source formatting may modify files at commit
time; inspect and stage those edits before retrying the commit.

CI does not run LLM evaluations or iOS tests; its summary states that explicitly. No deployments or TestFlight uploads occur.
Full TRD section 10 SAST and vulnerability auditing remain follow-up work.
Whitespace hooks preserve Markdown hard line breaks. Private-key detection is
a limited hygiene check, not proof that a repository contains no secrets.

Licence checks fail on unapproved or unknown licence metadata, including GPL/AGPL.
The checked metadata comes from the installed locked Python environment, including
development tools. It also scans proprietary source paths for explicit GPL/AGPL
SPDX declarations and GNU GPL/AGPL notices. This does not detect unmarked copying
or establish the origin of arbitrary binaries. Media imports in product/data
folders and nonempty placeholder files are rejected. Dataset metadata may use
`*.manifest.json`; exercise licence metadata belongs in `license_manifests/*.json`.
Manifests must be JSON objects; validating provenance claims is later work.
New assets are blocked until a later change implements provenance validation and
`asset_licenses` persistence; no art or food data is imported in this scaffold.
Check tool licence changes during upgrades instead of broadening the allowlist blindly.
MPL-2.0 was approved on 2026-12-09 for unmodified packages (certifi, via httpx); see
the note in `security/licence-policy.json`. LGPL is not approved, which is why the
database driver is asyncpg (Apache-2.0) rather than psycopg 3.

## Clean-checkout acceptance

Clone the committed branch into a new directory, without copying `.venv`, then run:

```sh
make backend-setup
make lint
make backend-test
make licence-check
make backend-typecheck
make hooks-check
make help
make db-up
make db-migrate
make db-test-migrations
git status --short  # Must remain empty after the checks.
```

The integration tests cover the EVALUATION section 7.2 R1 DDL gate: constraints,
RLS isolation and append-only audit. D-004 and D-005 are approved (D-008, D-009);
the remaining proposed architecture decisions are not approved by this work.

## References

- [Microsoft: WSL development environment](https://learn.microsoft.com/en-us/windows/wsl/setup/environment)
- [Microsoft: VS Code with WSL](https://learn.microsoft.com/en-us/windows/wsl/tutorials/wsl-vscode)
- [uv: locking and syncing](https://docs.astral.sh/uv/concepts/projects/sync/)
- [uv: GitHub Actions](https://docs.astral.sh/uv/guides/integration/github/)
