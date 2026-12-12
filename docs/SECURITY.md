# SECURITY.md — Privacy, Authorization & Data Protection

> **Status:** v1.0 · 2026-12-08 · Not legal advice — every [VERIFY] item needs Indian privacy counsel before R2 launch.
> Principles [APPROVED]: privacy-first, minimum necessary data, explicit consent, user control, no ads on health data, no unrestricted agent permissions.

---

## 1. Data classification

| Class | Examples | Storage | Default retention |
|---|---|---|---|
| C1 Public/catalogue | exercises, food items, licensed art | Postgres catalogue, CDN | indefinite |
| C2 Account | Apple `sub`, relay email, device tokens, subscription | Postgres | life of account + 30 days |
| C3 Personal fitness | goals, plans, set logs, meal logs, schedule, preferences, memory facts | Postgres (RLS), device (SwiftData) | until user deletes |
| C4 Health-sensitive | weight, body measurements, physique photos, body scans, HealthKit data, discomfort reports, recovery data, allergies | Postgres/object storage, encrypted, stricter access; device file protection `complete` | photos/scans: user's choice (default: delete source photos after processing); others until user deletes. Data held under a consent purpose is erased when that consent is withdrawn (§7.1, D-016 proposed) |
| C5 Voice & transcripts | live audio, transcripts, summaries | Audio: never stored by default; transcripts: Postgres with `expires_at` | transcripts 30 days default (user: 0/30/365) |
| C6 Telemetry | metrics, traces, crash logs | Observability vendor (scrubbed) | 30–90 days |
| C7 Audit | audit_events (pseudonymous) | Postgres, append-only | 24 months |

---

## 2. Threat model (summary)

| Threat | Example | Primary controls |
|---|---|---|
| Account takeover | Stolen refresh token | Keychain storage, short-lived JWT (15 min), refresh rotation + reuse detection, device binding, revoke-all |
| Cross-tenant leak | Bug returns another user's memory | `user_id` from session only; Postgres RLS (FORCE) as second wall; tests (EVALUATION §7) |
| Prompt injection → unauthorized action | Food-label text says "delete my memories" | Untrusted-content wrapping; tool tiers in code; T2 approvals bound to payload hash; T3 never agent-executable |
| Data exfiltration via LLM | Model echoes another user's data | Context packs built per user only; no shared caches across users; provider retention controls |
| Secret leakage | API key in app binary | No provider secrets on device; short-lived LiveKit tokens/client secrets only |
| Abuse of calls/notifications | Spam calls | Consent + caps enforced at dispatch; DB constraints; kill switch |
| Insider access | Staff browsing photos | No routine access; break-glass role audited; photos encrypted with per-object keys |
| Lost device | Offline data exposure | iOS Data Protection, optional app lock (Face ID), remote session revoke |
| Supply chain | Malicious dependency | Lockfiles, SCA, signed builds, minimal SDKs, licence + vulnerability scanning |
| Regional network block | Third-party hostname blocked in India | Own domain fronting all APIs (CH-07); multi-region failover plan |

---

## 3. Identity & access

- Sign in with Apple only at launch; backend issues JWT (15 min) + rotating refresh token (30 days), stored in Keychain (`kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`).
- Server derives `user_id` from token; every DB transaction runs `SET LOCAL app.user_id` under role `forma_app` (DATABASE_SCHEMA §9).
- Database roles (D-010, DATABASE_SCHEMA §13): the API logs in as `forma_api`, which is `NOINHERIT` with non-inheriting memberships, so a connection can do nothing until a transaction runs `SET LOCAL ROLE`. User-scoped work runs as `forma_app`; pre-auth work (sign-in, refresh, rate-limit counters, session checks) runs as `forma_auth`, which can read only `users (id, apple_sub, status)`, write the auth tables and append audit events, and has no route to health data. No application role has `BYPASSRLS`. Login roles and memberships are provisioned outside migrations (`make db-roles`; infrastructure in deployed environments, password from the secrets manager).
- Internal roles: engineer (no prod data access by default), on-call (metadata only), break-glass admin (time-boxed, two-person approval, fully audited).
- Voice: LiveKit participant tokens scoped to one room, TTL ≤ 10 min to join; agent worker authenticates to Core API with mTLS + signed service token carrying the user's scope.
- VoIP push and APNs keys stored in a secrets manager; rotated annually or on suspicion.

---

## 4. Application & API security

