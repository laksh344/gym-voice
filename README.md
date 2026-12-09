# Forma platform

M1 repository scaffold for an iPhone fitness coach and Python modular monolith.
This repository contains development tooling and the product documentation pack;
the API, database schema, agent runtime and iOS application are not implemented.

Read [AGENTS.md](AGENTS.md), [MASTER_CONTEXT](docs/MASTER_CONTEXT.md) and
[TRD](docs/TRD.md) before making changes.

Backend development uses WSL2 Ubuntu with Python 3.13, GNU Make and uv.
See [DEVELOPMENT.md](docs/DEVELOPMENT.md) for setup, command status and verification.
iOS development will require a Mac. Swift directories currently contain placeholders only.

```sh
make backend-setup
make lint
make backend-test
make licence-check
make help
```

The scaffold CI is Linux-only. Passing it is not evidence that the M1 product
foundation or the release gates in EVALUATION.md are complete.
