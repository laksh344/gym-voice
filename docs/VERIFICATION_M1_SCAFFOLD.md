# M1 scaffold verification — 2026-12-09

Scope: repository scaffolding only. No feature code, migrations, auth, agent
runtime or Swift implementation was added.

## History

- `ec4aa1d`: documentation committed as supplied.
- `84374f5`: documentation moved into docs/ with no content changes.
- `1deb2be`: uv workspace, folder placeholders, Make, Linux CI and hooks.
- `35d8c88`: restrict Ruff to Python files, preserving Markdown examples.

## Clean-checkout results

Tested commit `35d8c88` from a new Git clone in WSL2 Ubuntu, using Python 3.13.12
and uv 0.11.4. The clone started without a virtual environment and remained clean
after all checks.

```text
$ make backend-setup
uv sync --locked --all-packages
Resolved 25 packages
Installed 23 packages

$ make lint
All checks passed!
3 files already formatted
Swift checks not run: ios-app contains no Swift source.

$ make backend-test
collected 16 items
16 passed

$ make licence-check
Licence check passed: 22 Python dependencies; source notices and asset import gate passed.

$ make backend-typecheck
0 errors, 0 warnings, 0 informations

$ make hooks-check
All applicable hooks passed; Swift hook skipped because no Swift files exist.

$ make db-migrate
ERROR: db-migrate is not implemented: Alembic and migration 0001 are required. See docs/DEVELOPMENT.md.
make: *** [Makefile:43: db-migrate] Error 2
Exit code: 2 (expected)
```

The excerpts omit dependency listings, timings and test-session headers.
`make help` lists all 15 public targets, including every AGENTS.md section 4 target.
The tests exercise the installed package from outside the repo, all four
placeholder failures, rejected dependency licences, explicit GPL/AGPL source
notices and asset imports in exercise/iOS/dataset directories. Test data is synthetic.

A fresh reviewer identified the source-notice and out-of-directory asset gaps;
five regression cases first reproduced those false passes and then passed with
the fixes. The clean clone caught the Markdown formatter issue before publishing.

## Hosted checks

[GitHub Actions run 48140017025](https://github.com/laksh344/gym-voice/actions/runs/48140017025)
completed successfully for `35d8c883cc4f01de5b22f30e519f7ce95ff76193` on
`chore/m1-scaffold`. This evidence describes that commit; check the branch's latest
run after subsequent changes. The scaffold has not been merged into main.

## Remaining scope

DB constraint/RLS/migration tests, LLM evaluations, iOS tests, full SAST and
vulnerability auditing remain unavailable. D-004 and D-005 remain founder decisions
before voice benchmarking. Next implementation scope is the backend skeleton and
migration 0001, with DATABASE_SCHEMA.md and SECURITY.md reviewed first.
