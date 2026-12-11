# TRD.md — Technical Requirements & Architecture

> **Status:** v1.0 · 2026-12-08 · Implements PRD.md · Engine details live in VOICE_ENGINE, MEMORY_ENGINE, FOOD_INTELLIGENCE, TRAINER_ENGINE, AGENT_ARCHITECTURE · Data model in DATABASE_SCHEMA · Controls in SECURITY.

---

## 1. Architecture at a glance

```
iPhone (SwiftUI, SwiftData, AVAudioEngine, CallKit, AlarmKit, ActivityKit)
   │  HTTPS (api.forma.<tld>)          │ WebRTC (media.forma.<tld>)
   ▼                                   ▼
Edge/CDN + WAF ───────────────► Voice Service (LiveKit Cloud/self-host + Agents worker, Python)
   │                                   │  tool calls (mTLS, signed)
   ▼                                   ▼
Core API — modular monolith (Python 3.13, FastAPI, Pydantic v2)
   ├─ auth · users · consent · billing
   ├─ agent runtime + tool gateway  ◄── LLM providers (via provider adapters)
   ├─ memory (PFG) · decisions · audit
   ├─ trainer_engine · nutrition_engine · metabolic_engine · recovery_engine
   ├─ scheduler API · notifications · telephony (VoIP push)
   └─ sync (offline mutations)
   │
   ├─ PostgreSQL 17 + pgvector (Mumbai)      ├─ Job queue (Postgres-backed) + workers
   ├─ Object storage (private, Mumbai)       ├─ Redis (optional: rate limits, session cache)
   └─ GPU workers (food vision, body scan) — on-demand, separate service
```

Rules: the iPhone never holds provider secrets and never talks to third-party BaaS hostnames directly (CH-07). Every consequential action flows through the tool gateway (AGENT_ARCHITECTURE §3).

---

## 2. Architecture Decision Records (summary)

| ADR | Decision | Status | Rationale / alternatives |
|---|---|---|---|
| ADR-001 | iOS deployment target **26.0**; Swift 6 language mode | APPROVED (D-008) | AlarmKit, SpeechAnalyzer are iOS 26+; iOS 26 ≈ 79% of active iPhones by June 2026. Alt: iOS 18 with availability gates (§3.2). |
| ADR-002 | Backend = **modular monolith** (FastAPI) + separately scalable voice worker and GPU workers | APPROVED | Avoid microservices/Kubernetes before scale. |
| ADR-003 | **PostgreSQL 17 + pgvector**, managed, India region (AWS RDS ap-south-1, or Supabase/Neon Mumbai) behind Forma's own API; no client-side BaaS SDKs | PROPOSED | Supabase domains were ISP-blocked in India in Feb 2026; owning the domain removes that single point of failure. Postgres 18 acceptable once the managed provider supports pgvector on it. |
| ADR-004 | Voice: **LiveKit (WebRTC) + LiveKit Agents worker** hosting a speech-to-speech model; provider adapters for OpenAI Realtime, Gemini Live and a cascaded Sarvam/Cartesia pipeline | PROPOSED | Server-side agent keeps tools/context/secrets on the backend and lets us swap providers (models are discontinued on ~12-month horizons). Alt: direct client↔OpenAI WebRTC with client secrets (simpler, but tool execution must still be server-side). Final choice after R0 benchmark. |
| ADR-005 | Jobs: **Postgres-backed durable queue** (e.g., Procrastinate) + scheduler table for R1–R2; re-evaluate Temporal at > 50k DAU or complex multi-step workflows | PROPOSED | One datastore, transactional enqueue (outbox), fewer moving parts. |
| ADR-006 | Agent runtime: **custom typed runtime** (Pydantic tool schemas, explicit state machine); no multi-agent swarm; LangGraph only if graph complexity demands | APPROVED | Determinism, testability, auditability. |
| ADR-007 | Auth: **Sign in with Apple** → backend-issued short-lived JWT (15 min) + rotating refresh token (30 days, Keychain) | APPROVED | Apple-native, minimal PII. |
| ADR-008 | Local persistence: **SwiftData**, file protection `completeUntilFirstUserAuthentication` (logs) / `complete` (photos); **no CloudKit sync for health data** | APPROVED | Apple Guideline 5.1.3 forbids personal health information in iCloud. |
| ADR-009 | Body scan for R3: **buy (Prism Labs SDK) vs build (SAM 3D Body + MHR)** decided after R0 quote and 10-person spike | OPEN | Buy = validated measurements, vendor cost/lock-in, data leaves to vendor. Build = control, needs own validation, GPU ops. Never SMPL-based without licence. |
| ADR-010 | LLM access through a **provider-adapter layer** (text, vision, realtime); default text model chosen by eval harness per task; prompts and tools versioned | APPROVED | Model churn and cost routing. |
| ADR-011 | Object storage: S3-compatible, India region, private buckets, signed URLs ≤ 5 min, server-side encryption, lifecycle rules per data class | APPROVED | |
| ADR-012 | Observability: OpenTelemetry traces/metrics/logs; Sentry with PII scrubbing; no raw transcripts in logs | APPROVED | |

