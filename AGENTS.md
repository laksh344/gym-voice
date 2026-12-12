# AGENTS.md — Instructions for AI Coding Agents

> For Claude Code, Codex, Cursor and any other coding agent working in the `forma-platform` repository. Humans: this is also the contributor guide.
> **Status:** v1.0 · 2026-12-08

---

## 1. Read before you write

1. `docs/MASTER_CONTEXT.md` — product intent, status labels, decision log, verified facts.
2. The doc for your area: TRAINER_ENGINE / FOOD_INTELLIGENCE / MEMORY_ENGINE / VOICE_ENGINE / AGENT_ARCHITECTURE / DESIGN_SYSTEM.
3. `docs/DATABASE_SCHEMA.md` before touching persistence; `docs/SECURITY.md` before touching auth, data, logging or providers.
4. `docs/EVALUATION.md` §7 — the scenario your change must keep passing.

Do not implement anything labelled **[PROPOSED]** unless the Decision Log in MASTER_CONTEXT §9 shows it approved, or the task explicitly says so. Never implement **[DEFERRED]** items (e.g., 3D exercise animations, PSTN calls).

---

## 2. Golden rules (violations block merge)

1. **LLMs never produce numbers that users act on.** Calories, macros, loads, increments, schedules, targets → deterministic engine code with tests.
2. **All writes go through the tool gateway** with schema validation, tier enforcement, idempotency and audit. No direct DB writes from agent code paths.
3. **`user_id` comes from the authenticated session**, never from model output or request bodies. Every transaction sets `app.user_id`; never use a `BYPASSRLS` role in application code.
4. **Safety constraints are exact-match code paths.** Never decide an allergy/exclusion/movement restriction via embeddings or LLM judgement.
5. **Never claim success before the backend confirms.** UI and voice copy must reflect actual tool status.
6. **No secrets in the app.** Provider keys live server-side; the app gets short-lived tokens.
7. **No PII/health data in logs, analytics, crash reports or test fixtures.** Use synthetic data.
8. **Licences:** do not copy code from GPL/AGPL projects (including GymMane) into proprietary code. Every asset needs an `asset_licenses` row; CC BY-SA art keeps attribution and share-alike. Food data must carry `food_sources` provenance; IFCT-derived data stays disabled until `permission_status = 'granted'`.
9. **No dark patterns:** no guilt/fear copy, no fake urgency, no hidden cancellation, no outcome guarantees.
10. **Microphone only in authorized sessions**, with visible indicator.

---

## 3. Repository layout

```
forma-platform/
├─ docs/                      # this documentation pack (source of truth)
├─ ios-app/                   # Xcode workspace + Swift packages (TRD §3.3)
│  ├─ App/  DesignSystem/  CoreModels/  Networking/  Persistence/  Voice/
│  ├─ Coach/  Memory/  Onboarding/  Train/  Fuel/  Studio/  Camera/
│  ├─ Accountability/  HealthKitBridge/  Subscriptions/  Diagnostics/
│  └─ Tests/
├─ backend/                   # FastAPI modular monolith (TRD §4.2)
│  ├─ app/{api,auth,consent,agent,memory,decisions,trainer_engine,nutrition_engine,
│  │       metabolic_engine,recovery_engine,food_vision,physique,scheduler,
│  │       notifications,telephony,sync,billing,privacy,audit}/
│  ├─ migrations/             # Alembic; 0001 mirrors docs/DATABASE_SCHEMA.md
│  └─ tests/
├─ voice-service/             # LiveKit Agents worker + provider adapters + evaluation
├─ food-intelligence/         # segmentation, recognition, portion, recipe matching, evaluation
├─ body-intelligence/         # R3: reconstruction, anthropometry, usdz export, evaluation
├─ exercise-assets/
│  ├─ licensed_2d/            # CC BY-SA 4.0 art (attributed)
│  └─ license_manifests/
├─ datasets/                  # manifests only; no personal data in git
├─ benchmark-suite/           # EVALUATION.md harness and scenarios
├─ infrastructure/            # Terraform
└─ security/                  # threat model, runbooks
```

---

## 4. Commands (to be created in milestone M1; keep these names)

| Task | Command |
|---|---|
| Backend setup | `make backend-setup` |
| Backend tests | `make backend-test` (pytest, includes DB constraint + RLS tests) |
| Type check | `make backend-typecheck` (pyright strict on `app/`) |
| Lint/format | `make lint` (ruff, swiftformat, swiftlint) |
| Migrations | `make db-migrate` / `make db-test-migrations` |
| Agent eval smoke | `make eval-smoke` (EVALUATION §7.1 subset, < 10 min) |
| iOS tests | `make ios-test` (xcodebuild test, iPhone simulator) |
| Licence scan | `make licence-check` (fails on GPL/AGPL in proprietary paths) |

---

## 5. Coding standards

