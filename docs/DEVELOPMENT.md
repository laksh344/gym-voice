# Development

## Scope and command status

This is the repository/tooling slice of M1 (ROADMAP section 3), not the complete
foundation milestone. Python 3.13 and Swift 6 are prescribed by AGENTS.md.
The backend package is empty. No service, auth, consent, engine, schema or provider
integration is implemented. The Swift folders contain only Git placeholders.

| Command | Current behavior |
| --- | --- |
| `make help` | List every public Make target and its purpose. |
| `make backend-setup` | `uv sync --locked --all-packages`; install development tools and empty backend package. |
| `make backend-test` | Run pytest scaffold/tooling tests; empty collection is an error. |
| `make backend-typecheck` | Strict Pyright over `backend/app`; currently only an empty package. |
| `make lint` | Python checks plus Swift lint if Swift source is present. |
| `make lint-python` | Ruff lint and format checks, without edits. |
| `make lint-swift` | Report no Swift source; once present, require macOS and both Swift tools. |
| `make format` | Apply Ruff formatting and, when present, Swift formatting. |
| `make hooks-install` | Install Git pre-commit hooks in this checkout. |
| `make hooks-check` | Run pinned hooks against all tracked files. |
| `make licence-check` | Check Python dependency licences, explicit source notices and asset imports. |
| `make db-migrate` | Fail: Alembic migration 0001 is not implemented. |
| `make db-test-migrations` | Fail: migration/constraint/RLS tests are not implemented. |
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
# Until the scaffold branch is merged:
git switch chore/m1-scaffold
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
Decide D-004 before selecting the application deployment target.

## CI and hooks

The workflow runs on Ubuntu for PRs and pushes to main and the scaffold branch.
It runs locked setup, lint, strict type checking, pytest, hooks and licence checks.
GitHub Actions and upstream hooks are pinned to commits. Local hooks use the
same locked Ruff and Make commands. Source formatting may modify files at commit
time; inspect and stage those edits before retrying the commit.

CI currently does not run DB/RLS/migration tests, LLM evaluations or iOS tests;
its summary states that explicitly. No deployments or TestFlight uploads occur.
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
make db-migrate  # Expected nonzero; this is evidence, not a passing migration test.
git status --short  # Must remain empty after the checks.
```

Before enabling actual migration tests, read DATABASE_SCHEMA.md and SECURITY.md.
Use a disposable database and an application role without BYPASSRLS. Implement the
DDL constraint, isolation and append-only audit checks from EVALUATION section 7.2.
Before the voice benchmark session, the founder must decide D-004 (iOS minimum)
and D-005 (Coach Call/Gym Mode split), recording approvals in MASTER_CONTEXT section 9.
The next implementation session is the backend skeleton plus migration 0001;
this scaffold does not approve the remaining proposed architecture decisions.

## References

- [Microsoft: WSL development environment](https://learn.microsoft.com/en-us/windows/wsl/setup/environment)
- [Microsoft: VS Code with WSL](https://learn.microsoft.com/en-us/windows/wsl/tutorials/wsl-vscode)
- [uv: locking and syncing](https://docs.astral.sh/uv/concepts/projects/sync/)
- [uv: GitHub Actions](https://docs.astral.sh/uv/guides/integration/github/)