---

## 3. iOS client

### 3.1 Stack
Swift 6 (strict concurrency), SwiftUI, Observation, SwiftData, AVFoundation/AVAudioEngine/AVAudioSession, LiveKit Swift SDK (WebRTC), CallKit + PushKit, AlarmKit, ActivityKit + WidgetKit, UserNotifications, HealthKit (R3), Vision + CoreMotion (guided capture), RealityKit/RealityView (R3 3D stage), StoreKit 2, AuthenticationServices, Keychain, App Intents (Siri/Shortcuts: "Log a set", "Start workout") [PROPOSED].

### 3.2 OS availability strategy
If ADR-001 is rejected, keep iOS 18 minimum and gate: AlarmKit, SpeechAnalyzer, iOS 26 visual materials behind `#available(iOS 26, *)` with fallbacks (UserNotifications time-sensitive alerts; server STT; standard materials). Feature flags expose the active path in diagnostics.

### 3.3 Modules (Swift packages)
`DesignSystem` · `CoreModels` · `Networking` (typed API client generated from OpenAPI) · `Persistence` (SwiftData models + sync queue) · `Voice` (audio session state machine, LiveKit room, Gym Mode VAD) · `Coach` · `Memory` · `Onboarding` · `Train` · `Fuel` · `Studio` · `Camera` · `Accountability` (notifications, AlarmKit, CallKit) · `HealthKitBridge` · `Subscriptions` · `Diagnostics`.

