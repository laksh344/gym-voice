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
| `make schema-sql` | Regenerate `backend/migrations/sql/<revision>.sql` from DATABASE_SCHEMA.md. |
| `make db-migrate` | `alembic upgrade head` as the database owner (migration URL). |
| `make db-roles` | Create or update the API login role `forma_api` (idempotent); run after `db-migrate`. |
| `make db-notices` | Publish consent notice versions as the owner (idempotent; a published version is immutable, drafts only in local/test/ci; elsewhere older drafts are skipped); run after `db-migrate`. |
| `make db-test-migrations` | Schema drift check, then migration, downgrade, privilege, schema behaviour and auth API tests on a throwaway DB. |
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
make db-migrate          # apply migrations 0001_initial to 0004_consent
make db-roles            # create/update the forma_api login role
make db-notices          # publish consent notice versions
make db-test-migrations  # drift check + migration, privilege and behaviour tests
make backend-run         # http://127.0.0.1:8000/health/ready
```

Credentials in `docker-compose.yml` and `.env.example` are throwaway local defaults.
Database settings have one source: `FORMA_DB_HOST/PORT/USER/PASSWORD/NAME`, read by
both `docker compose` and the backend (app, Alembic, tests) from `.env`, with values
exported in your shell taking precedence. The Makefile sets none of them. To move off
port 5432, set only `FORMA_DB_PORT` in `.env`.

The settings build three URLs from those parts:

| URL | Role | Used by | Full-URL override |
|---|---|---|---|
| Runtime | `FORMA_DB_APP_USER` (`forma_api`) | the API | `FORMA_DATABASE_URL` |
| Migration | `FORMA_DB_USER` (owner) | Alembic, `make db-roles` | `FORMA_MIGRATION_DATABASE_URL` |
| Test admin | `FORMA_DB_USER` on database `postgres` | integration tests | `FORMA_TEST_ADMIN_URL` |

Migration SQL is generated, never hand-edited: DATABASE_SCHEMA.md's `sql` blocks are
grouped by a first-line `-- migration: <revision>` tag (untagged blocks belong to
`0001_initial`), concatenated in order and written to
`backend/migrations/sql/<revision>.sql` by `make schema-sql`. A test fails if any file
differs, is missing or has no matching blocks. Each schema change is a new tagged block
plus a new Alembic revision (expand → migrate → contract, AGENTS.md section 5).

Downgrading 0001 drops only the tables and functions it created (parsed from its SQL),
without `CASCADE`. If an unrelated object depends on one of them, the downgrade fails
and rolls back rather than deleting it. Extensions and the cluster-wide `forma_app`
role are kept because they may predate the migration. Downgrading 0002 drops its three
tables and its two `users` policies and revokes only the grants it made; it never drops
`forma_auth` or changes role memberships, because roles are shared by every database in
the cluster. A test checks that the downgrade restores the 0001 catalog exactly.

Integration tests create a database named `forma_test_<random>` on the server from
`FORMA_TEST_ADMIN_URL` (or the `FORMA_DB_*` settings), migrate it, and drop it at the end. Each test runs in a
rolled-back transaction as role `forma_app` with `app.user_id` set, as the API will.
They fail, rather than skip, when the database is not reachable.

`forma_app` and `forma_auth` are `NOLOGIN` (DATABASE_SCHEMA sections 9 and 13). The API
logs in as `forma_api`, which is `NOINHERIT` with non-inheriting memberships in both, so
it can do nothing until a transaction runs `SET LOCAL ROLE`. Migrations never create
login roles or grant memberships: `make db-roles` runs `scripts/sql/provision_roles.sql`
as the owner, and deployed environments run the same script from infrastructure with
the password from the secrets manager. The script refuses to repurpose the account running
it, any privileged role, or a login that is already a member (directly or transitively) of
any role other than `forma_app` and `forma_auth`.

Integration tests never touch the real `forma_api`. Roles are server-wide, so resetting its
password would break other databases on the same server. Instead, each test session
provisions a disposable login, `forma_api_test_<random>` with a random password. It goes
through the same script and is dropped at the end. The owner's name is read from the server
(`SELECT current_user`), not assumed.

## Auth locally

The endpoints are `POST /v1/auth/apple`, `/v1/auth/refresh`, `/v1/auth/logout` and
`/v1/auth/revoke-all`, plus `GET /v1/auth/session` (SECURITY sections 3 and 4).

- **Keys.** In `local`, `test` and `ci`, a missing `FORMA_JWT_PRIVATE_KEY` or
  `FORMA_REFRESH_TOKEN_KEY` is generated per process with a warning, so tokens die on
  restart. `staging` and `production` refuse to start without both.
- **Sign in with Apple.** Sign-in rejects every identity token until
  `FORMA_APPLE_AUDIENCES` lists the app's bundle or Services ID.
- **Tests and manual runs.** These never call Apple. `create_app(settings,
  apple_keys=StaticAppleKeys(...))` injects a synthetic signing key. `backend/tests/conftest.py`
  has a `SyntheticApple` helper that mints identity tokens for it.
- **Test coverage.** The API, race and rate-limit tests run in `make db-test-migrations`
  against a throwaway database, as `forma_api`. The race tests hold the session row lock
  from a third connection so each interleaving is exercised deterministically.

## Consent notices

Notice texts live in `backend/app/consent/notices/<purpose>/<version>.<locale>.md`. They are
listed in `notices/registry.json`, oldest first. Each entry records:

- `status`: `draft` or `approved`;
- `material`: whether users must consent again;
- the SHA-256 of each locale's text (UTF-8, LF line endings).

A pinned text can't change: `load_notices` refuses a mismatch. To change a text, add a new
version (`YYYY-MM-DD.N`).

**What is live is what is published, not what an instance ships.** `make db-notices`
publishes registry versions into `consent_notice_versions`, as the owner:

- Published rows are immutable. Publishing a version again with different flags or hashes
  fails, and so does an UPDATE or DELETE.
- Drafts are published only in `local`, `test` and `ci`.
- Every API instance reads current versions and re-consent from that table. Its own files
  only supply the text, and only when the text matches the published hash. Otherwise the
  notice endpoint returns 503 `notice-unavailable`; it never shows other text.

**Deploy order for a new notice:**

1. Ship code that contains the new text.
2. Run `make db-notices`.

Publishing makes the version current everywhere at once. Outside `local`, `test` and `ci`,
`make db-notices` refuses while any purpose's current version is a draft, and skips older
drafts (they were never live there; the approved successor replaces them). The app likewise
refuses to start while any of its current notices is a draft. After `make
db-migrate` on a fresh local database, run `make db-notices`. Until you do, consent changes
answer 503 `notice-unpublished`. A published draft can't be edited, so to change a draft
locally, reset the database or add a new version.

**Consent changes** (`POST /v1/consents`) need a UUID `Idempotency-Key`. The reply is stored
with the change. A retry within 48 hours replays that reply; it doesn't apply the decision
again. A key reused with a different body, or after 48 hours, gets a 422.

**Features** check consent with `require_consent(conn, user_id, *purposes)`. Call it inside
the same user transaction as the protected write. It holds the user's consent lock, shared,
until commit, so a withdrawal waits for that write, and later writes see the withdrawal.
External side effects (a push, a call, data sent to a provider) can't be rolled back. Check
consent in a short transaction right before each dispatch, and never cache the result.

**Withdrawal erases** (D-016, proposed). A feature that stores data under a consent purpose
must follow SECURITY §7.1: stop use as soon as the purpose is withdrawn (including through its
parent), then erase or redact exactly the tables and columns listed there for that purpose,
copies included, and record one `deletion_requests.steps` entry per store, device and
processor. Scope is decided by table, column and `consent_scope`, never by an LLM. The 24-hour
target is proposed; plans, logs and schedule are not consent data and are kept.

## Audit events

Write audit rows only through `app.audit.record(conn, event, ...)` inside the request's
transaction. Each action is a class in `backend/app/audit/events.py`; its fields are the
metadata. Defining a field as a plain `str`, a dict, a list or a nested model fails at import
(`AuditEventError`), because free text is where PII leaks in. Use an enum, `Literal`, `bool`,
`int`, `UUID`, or a `str` whose `pattern` is one of the reviewed formats in
`backend/app/audit/formats.py` (adding a format is a privacy review). `record` takes no
actor id: user events use the user's id and system events their class's `system_actor`.
Entity ids must be UUIDs. The database rejects rows for another user
(`forma_app`) and non-`auth.*` actions (`forma_auth`); see DATABASE_SCHEMA §14.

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
make db-roles
make db-notices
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