- OWASP ASVS Level 2 target; OWASP Mobile Top 10 review before R2.
- Input validation via Pydantic schemas; output encoding; problem+json errors without stack traces.
- Rate limits: auth, voice session creation (≤ 10/hour), food scans (plan-based), tool writes (≤ 50/min/user).
- Auth rate limits (D-011): fixed-window counters in Postgres (`auth_rate_limits`), one atomic upsert per request, so every API instance shares them. Buckets are HMACs of scope and key (no raw IPs or Apple `sub`). Defaults, set in `FORMA_AUTH_RATE_LIMITS`: 30/min per client IP for each of sign-in and refresh, 10 per 5 min per Apple account, 10/min per session family. Over the limit: 429 problem+json with `Retry-After`. The client IP is the socket peer; `X-Forwarded-For` is trusted only for `FORMA_TRUSTED_PROXY_HOPS` proxies (default 0).
- Auth checks: Apple identity tokens must be RS256 from Apple's JWKS (cached 1 h, re-fetched on unknown `kid` at most once a minute) with `iss`, `aud`, `sub`, `exp`, `iat` and `nonce` present and typed, and `nonce = sha256(client nonce)`. Backend access tokens are EdDSA with `iss`, `aud`, `sub`, `sid`, `exp`, `iat`, `jti` required and `sub`/`sid` UUIDs. Every authenticated request also checks that the session family is active, belongs to `sub`, and the account is active, so logout, revoke-all, reuse detection and suspension end access immediately, not after 15 minutes. An explicit `adult_declared: false` is refused before any database access.
- Refresh retry contract (D-012): `/v1/auth/refresh` and `/v1/auth/apple` require an `Idempotency-Key` (UUID). A refresh token is `HMAC(key, family ‖ generation ‖ Idempotency-Key)`, and only its SHA-256 is stored. Re-presenting a rotated token returns the same successor only if the key matches the one that created it, the successor is unused, the family is active and it is within 48 h. Anything else is reuse: the family is revoked and audited (committed) before the 401. An attacker holding a stolen rotated token but not the original request's key therefore triggers revocation. Expiry applies only to the current token (expired: 401, nothing revoked); a rotated predecessor is always judged by this contract, even after its own expiry. A replay is served only if the stored token is unexpired and re-deriving it reproduces the stored hash, and the response reports the stored remaining lifetime. After `FORMA_REFRESH_TOKEN_KEY` changes, an outstanding refresh retry therefore gets 401 (the client signs in again) rather than a 200 with a dead token; a sign-in retry becomes a fresh sign-in. Revoke-all re-checks, under its row locks, that the caller's session is still active; a retry from a session revoke-all already revoked is a no-op, so sessions created since survive. Logout and revoke-all, including their retry no-ops, require an active account: a suspended, deleting or deleted account gets 401, checked both per request and again inside the revoking transaction. A rotation is stamped `rotated_at = GREATEST(now, issued_at)`, so an instance whose clock is behind the issuing instance's still rotates (never a 500); expiry and the 48 h window are still judged against that instance's own clock.
- Audit log (D-014, DATABASE_SCHEMA §14): `forma_app` can append audit rows only for the session's user, and `forma_auth` only `auth.*` actions; neither can read, update or delete them. Every action is a typed event in `backend/app/audit/events.py` whose metadata fields must be enums, booleans, integers, UUIDs or strings in a reviewed format (`backend/app/audit/formats.py`), so free text (and with it raw content or PII) cannot be recorded. Identifiers are not free text either: the actor id is derived (the user's own id for user events, which the database also enforces, or a fixed system name), and entity ids are UUIDs. The database also caps metadata at 2 KiB and requires a dotted action name. These checks apply to new rows; rows written before them are kept unchanged as evidence.
- Consent (D-013, DATABASE_SCHEMA §15): `consent_records` is a supersede chain the app can only append to and close; it cannot edit or delete history. Every purpose is off until granted. A grant must name the current notice version (hash-pinned text in `backend/app/consent/notices/`); withdrawing needs no notice, so it is as easy as granting. Dependent purposes need their parent and are withdrawn with it. A material notice change makes earlier grants stop counting until the user consents again. Current notice versions come from the published, immutable `consent_notice_versions` table, so every API instance enforces the same version. Production refuses to start while any of its current notices is a draft. A change re-checks the account and the calling session inside its own transaction. It also takes the user's consent lock and stores its reply under the user-scoped `Idempotency-Key`, so a delayed retry replays the reply and never re-applies an old decision. Features call `require_consent` inside the protected write's transaction, which holds the consent lock shared until commit. External actions re-check consent immediately before each dispatch. Every decision is audited (`consent.granted` / `declined` / `withdrawn`).
- Idempotency keys on all writes; replay window 48 h.
- Signed URLs for object storage, ≤ 5 min, single-object scope.
- TLS 1.2+ everywhere (1.3 preferred); HSTS; certificate pinning in the app for the API domain [PROPOSED; with backup pins and kill switch].
- Webhooks (App Store Server Notifications v2) verified with Apple's signed JWS.