### 3.4 Audio session state machine
States: `idle → connecting → listening ⇄ speaking → processing → interrupted → reconnecting → muted → ending → ended | failed`. Only one owner of `AVAudioSession` at a time (`AudioSessionCoordinator` actor). Category `.playAndRecord`, mode `.voiceChat` (enables system AEC), Bluetooth HFP + A2DP options (the HFP option's name changed across SDKs [VERIFY in current Xcode]), `.defaultToSpeaker` when speaker selected, `.duckOthers` in Gym Mode. Handle `interruptionNotification`, `routeChangeNotification`, media-services reset. Background mode `audio` only during an active call or Gym Mode session; `voip` background mode for CallKit.

### 3.5 Offline & sync
- SwiftData is the local source of truth for active plan, today's session, set logs, cached foods/recipes, preferences.
- Every local mutation = `SyncMutation {id (UUIDv7), entity, op, payload, base_version, created_at}`; sent in order; server applies idempotently (`sync_mutations` table, DATABASE_SCHEMA §8).
- Conflict rules: set logs are append-only (never conflict); edits use last-writer-wins on field level with server `version`; deletes win over edits; plan changes from the server during an in-progress workout are deferred until the session ends.
- Visible sync state per record (pending / synced / failed with retry).

### 3.6 Performance budgets
Cold start ≤ 1.5 s on iPhone 12; set logging tap-to-saved ≤ 100 ms (local); main-thread hangs > 250 ms = bug; 3D stage ≥ 60 fps on iPhone 13+ (R3); app download size ≤ 80 MB (assets on demand).

---

## 4. Backend

### 4.1 Stack
Python 3.13, FastAPI, Pydantic v2, SQLAlchemy 2 (async) or psycopg 3, Alembic, Procrastinate (or equivalent) for jobs, httpx, OpenTelemetry, Sentry. Containers on a managed platform (e.g., AWS ECS Fargate / Fly.io / Render in Mumbai) [choose in M1]. Infrastructure as code (Terraform).

### 4.2 Service modules (one deployable; strict import boundaries)
`api` · `auth` · `consent` · `agent` (runtime, prompts, tool gateway) · `memory` · `decisions` · `trainer_engine` · `nutrition_engine` · `metabolic_engine` · `recovery_engine` · `food_vision` (client to GPU service) · `physique` (client to GPU service/vendor) · `scheduler` · `notifications` (APNs) · `telephony` (VoIP push + LiveKit room orchestration) · `sync` · `billing` (App Store Server API, notifications v2) · `privacy` (export, deletion) · `audit`.

### 4.3 API conventions
- REST + JSON, OpenAPI 3.1 as the contract; versioned paths `/v1/...`.
- Idempotency: all POST/PATCH accept `Idempotency-Key`; stored 48 h. `POST /v1/auth/apple` and `/v1/auth/refresh` *require* it (UUID): refresh tokens are derived from it, so a retry after a lost response returns the same token without storing it (D-012, SECURITY §4).
- Errors: RFC 9457 problem+json with stable `type` URIs.
- Pagination: cursor-based.
- Time: all timestamps UTC ISO-8601; user-facing schedules stored with IANA time zone.
- Rate limits per user and per IP; stricter for auth, voice session creation, food scans.

### 4.4 Key endpoints (R1)
`POST /v1/auth/apple` · `GET /v1/me/context` · `POST /v1/chat/messages` (SSE stream) · `POST /v1/voice/sessions` (returns LiveKit token, room, limits) · `POST /v1/sync/mutations` · `GET /v1/train/today` · `POST /v1/train/sets` · `GET /v1/memory?category=` · `PATCH /v1/memory/{id}` · `DELETE /v1/memory/{id}` · `GET /v1/decisions/{id}` · `POST /v1/approvals/{id}:decide` · `GET/POST /v1/responsibilities` · `POST /v1/food/logs` · `GET /v1/food/search` · `GET/POST /v1/consents` · `GET /v1/consents/notices/{purpose}` · `POST /v1/privacy/export` · `DELETE /v1/account`.

### 4.5 Data residency
Primary data in India region (Mumbai). LLM/voice providers may process outside India; disclose in privacy notice, minimize payloads, prefer providers with no-training defaults and retention controls (SECURITY §6). DPDP permits cross-border transfer subject to government restrictions [VERIFY before launch].

---

## 5. AI layer

| Task | Default approach | Guardrail |
|---|---|---|
| Conversation, intent, tool selection | Frontier text model via adapter; realtime model in calls | Tool schemas + tier enforcement in code |
| Memory extraction | Structured output (Pydantic schema) from conversation turns, async after turn | Confidence + confirmation rules (MEMORY_ENGINE §5) |
| Food image understanding | Vision model → component list + candidate DB matches | Numbers from DB only (FOOD_INTELLIGENCE §3) |
| Explanations | Generated from decision record JSON | Must cite record fields; no new facts |
| Evidence Q&A (R3) | RAG over curated, versioned sources | Source + evidence strength shown |

Prompt/tool versions are stored with every tool execution and decision record.

---

## 6. Scheduling & background work
- Responsibilities (`responsibilities.next_run_at`) and user contacts (`scheduled_contacts.scheduled_for`) are the schedule of record (AGENT_ARCHITECTURE §5); a dispatcher polls due rows with `FOR UPDATE SKIP LOCKED`, enqueues jobs, and records each occurrence in `responsibility_runs`.
- Recurrence stored as RFC 5545 RRULE + IANA time zone; next occurrence computed in the user's zone (DST-safe).
- Quiet hours and frequency caps checked at dispatch time, not only at creation.
- Idempotency key per occurrence: `{responsibility_id}:{occurrence_utc}`.

---

## 7. Notifications, alarms, calls
- **APNs**: token-based auth; alert pushes for reminders; `time-sensitive` interruption level only for user-requested training reminders.
- **AlarmKit (iOS 26+)**: alarms are scheduled **on device** by the app (server proposes, client schedules, client reports back). Keep ≤ 2 active Forma alarms/day; reconcile on every app foreground and schedule change.
- **VoIP calls**: server creates LiveKit room + agent → sends PushKit VoIP push → app must report to CallKit immediately (every VoIP push). If the user declines/misses: log, do not retry for that event (VOICE_ENGINE §5).

---

## 8. GPU services
- `food-vision`: segmentation/recognition models + portion estimation (FOOD_INTELLIGENCE §3). Autoscale to zero; p95 ≤ 6 s end-to-end for Quick Scan.
- `body-recon` (R3, if build): SAM 3D Body → MHR fit (multi-view) → canonical pose → mesh simplification → USDZ export. Inputs deleted after processing unless user retains photos.
- Both run in India or nearest region with GPU availability; images encrypted in transit and at rest; no training on user images without separate opt-in.

---

## 9. Physique pipeline options (ADR-009 detail)

| Option | What | Pros | Cons |
|---|---|---|---|
| A Build | SAM 3D Body (SAM License, commercial OK with conditions) + MHR (Apache-2.0) | Control, no per-scan vendor fee, matte mesh style | Must validate measurements ourselves; GPU ops |
| B Buy | Prism Labs SDK (iOS SDK; published validation vs tape and DXA) | Validated circumferences/body fat; fast to ship | Per-scan cost [VERIFY]; data processed by vendor; style constraints |
| C Other vendor | 3DLOOK etc. | — | Evaluate only if A and B fail |
| D Fallback | Parametric visualization from manual tape measurements | Cheap, honest | Not a scan |

Decision inputs: cost/scan at 1 scan/user/month, repeatability (EVALUATION §5), privacy terms, licence conditions, UX quality on Indian body types and clothing.

---

## 10. Environments & delivery
- Envs: `dev` (local + ephemeral), `staging` (prod-like, synthetic data only), `prod`.
- CI: lint, type-check (mypy/pyright, Swift strict concurrency), unit tests, schema migration test, agent eval smoke suite (EVALUATION §7), SAST, dependency audit, licence scan (deny GPL/AGPL in proprietary code paths).
- CD: blue/green API deploys; database migrations backward-compatible (expand → migrate → contract).
- iOS: TestFlight per merge to `main`; phased App Store release.

---

## 11. Non-functional requirements

| Area | Requirement |
|---|---|
| Availability | API 99.9% monthly; voice service 99.5%; offline logging unaffected by outages |
| Latency | API p95 ≤ 300 ms (excluding LLM); chat first token ≤ 1.5 s p50; voice per VOICE_ENGINE §7 |
| Scalability | 100k MAU on single-region Postgres with read replica; voice workers horizontally scaled |
| Durability | Point-in-time recovery 7 days (prod), daily snapshots 30 days, encrypted |
| Security | SECURITY.md; OWASP ASVS L2 target |
| Privacy | SECURITY.md; DPDP-ready by R2 |
| Accessibility | WCAG 2.2 AA equivalents, Dynamic Type, VoiceOver, Reduce Motion |
| Cost | Per-user cost dashboards from day one (usage_ledger) |