### Swift (iOS)
- Swift 6 language mode, strict concurrency; `@MainActor` UI; actors for audio, sync and persistence coordinators.
- SwiftUI + Observation; no third-party UI kits. Design tokens only from `DesignSystem` (no hex literals in features).
- Availability: deployment target per ADR-001; gate newer APIs with `#available`.
- Accessibility: every control labelled; Dynamic Type; Reduce Motion paths.
- Networking: generated OpenAPI client; all requests carry idempotency keys for writes.
- Offline: local mutation first, then sync queue; never block set logging on network.

### Python (backend)
- Python 3.13, FastAPI, Pydantic v2 (strict models), async DB access, pyright strict.
- Module boundaries: engines are pure functions over typed inputs (no DB/HTTP inside engines); services do I/O.
- Every engine function has unit tests with boundary cases from the relevant doc (e.g., floors in FOOD_INTELLIGENCE §6.2, progression in TRAINER_ENGINE §4).
- Every tool: `ToolSpec(name, version, tier, input_model, output_model, handler, idempotent=True)`; register in the gateway; add an EVALUATION scenario if behaviour is user-visible.
- Rules/thresholds live in `ruleset_versions` JSON, loaded and validated at startup — not hard-coded constants scattered in code.

### Database
- Migrations are expand → migrate → contract; never drop columns in the same release that stops writing them.
- New user-owned table ⇒ `user_id NOT NULL`, FK with `ON DELETE CASCADE`, RLS policy, deletion handling, export mapping.
- Add CHECK constraints for every enum-like text column.

### Prompts
- Prompts are versioned files (`agent/prompts/*.md`) with a changelog; tool descriptions are generated from schemas.
- Keep instructions static per session (cache hits); inject dynamic context as separate items.

---

## 6. Definition of done

- [ ] Requirement ID(s) referenced in PR title/body (e.g., `FR-TRN-003`).
- [ ] Tests: unit + integration; agent scenarios updated if behaviour changed.
- [ ] No new PII in logs; privacy impact noted if data model changed.
- [ ] Docs updated (schema, tool registry, design tokens) in the same PR.
- [ ] Accessibility checked for UI changes.
- [ ] Decision record emitted for any new significant recommendation path.
- [ ] Feature flag for risky changes; kill switch for new tools.

---

## 7. Stop and ask a human when

- A change would alter a safety rule, nutrition floor, progression cap, contact limit or consent flow.
- A new third-party SDK, data source or model provider is needed.
- Licence terms of any asset/data are unclear.
- A requirement conflicts between documents (MASTER_CONTEXT wins; then PRD; then engine docs).
- You would need production data to debug.

---

## 8. Commit & PR conventions

Conventional commits (`feat(trainer): double progression increments by gym profile`), small PRs (< 400 lines diff where possible), one concern per PR, screenshots for UI, eval results for agent changes.

---

## 9. Public repository and CI

This repository is **public**. Everything committed, including history, PR text and CI logs, is visible to anyone.

- **Nothing secret in git, ever:** no API keys, tokens, passwords, `.env` files, personal paths or emails, or Apple signing material (`*.p12`, `*.mobileprovision`, `*.cer`, `*.key`, `*.p8`). `.gitignore` only excludes untracked files whose *names* match its patterns: it does not detect secret content in other files, and it does nothing for files already tracked. Check what you stage, and don't force-add ignored files. If a secret is ever committed, stop: it must be rotated and scrubbed from history, not just deleted in a new commit.
- **Where credentials live:**
  - **CI credentials** (including future Apple signing keys used by workflows) live in GitHub Actions Secrets (`${{ secrets.* }}`). Never hard-code them in workflow YAML or echo them in logs.
  - **Deployed runtime secrets** stay out of GitHub. The documented secrets manager holds the database login password and the APNs/VoIP keys (SECURITY.md §3, DEVELOPMENT.md). Other runtime secrets, such as the auth signing keys and provider keys, are supplied to the server at runtime and never reach the app or the repository.
  - **Local development** uses an untracked `.env` copied from `.env.example`, which holds only throwaway local defaults (DEVELOPMENT.md, "Local database").
- **No `LICENSE` file** unless the founder asks for one (the default is all rights reserved).
- **macOS CI uses only standard, free GitHub-hosted runners** (`macos-26` or `macos-latest`). Never use `-large` or `-xlarge` runner labels: they are billed even on public repositories.
- **macOS workflows run only when needed:** trigger on `workflow_dispatch`, and on `push`/`pull_request` with `paths:` filtered to Swift/iOS sources and to what the build depends on, so unrelated commits don't start macOS builds. Include the workflow's own YAML, `ios-app/**` (sources, `Package.swift`/`Package.resolved`, Xcode project and workspace files, `.xcconfig`), `.swiftlint.yml`, `.swiftformat`, and any Makefile or script the job runs.
- **Every macOS workflow has a `concurrency` block with `cancel-in-progress: true`**, so rapid pushes cancel superseded runs.
- **Keep core logic out of SwiftUI and Apple-only frameworks** where practical, so non-UI logic stays modular and testable.