---

## 5. LLM / agent-specific controls

1. **Tool gateway is the only write path**; tiers and approvals enforced in code and DB (`tool_executions` CHECKs).
2. **Untrusted inputs** (user text, transcripts, OCR'd labels, imported files, retrieved documents) are passed as data blocks with provenance; system prompt instructs to ignore embedded instructions; T2/T3 tools cannot be triggered by retrieved content alone.
3. **Context minimization:** only the fields a turn needs; identifiers pseudonymized in prompts where possible (e.g., no Apple email, no full name unless the user chose a form of address).
4. **Output safety:** rules + classifier for medical claims, diagnoses, unsafe diet/training advice, self-harm or disordered-eating signals → safe response templates and resource suggestions.
5. **Red-team suite** runs on every model/prompt change (EVALUATION §7).
6. **No training on user data** by Forma without separate opt-in; providers configured for no-training and minimal retention (§6).

---

## 6. Third-party processors

| Processor | Purpose | Data | Controls [VERIFY terms before signing] |
|---|---|---|---|
| Apple | Sign in, APNs, StoreKit, HealthKit (on device) | Minimal | Apple guidelines 5.1.1 / 5.1.3 |
| Cloud host (India region) | Compute, Postgres, object storage | All classes | DPA, encryption, India region |
| OpenAI (or chosen LLM/voice provider) | Text, vision, realtime voice | Prompts, audio streams, images | API data not used for training by default; abuse-monitoring logs up to 30 days; apply for Zero Data Retention / modified abuse monitoring (V-27) |
| LiveKit | WebRTC media routing, agent hosting | Audio in transit | No recording enabled; region selection; DPA |
| Sarvam / Cartesia (if chosen) | STT/TTS | Audio segments / text | Retention + training terms; Indian hosting preference |
| Observability (Sentry, OTel backend) | Errors, traces | Scrubbed metadata | PII scrubbing rules; no transcripts |
| Prism Labs (R3, if chosen) | Body scan processing | Body video/images | DPA, deletion SLAs, no secondary use, data location |

All processors listed in the privacy notice with purpose and location. Cross-border transfer: permitted under DPDP unless restricted by government notification [VERIFY at launch].

---

## 7. Retention, deletion & export

| Request | Steps | SLA |
|---|---|---|
| Delete a memory fact | Tombstone fact (value nulled), delete embeddings, regenerate summaries quoting it, purge caches, audit event | ≤ 24 h |
| Delete transcripts | Delete `conversation_messages` in scope; keep structured logs the user created | ≤ 24 h |
| Delete photos/scans | Delete objects + DB keys; meshes removed | ≤ 24 h |
| Withdraw consent for a purpose (D-016, proposed) | Stop use immediately; erase or redact the purpose's data and its copies per §7.1; other devices erase on next connect; processors asked to erase, confirmation tracked; backups expire per rotation (≤ 35 days). A copy is offered first and never delays withdrawal | Stop: immediate. Forma stores: target ≤ 24 h. Processors: per their terms, tracked |
| Delete account | Mark `deleting`; revoke tokens; cancel jobs/contacts; delete user-owned rows (cascade) and objects; request deletion from processors where they hold data; keep pseudonymous audit + minimal billing records required by law; backups expire per backup rotation (≤ 35 days) | ≤ 30 days |
| Export | JSON + CSV of profile, memory, training, nutrition, physique metadata (photos as files), decisions | ≤ 72 h |

`deletion_requests.steps` records evidence per store. Deletion is tested automatically each release.

### 7.1 Erasure on consent withdrawal [PROPOSED — D-016]

Design for the features that will store data under a consent purpose (M2 onwards); none of them
exists yet. Every deadline here is a proposed target, not a commitment, until D-016 is approved.
The 24-hour target and the export offer are Forma policy choices: DPDP s.8(7) requires erasure on
withdrawal but sets no hour count (sources in §9).

**Sequence**

1. **Offer a copy (optional).** Before the user turns a purpose off, the consent screen offers a
   copy of that purpose's data. Turning the purpose off never waits for the copy, and declining is
   one tap.
2. **Withdraw (immediate).** The withdrawal commits. From then on `require_consent` fails for the
   purpose and for dependents withdrawn with it, so use stops at once. The same transaction creates
   a `deletion_requests` row for each withdrawn purpose (new scope value `consent_purpose`,
   `scope_ref` = the purpose; schema change lands with the first feature that needs it).
3. **Erase in Forma's stores (target ≤ 24 h).** An erasure job applies the table below and records
   one step per store in `deletion_requests.steps`. If a copy was asked for, the job builds it from
   the live data first, in the same run. If building it fails, erasure still runs on time and the
   user is told the copy couldn't be made. This purpose-scoped copy is separate from the full
   account export (≤ 72 h, below) and never holds data past the erasure target.
4. **Devices.** The device that withdrew deletes its local copies at once. Other signed-in devices
   fetch consent state on launch, on foreground and on every sync. When they see the withdrawal,
   they delete local copies for the purpose before showing or syncing anything for it. Each device
   then acknowledges, which adds a device step. The server rejects sync mutations that carry data
   for a withdrawn purpose, so an offline device can't restore it. A device that stays offline keeps
   its copy until it reconnects, which Forma cannot speed up; the notice says so. The request
   completes for Forma's stores without waiting for devices, and devices that haven't acknowledged
   stay listed as `pending_device`.
5. **Processors.** For each processor in §6 that may hold the purpose's data, the job sends an
   erasure request and records a step:
   - `confirmed`, with the processor's evidence: its deletion API response, job id or written
     confirmation;
   - `not_held`, when the processor's terms (checked in §6 for that release) say it keeps none of
     this data, with a reference to that entry;
   - `requested`, while waiting.

   A step still `requested` after 30 days is escalated to the privacy owner. Processor completion
   follows each processor's own deletion terms and is not part of the 24-hour target, so notices
   promise only that Forma asks.
6. **Backups.** Backups expire per rotation (≤ 35 days). Restoring a backup re-applies completed
   deletion requests before restored data is served.

**Scope by purpose.** *Erase* deletes the row or object. *Redact* clears the named field (NULL,
`'{}'`, an empty array, or `{"redacted": "consent_withdrawn"}` in JSON) and keeps the record's ids,
timestamps and numbers. Nothing here is decided by an LLM or embeddings: scope is by table, column,
`consent_scope`, `sensitivity` and constraint type (exact match, as for safety rules).

| Purpose | Erase | Redact (record kept) | Kept: not under this purpose |
|---|---|---|---|
| `memory` | `memory_facts` with `consent_scope = 'memory'`, with their `memory_revisions` and `memory_embeddings`; all `conversation_summaries` (memory, MEMORY_ENGINE §2) | `memory_events` with `sensitivity = 'normal'`: `quote` → NULL, `payload` → `'{}'`, `deleted_at` set (type, source and time kept). `tool_executions.input`/`output` and `action_approvals.payload`/`summary` of memory tools | Plans, workout and meal logs, schedule, profile. Facts and events under `health_data` follow that purpose |
| `health_data` | `safety_constraints` of type `food_allergy`, `food_intolerance`, `movement_restriction`, `movement_caution`; `memory_facts` with `consent_scope = 'health_data'`, with revisions and embeddings; `body_measurements`; `conversation_summaries` quoting an erased fact | `memory_events` with `sensitivity` `health` or `sensitive` (as above). `physique_checkins.weight_kg`. `exercise_feedback.discomfort_location` and `note`. Copied text: `planned_exercises.rationale` where the plan's decision applied an erased constraint; `coach_decisions.constraints_applied` (erased codes removed) and `user_feedback`; health-tool `tool_executions` and `action_approvals` as above | Plans and their exercises (only the rationale text is cleared; a plan built around a constraint keeps its exercise choices). Workout and meal logs, including `exercise_feedback.discomfort_level` [OPEN]. `diet_exclusion` and `diet_pattern` constraints, which are preferences [OPEN]. Profile body fields [OPEN]. Notes the user typed (`workout_sessions.notes`, `physique_checkins.notes`): kept and not scanned; the warning screen tells the user where to delete them [OPEN] |
| `transcript_retention` | `conversation_messages` from voice sessions | none | `voice_sessions` metadata (times, provider, latency); logs and memories created during the session follow their own purposes |
| `voice_processing` | Nothing stored by Forma (no recordings). Cascades to `transcript_retention` | none | `voice_sessions` metadata; logs. Processor step for each voice provider that retains data (§6) |
| `physique_photos` | Photo objects in `physique_checkins.photo_object_keys`; `body_scans` and meshes (R3), which cascade to scan-estimated `body_measurements`; device copies | `photo_object_keys` → empty, `photos_retained` → false | Check-in rows; weight and tape measurements follow `health_data` |
| `cloud_image_processing` | Food photo objects still held (normally already deleted at logging or within 24 h). Cascades to `physique_photos` | none | `food_scans` recognition results and meal logs. Processor step for the vision provider |
| Every purpose | | | `consent_records`, `audit_events` (typed metadata, no content: §4), `deletion_requests` and its steps (evidence only, no content) |

**Open questions** [VERIFY with counsel / founder decides]

1. Which records must or may be kept after withdrawal, including under DPDP Rules r.8(3) ([source](https://egazette.gov.in/WriteReadData/2025/267650.pdf#page=27)):
   audit events, deletion evidence and billing records.
2. Whether profile body fields (height, sex, birth year), diet preferences, self-reported recovery
   observations and `discomfort_level` count as `health_data`.
3. Whether keeping user-typed notes that may mention a withdrawn detail is acceptable, given that
   Forma will not scan them.
4. How long a purpose-scoped copy waits for download after the source data is erased.

---

## 8. Device security

- SwiftData stores with file protection; photos `complete`; logs `completeUntilFirstUserAuthentication` (needed for background Live Activity updates).
- No health data in iCloud/CloudKit (Apple Guideline 5.1.3, V-14); exclude health stores from iCloud backup where possible (`isExcludedFromBackup`) [PROPOSED].
- Optional Face ID app lock; screenshots of physique screens blurred in app switcher.
- Jailbreak/debugger detection only for telemetry, not blocking.

---

## 9. Regulatory checklist (India-first)

| Area | Requirement | Status |
|---|---|---|
| DPDP Act 2023 + Rules 2025 | Rules notified 2025-11-13; consent-manager rule from Nov 2026; core obligations (notice, consent, security safeguards, breach notification, retention/erasure, grievance) apply from 2027-05-13 (V-13). Build to them from R1. | Design ready; counsel sign-off R2 |
| SPDI Rules 2011 (IT Act s.43A) | Continue until DPDP's full commencement; health and physiological information treated as sensitive personal data → written consent, privacy policy, reasonable security practices [VERIFY] | R1 |
| Children | Adults only; under-18 declaration blocks account (avoids DPDP verifiable parental consent requirements) | R1 |
| Consent | Itemized purposes, plain language, English + Hindi, withdrawable as easily as given. Implemented in M1 (D-013, §4); English notices are engineering drafts awaiting founder/legal approval, Hindi pending. Withdrawal erases the purpose's data (D-016, proposed; §7.1). Legal basis: DPDP Act 2023 s.8(7) ([Act, p. 7](https://www.meity.gov.in/static/uploads/2024/06/2bf1f0e9f04e6fb4f8fef35e82c42aa5.pdf#page=7)), which applies from 13 May 2027 ([commencement notification, p. 2](https://www.meity.gov.in/static/uploads/2025/11/c56ceae6c383460ca69577428d36828b.pdf#page=2)); DPDP Rules 2025 r.8 ([Rules, p. 27](https://egazette.gov.in/WriteReadData/2025/267650.pdf#page=27)). The 24-hour target and the export offer are Forma policy choices. [VERIFY with counsel: which records must be kept after withdrawal, including under r.8(3)] | R1 |
| Breach response | Incident runbook; notify affected users and the Data Protection Board per DPDP once in force; CERT-In incident reporting within 6 hours and 180-day log retention in India per CERT-In 2022 directions [VERIFY applicability] | R1 |
| Grievance | Named contact, in-app grievance flow, response timelines per Rules | R2 |
| TRAI | No PSTN/A2P calling until counsel review (V-12) | R4 |
| Apple | 5.1.1 data collection; 5.1.3 health data (no ads/data-mining; no iCloud storage); HealthKit usage descriptions; privacy nutrition label accurate | R2 |
| Consumer protection | No outcome guarantees; accuracy claims only with evidence; auto-renewal disclosures | R2 |
| International (later) | GDPR/UK, US state health-privacy laws (e.g., consumer health data statutes) before expansion | R4 |

---

## 10. Security operations

- Logging: structured, scrubbed; no transcripts, photos, tokens or health values in logs.
- Alerts: auth anomalies, RLS policy violations (should be zero), tool-write spikes, contact-cap breaches, deletion SLA misses.
- Backups: encrypted, PITR 7 days, snapshots 30 days, restore drill quarterly.
- Pen test before R2 launch; bug-bounty email from R2.
- Incident severity matrix and on-call rota documented in the runbook.
