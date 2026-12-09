# Forma platform

M1 foundation for an iPhone fitness coach and Python modular monolith.
This repository contains development tooling, the product documentation pack, a
FastAPI skeleton (health endpoints, settings, PII-safe logging, problem+json errors)
and migration 0001, which applies the full DATABASE_SCHEMA.md with RLS. Auth, the agent
runtime, engines and the iOS application are not implemented.

Read [AGENTS.md](AGENTS.md), [MASTER_CONTEXT](docs/MASTER_CONTEXT.md) and
[TRD](docs/TRD.md) before making changes.

Backend development uses WSL2 Ubuntu with Python 3.13, GNU Make, uv and Docker
Desktop (for Postgres 17 + pgvector). See [DEVELOPMENT.md](docs/DEVELOPMENT.md) for
setup, command status and verification. iOS development will require a Mac. Swift
directories currently contain placeholders only.

```sh
make backend-setup
make db-up
make db-migrate
make lint
make backend-test
make db-test-migrations
make licence-check
make help
```

CI is Linux-only. Passing it is not evidence that the M1 product foundation or the
release gates in EVALUATION.md are complete.
