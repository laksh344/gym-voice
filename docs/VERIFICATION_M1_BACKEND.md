# M1 backend skeleton verification — 2026-12-09

Scope: Docker Postgres, FastAPI skeleton (health, settings, logging, problem+json),
Alembic migration 0001 and the schema behaviour tests. No auth, agent, engine, tool
or iOS code was added.

## Clean-checkout results

Tested commit `d393462` from a new clone of `feat/m1-backend-skeleton` in WSL2
Ubuntu (Python 3.13.12, uv 0.11.4) against `pgvector/pgvector:pg17` (PostgreSQL
17.12) started with `make db-up`. The clone had no virtual environment or `.env`
and remained clean after all checks.

```text
$ make backend-setup        Installed 47 packages
$ make lint                 All checks passed! 18 files already formatted
$ make backend-typecheck    0 errors, 0 warnings, 0 informations
$ make backend-test         30 passed, 17 deselected
$ make db-migrate           exit 0
$ make db-test-migrations   Schema SQL matches DATABASE_SCHEMA.md. 17 passed
$ make licence-check        Licence check passed: 46 Python dependencies
$ make hooks-check          all hooks passed; Swift skipped (no Swift source)
$ git status --short        (empty)
```

Integration tests (`make db-test-migrations`):

```text
test_migration.py::test_upgrade_downgrade_upgrade_round_trip PASSED
test_migration.py::test_schema_shape_matches_review PASSED
test_migration.py::test_every_user_owned_table_has_rls PASSED
test_migration.py::test_app_role_cannot_bypass_rls PASSED
test_schema_behaviour.py::test_01_cross_user_read_isolation PASSED
test_schema_behaviour.py::test_02_cross_user_insert_blocked_by_rls PASSED
test_schema_behaviour.py::test_03_temporal_fact_without_expiry_rejected PASSED
test_schema_behaviour.py::test_04_unconfirmed_allergy_rejected PASSED
test_schema_behaviour.py::test_05_confirmed_allergy_accepted PASSED
test_schema_behaviour.py::test_06_t2_success_without_approval_rejected PASSED
test_schema_behaviour.py::test_07_pstn_contact_rejected PASSED
test_schema_behaviour.py::test_08_deleted_fact_with_content_rejected PASSED
test_schema_behaviour.py::test_09_audit_log_is_append_only PASSED
test_schema_behaviour.py::test_10_pgvector_knn_returns_nearest_own_rows PASSED
test_schema_behaviour.py::test_11_updated_at_trigger_advances_timestamp PASSED
test_schema_behaviour.py::test_12_approval_status_and_decision_time_consistent PASSED
test_schema_behaviour.py::test_13_nutrition_target_below_1200_kcal_rejected PASSED
17 passed
```

The schema matched the review record on PostgreSQL 17: 63 tables and 50 RLS
policies (MASTER_CONTEXT section 11 recorded these on PostgreSQL 16). All checks
run as `forma_app` (NOLOGIN, no BYPASSRLS, not superuser) with `app.user_id` set.
Rejections assert the SQLSTATE and the specific constraint definition or RLS policy.

## Mutation check

To show the tests detect regressions, four rules were weakened in a throwaway copy
of the migration SQL. Exactly the matching tests failed; the other 13 passed:

| Weakened rule | Failing test |
|---|---|
| kcal floor lowered from 1,200 to 1,000 | `test_13_nutrition_target_below_1200_kcal_rejected` |
| `pstn` added to `scheduled_contacts.kind` | `test_07_pstn_contact_rejected` |
| SELECT/UPDATE/DELETE granted on `audit_events` | `test_09_audit_log_is_append_only` |
| `FORCE ROW LEVEL SECURITY` removed from `users` | `test_every_user_owned_table_has_rls` |

## Manual API run

Under uvicorn: `/health` returned 200 with an `x-request-id` header; `/health/ready`
returned 200 with the database up and 503 `application/problem+json`
(`urn:forma:problem:database-unavailable`) with the container stopped. Log lines
contained only allowlisted fields and route templates.

Testing found that httpx logs full request URLs, query strings included, at INFO.
`configure_logging` now raises the `httpx` and `httpcore` loggers to WARNING, and
a unit test covers it.

## Hosted checks

[GitHub Actions run 48231739052](https://github.com/laksh344/gym-voice/actions/runs/48231739052)
passed "Linux scaffold checks" for `d393462` on PR #3, including
`Running upgrade -> 0001_initial`, the drift check and 17 integration tests against
the Postgres service container. Check the PR's latest run after later commits.

## Review fixes (after `aa59970`)

A review of `aa59970` reproduced five issues. Each now has a regression test, and
each new test was run against the old code (`d393462`): all 11 failed there and
pass on the fix.

| # | Issue | Fix | Regression tests |
|---|---|---|---|
| P1 | Downgrade dropped every table in `public` | Drops only the tables and functions parsed from 0001's SQL, `RESTRICT`, no `CASCADE`. This also fixed a leftover `forbid_mutation()` function the old downgrade never removed | `test_downgrade_preserves_unrelated_objects`, `test_downgrade_refuses_to_cascade_into_unrelated_objects`, round trip now checks functions |
| P2 | Makefile exported DB URLs over `.env` | Makefile sets no DB settings; Settings builds URLs from the `FORMA_DB_*` values compose also reads. Shell > `.env` > defaults | `test_settings_build_database_url_from_env_file`, `test_shell_environment_overrides_env_file`, `test_make_does_not_inject_database_settings`; manual: `.env` with port 65432 → compose publishes 65432 and `make db-migrate` connects to 65432 |
| P2 | Client `X-Request-ID` logged verbatim | Request ID is always a server-generated UUID; client value ignored and replaced in the response | `test_client_request_id_is_never_used` |
| P2 | Validation `loc`/`msg` could echo input | `loc` keeps only list indexes and names declared in the app's OpenAPI schema (else `*`); `msg` and `type` come from a fixed table | `test_validation_error_redacts_client_supplied_dict_keys`, `test_validation_error_never_returns_validator_messages` |
| P2 | HTTP exception headers dropped | Problem responses keep `exc.headers` (e.g. `Allow`, `WWW-Authenticate`, `Retry-After`) | `test_http_exception_headers_are_preserved` |

After the fixes: lint clean, strict Pyright 0 errors, 36 unit/tooling tests and 19
database tests passed, licence check and hooks passed.

## Auth database layer (PR A, `feat/m1-auth-db`)

Scope: DATABASE_SCHEMA §13 and migration `0002_auth` (session families, refresh tokens,
rate-limit counters, `forma_auth`), migration grouping in the schema extractor, the
`forma_api` login role provisioned by `make db-roles`, and the runtime/migration URL split.
Decisions D-010 to D-012. The auth API itself is PR B.

Local run on WSL2 Ubuntu (Linux-filesystem clone), PostgreSQL 17.12 + pgvector in Docker:
`make lint` clean, `make backend-typecheck` 0 errors, `make backend-test` 41 passed (one new test for the
runtime/migration URL split),
`make db-migrate` applied `0001_initial -> 0002_auth`, `make db-roles` provisioned
`forma_api`, `make db-test-migrations` 38 passed (39 after the review fixes), `make licence-check` and
`make hooks-check` passed. The one pytest warning is Starlette's deprecation of
`httpx` in `TestClient`, which predates this work.

What the new database tests prove, each against the real roles:

| Property | Tests |
|---|---|
| `forma_api` can do nothing without `SET ROLE`; role and memberships are NOINHERIT, no role has BYPASSRLS | `test_api_login_role_has_no_privileges_without_set_role`, `test_roles_cannot_bypass_rls[*]`, `test_api_role_memberships_do_not_inherit` |
| `forma_auth` reads only `users (id, apple_sub, status)` and cannot reach 8 health/consent tables | `test_forma_auth_reads_only_identity_columns`, `test_forma_auth_cannot_reach_health_data[*]` |
| `forma_auth` writes only what auth needs (no DELETE, inserts only active/unrotated rows) | `test_forma_auth_writes_only_what_auth_needs` |
| `forma_auth` cannot reactivate a family, revoke for any reason but reuse, or un-rotate a token (review fix) | `test_forma_auth_cannot_reactivate_or_unrotate` |
| `forma_app` lists only its own sessions, sees no token data, and can only move its own active sessions to `revoked` for `logout`/`revoke_all` | `test_forma_app_lists_only_its_own_sessions_without_token_data`, `test_forma_app_can_only_revoke_its_own_active_sessions` |
| Session state CHECKs and the composite family/user FK | `test_session_state_constraints` |
| Downgrade to 0001 restores the 0001 catalog exactly (tables, policies, table/column grants, schema ACL, functions) | `test_0002_downgrade_restores_0001_catalog_exactly` |
| Downgrading one database leaves roles and memberships intact for every other database in the cluster | `test_downgrade_keeps_cluster_roles_and_other_databases_working` |

Testing found that `ALTER ROLE … NOINHERIT` alone is not enough on PostgreSQL 16+,
where inheritance is a property of each membership grant. `provision_roles.sql` now grants
`WITH INHERIT FALSE, SET TRUE, ADMIN FALSE`, and `test_api_role_memberships_do_not_inherit`
checks `pg_auth_members`.

Mutation checks (each edit applied to a clean tree, `make db-test-migrations` run, then
reverted):

| # | Mutation | Failing tests |
|---|---|---|
| 1 | Widen `forma_app`'s revoke policy to any status/reason | `test_forma_app_can_only_revoke_its_own_active_sessions` |
| 2 | `GRANT SELECT ON memory_facts TO forma_auth` | `test_forma_auth_cannot_reach_health_data[memory_facts]`, `test_0002_downgrade_restores_0001_catalog_exactly` |
| 3 | Provision the API login as INHERIT (role and memberships) | `test_api_login_role_has_no_privileges_without_set_role`, `test_roles_cannot_bypass_rls[<api login>-True-False]`, `test_api_role_memberships_do_not_inherit` |
| 4 | Downgrade forgets to revoke a `forma_auth` grant | `test_0002_downgrade_restores_0001_catalog_exactly` |
| 5 | Downgrade revokes every `forma_auth` membership | `test_downgrade_keeps_cluster_roles_and_other_databases_working`, `test_api_role_memberships_do_not_inherit` |
| 6 | `forma_auth` UPDATE policies back to `USING (true) WITH CHECK (true)` (review fix) | `test_forma_auth_cannot_reactivate_or_unrotate` |

### Review fixes for PR A (after `fae19cf`)

| # | Finding | Fix | Regression evidence |
|---|---|---|---|
| P1 | The test fixture re-provisioned the server-wide `forma_api` with the checkout's password, and a test hard-coded the owner `forma` | Tests provision a disposable `forma_api_test_<random>` login with a random password through the same script, then drop it. The owner name is read from the server. `provision_roles.sql` refuses the current user and privileged roles | Suite run with `FORMA_DB_APP_PASSWORD` set to a different value, then checked that the real `forma_api` password and memberships were unchanged; no test role was left behind |
| P2 | `forma_auth`'s UPDATE policies allowed every row and resulting state, so a revoked family could be reactivated | Families: `USING (status = 'active')`, `WITH CHECK (status = 'active' OR revoked_reason = 'reuse_detected')`. Tokens: `USING (rotated_at IS NULL)`, `WITH CHECK (rotated_at IS NOT NULL)` | `test_forma_auth_cannot_reactivate_or_unrotate` fails on `fae19cf`'s policies and passes now |

### Second review fixes for PR A (after `07a1e06`)

| Finding | Fix | Regression tests (fail on `07a1e06`) |
|---|---|---|
| Provisioning kept an existing login's elevated memberships; a login that was a member of the owner role could `SET ROLE` to it after provisioning | `provision_roles.sql` computes the login's direct and transitive memberships. If any role other than `forma_app`/`forma_auth` is reachable, it refuses before changing anything, and checks again after granting | `test_provisioning_refuses_a_login_with_other_memberships[direct, transitive]`, `test_provisioning_refuses_a_login_that_is_a_member_of_the_owner`; `test_provisioned_login_reaches_only_the_two_scoped_roles` |
| The test DSN builder rebuilt `host:port`, so an omitted port became `None` and IPv6 lost its brackets | Only the credentials are replaced; the host/port text is kept verbatim | `test_login_dsn_keeps_host_and_port_verbatim[...]` (omitted port, IPv6 with and without port), `test_login_dsn_quotes_credentials` |

After these fixes: `make backend-test` 46 passed, `make db-test-migrations` 43 passed.

## Auth API (PR B, `feat/m1-auth-api`)

Scope:
- Sign in with Apple verification, with a JWKS cache.
- EdDSA access tokens.
- HMAC-derived refresh tokens bound to the Idempotency-Key (D-012).
- Rotation with reuse detection, under one family-row locking strategy.
- `current_session`, which checks on every request that the session and account are still active.
- Shared Postgres rate limits (D-011).
- `POST /v1/auth/apple`, `/refresh`, `/logout`, `/revoke-all` and `GET /v1/auth/session`.

New dependencies, all on licences already allowed or approved (see `security/licence-policy.json`):
- PyJWT[crypto] (MIT).
- cryptography (`Apache-2.0 OR BSD-3-Clause`).
- httpx (BSD-3-Clause), now a runtime dependency.
- cffi (`MIT-0`), pulled in by cryptography. Approved 2026-12-10 after the PR #5 licensing review.

Local run on WSL2 Ubuntu, PostgreSQL 17.12 + pgvector in Docker:

| Check | Result |
|---|---|
| `make lint` | clean |
| `make backend-typecheck` | 0 errors |
| `make backend-test` | 101 passed |
| `make db-test-migrations` | 65 passed (74 after the review fixes) |
| `make licence-check` | passed (50 dependencies) |
| `make hooks-check` | passed |
| Race tests repeated 5 times | 7/7 each run |

The `make backend-test` count includes 60 new auth unit tests.

| Plan item | Tests |
|---|---|
| R1 locking, commit before 401 | `test_auth_concurrency.py`. Lost-update races hold the family lock from a third connection so both requests queue in a fixed order: same key gives Issued + Replayed (same token); different keys give Issued + Reused; old-token reuse racing new-token refresh and revoke-all racing refresh, in both orders, leave the family revoked and no usable token; concurrent sign-in retries create one session. `test_refresh_rotates_and_reuse_revokes_the_family_before_401` reads the revocation and audit row from a separate connection |
| R2 revoked access tokens | Logout, revoke-all and reuse detection each make a previously issued access token return 401. So do accounts that become `suspended`/`deleting`/`deleted`, which also cannot refresh or sign in. A token naming another user's session is rejected |
| R3 retry contract | Lost-response retry with the same key returns the identical refresh token, and the family stays active. A different key, a retry after the new token was used, or a retry after 48 h is reuse. The same contract holds for sign-in |
| R6 rate limits | Two app instances with separate engines share one limit; the (N+1)th request returns 429 with `Retry-After`, and the next window resets it (injected clock). Per-account sign-in limit |
| R7 18+ | `adult_declared: false` returns 403 with the database unreachable, so nothing was looked up. In the database test, no row or rate-limit counter changes. An existing account sending `false` gets 403 with no new session; omitting the field signs in |
| R8 claims | Each required claim missing, for Apple and backend tokens; wrong types (string/float/bool `exp`/`iat`, non-string or non-UUID `sub`/`sid`, non-string `nonce`/`jti`); wrong `iss`/`aud`; nonce mismatch; unknown `kid`; `alg=none`; HS256 signed with the public key; non-RS256 Apple tokens |
| Logs | Full flow under TestClient: no Apple `sub`, install ID or tokens in log output |

Mutation checks. Each edit was applied to a clean tree, the auth tests were run, and the edit was reverted:

| # | Mutation | Failing tests |
|---|---|---|
| 1 | Refresh reads the family without `FOR UPDATE` | both same-token race tests (unique-violation crashes) |
| 2 | Reuse raises a 401 inside the transaction (rolls back the revocation) | 8 (10 after the review fixes), including `…revokes_the_family_before_401` and all reuse/retry tests |
| 3 | `current_session` skips the session/account check | 8: the inactive-account, logout, revoke-all, reuse and cross-user tests |
| 4 | Sign-in without the advisory lock | `test_concurrent_sign_in_retries_create_one_session` |
| 5 | The explicit under-18 refusal is not checked before the rate limiter | the unit test with an unreachable database, and the counter test |
| 6 | Refresh replay ignores the Idempotency-Key | 5 reuse tests, including both different-key races |
| 7 | Access tokens decoded with `require=[]` | none: each claim is also rejected independently. `iss`/`aud` by PyJWT's issuer and audience checks, `sub`/`sid`/`jti` by the type checks, `exp`/`iat` by the integer clock check. The `require` list is defence in depth |

Manual run under uvicorn (`local`, synthetic Apple key, ephemeral keys, IP limit 6/min):

| Step | Result |
|---|---|
| Sign-up | 200 |
| `GET /session` | 200 |
| Refresh | 200 |
| Lost-response retry | 200, same token |
| Reuse with a new key | 401 `invalid-refresh-token` |
| Newer token after that | 401 |
| Database | family `revoked/reuse_detected`; audit `auth.user_created, auth.signed_in, auth.refresh_reuse_detected` |
| 7th refresh in the window | 429 with `Retry-After` |

The log held 21 lines and contained none of the Apple `sub`, install ID, identity token, access token or refresh tokens. The only `127.0.0.1` was uvicorn's own bind-address line.

### Review fixes for PR B (after `68bf994`)

Each new test was run against `68bf994`'s service and endpoint code; the
expired-current-token test passes on both versions. It guards against over-correcting.

| # | Finding | Fix | Regression tests (fail on `68bf994`) |
|---|---|---|---|
| P1 | A revoke-all retry from an already-revoked session revoked sessions created since | Revoke-all decides under its row locks: it runs only if the caller's session is among the locked active families. If revoke-all already revoked it, the request is a no-op (204); otherwise 401 | `test_revoke_all_retry_does_not_revoke_sessions_created_since`, `test_revoke_all_rechecks_the_caller_under_its_locks` (logout races revoke-all), `test_revoke_all_retry_is_a_no_op` |
| P2 | Predecessor expiry broke retries, and skipped reuse revocation | Expiry is checked only for the current token. A rotated predecessor always goes through the retry contract: replay, or reuse with revocation | `test_refresh_retry_survives_predecessor_expiry`; `test_expired_current_token_is_rejected_without_revoking` |
| P2 | After a refresh-key change, a replay returned 200 with an unusable token | A replay is served only if re-deriving reproduces the stored hash. Otherwise refresh returns 401 with no revocation, and sign-in becomes a fresh sign-in | `test_replay_after_refresh_key_change_never_returns_a_dead_token` (refresh and sign-in) |
| P2 | Replays advertised a full 30-day lifetime | `refresh_expires_in` comes from the stored `expires_at`. Expired replay candidates are never replayed | `test_replayed_tokens_report_their_remaining_lifetime`, `test_expired_replay_candidates_are_not_replayed` |

Added mutation checks:

| # | Mutation | Failing tests |
|---|---|---|
| 8 | Revoke-all does not re-check the caller under its locks | the three revoke-all tests above |
| 9 | Replay skips the stored-hash comparison | `test_replay_after_refresh_key_change_never_returns_a_dead_token` |
| 10 | Expiry checked before the rotated-predecessor path (the old order) | `test_refresh_retry_survives_predecessor_expiry`, `test_expired_replay_candidates_are_not_replayed` |
| 11 | Response reports the configured lifetime instead of the stored one | `test_replayed_tokens_report_their_remaining_lifetime` |

Mutations 1–6 still fail their tests after the fixes. Mutation 7 still survives, for the reason given above.

### Second review fixes for PR B (after `d5f021e`)

Each new test was run against `d5f021e`'s service and endpoint code: all 5 fail there.

| # | Finding | Fix | Regression tests (fail on `d5f021e`) |
|---|---|---|---|
| P2 | An instance whose clock was behind the issuer's hit the `rotated_at >= issued_at` CHECK and returned 500 | Rotation stamps `rotated_at = GREATEST(:now, issued_at)`. Expiry and the retry window still use the instance's own clock | `test_refresh_on_an_instance_with_a_slower_clock` (two app instances, one 5 s behind; failed with `CheckViolationError`) |
| P2 | Suspended, deleting and deleted accounts passed the logout/revoke-all session check through the retry exceptions | `session_is_valid` checks the account before any retry exception. Logout and revoke-all re-read the account (`FOR SHARE`) inside their transaction and return 401 if it is no longer active | `test_inactive_accounts_cannot_logout_or_revoke_all[suspended,deleting,deleted]`, `test_logout_and_revoke_all_recheck_the_account_in_their_transaction` |

Added mutation checks:

| # | Mutation | Failing tests |
|---|---|---|
| 12 | Rotation stamped with the refreshing instance's clock only | `test_refresh_on_an_instance_with_a_slower_clock` |
| 13 | Logout/revoke-all skip the account check (per request and in the transaction) | 7: both inactive-account tests (all statuses) and the in-transaction recheck |

Mutations 1–11 still give the same results after these fixes.

| Check | Result |
|---|---|
| `make backend-test` | 106 passed |
| `make db-test-migrations` | 83 passed |

## Audit log (PR C, `feat/m1-audit`)

Migration 0003_audit (DATABASE_SCHEMA §14, D-014) and the typed event registry
(`backend/app/audit/`). The five auth events now go through the registry with unchanged
metadata. The local dev database was upgraded 0002 → 0003 with `make db-migrate`.

| Check | Result |
|---|---|
| `make lint` | clean |
| `make backend-typecheck` | 0 errors |
| `make backend-test` | 124 passed (18 new registry tests) |
| `make db-test-migrations` | 101 passed (17 new audit tests; the downgrade test now covers 0002 and 0003, with constraints in the catalog snapshot) |
| `make licence-check` | passed (no new dependencies) |
| `make hooks-check` | passed |

| Plan item | Tests |
|---|---|
| Scoped inserts | `forma_app` inserts as user/agent/system for the session's user; another user, NULL user, `admin`, or no session user are rejected by RLS. `forma_auth` inserts `auth.*` only, for a named user, as user/system |
| Shape checks | 8 malformed action names, 4 non-object metadata values, and metadata over 2 KiB are rejected by named CHECKs |
| Append-only | UPDATE, DELETE and SELECT are denied to both roles |
| Typed registry | Plain `str`, `str \| None`, length-only `str`, dict, list, nested model and float fields are refused at class definition; enums, `Literal`, bool, int, UUID and pattern-constrained strings are accepted. Bad or duplicate action names, missing actor types, extra or wrongly typed payload keys, a disallowed actor type, an `entity_id` on an event without an entity type, and unregistered events are refused |
| Auth regression | All auth API, race and privilege tests pass with the same audit rows |

Mutation checks:

| # | Mutation | Failing tests |
|---|---|---|
| 1 | 0001's unscoped `WITH CHECK (true)` policy instead of the two scoped ones | the three scoping tests |
| 2 | Registry accepts any field type | all 7 refused-field cases |
| 3 | No action-format CHECK | all 8 malformed-action cases |

### Review fixes for PR C (after `08a0f1d`)

The new DB tests were run against `08a0f1d`'s app and migrations: all 7 fail there.

| # | Finding | Fix | Regression tests |
|---|---|---|---|
| P2 | `actor_id`/`entity_id` accepted arbitrary strings; a metadata `pattern='.*'` passed the registry | `record` no longer takes an actor id: user events use the user's id, system events a fixed lower-case `system_actor` checked at registration. `entity_id` must be a UUID, and is required exactly when the event has an entity type. String metadata must use a reviewed pattern (`app/audit/formats.py`). In the database, both roles' policies require a user actor's id to equal `user_id`, and CHECKs restrict `actor_id` to a UUID or short lower-case name and `entity_id` to a UUID | `test_user_actor_must_be_the_rows_user`, `test_identifiers_are_not_free_text` (5 cases), and unit tests for match-anything/unreviewed patterns, missing or free-text system actors, admin events, and string or missing entity and user ids |
| P2 | A populated upgrade failed: an undotted legacy action blocked 0003 | 0003's CHECKs are `NOT VALID`: enforced for every new row, while rows written earlier stay exactly as recorded (audit evidence is append-only) | `test_0003_upgrade_keeps_existing_audit_evidence`: five legacy rows that break each new rule survive the upgrade unchanged, the CHECKs are present but not validated, a new bad row is refused, and downgrade/upgrade still works |

Local run: lint clean, pyright 0 errors, 126 unit / 108 DB passed.

## Consent centre (PR D, `feat/m1-consent`)

Migration 0004_consent (DATABASE_SCHEMA §15), `backend/app/consent/` (purposes, notices,
service), `GET/POST /v1/consents` and `GET /v1/consents/notices/{purpose}` (D-013). The
local dev database was upgraded 0003 → 0004 with `make db-migrate`.

The 14 English notices are **engineering drafts** (`status: draft`). Outside
local/test/ci the API refuses to start until they are approved; Hindi is not written yet.

| Check | Result |
|---|---|
| `make lint` | clean |
| `make backend-typecheck` | 0 errors |
| `make backend-test` | 150 passed (26 new consent rule tests) |
| `make db-test-migrations` | 130 passed (28 new consent tests, and the 0004 downgrade restores 0003's catalog exactly) |
| `make licence-check` | passed (no new dependencies) |
| `make hooks-check` | passed |

| Plan item | Tests |
|---|---|
| History can't be rewritten | `forma_app` appends and closes its own rows. It cannot change `granted`, `purpose`, `notice_version` or `granted_at`, delete, reopen or re-close a row, insert a closed row or another user's row, or see others' rows. One open row per purpose; notice-version format and close-after-decide CHECKs. Account deletion still cascades |
| Supersede chain and audit | Grant, retry (no second row), withdraw (old row closed, new row, both audited with the record id and only purpose/notice/source metadata); a first refusal is `consent.declined` |
| Notices | All 14 load and match their pinned hashes; an edited text, a missing purpose, duplicate versions, no English text and a bad status are refused; CRLF checkouts hash the same. Grants on a stale notice get 409 with the current version and write nothing (also inside a mixed batch) |
| Dependencies | A dependent alone gets 422 `consent-dependency`; with its parent in the same batch it succeeds; granting a dependent while withdrawing its parent is refused; withdrawing a parent withdraws granted dependents, audited with `cascaded_from` |
| Re-consent | A material notice makes `reconsent_required` true and `require_consent` false until the user grants the new version; a non-material one doesn't. `require_consent` also needs every parent purpose |
| Source and validation | `voice` gets 422 `consent-source-not-allowed`; duplicate purposes, an empty batch, an unknown source and a non-boolean `granted` get 422; none writes a row |
| Release gate | Draft notices refuse `staging`/`production` (including `create_app`), and are allowed in local/test/ci |
| Access | No session: 401. Suspended, deleting and deleted accounts: 401 with nothing written. Another user's grants are invisible |
| Concurrency | A grant and a withdrawal queued behind the per-user lock, in both orders, end with exactly one open row, matching the later request |

Mutation checks (each applied to a clean tree; consent tests run; reverted):

| # | Mutation | Failing tests |
|---|---|---|
| 1 | No per-user advisory lock | both race orders |
| 2 | Parent withdrawal doesn't cascade | the API and unit cascade tests |
| 3 | Grants skip the notice-version check | outdated-notice, material re-consent and the unit notice test |
| 4 | UPDATE policy lets rows be reopened | `test_app_cannot_rewrite_consent_history` |
| 5 | `require_consent` ignores parent purposes | `test_require_consent_checks_purpose_parents_and_notices` |
| 6 | Drafts served in production | both deployed-environment tests and the `create_app` test |
| 7 | `forma_app` keeps UPDATE/DELETE | `test_app_cannot_rewrite_consent_history` |

Manual run under uvicorn (`local`, synthetic Apple key):

| Step | Result |
|---|---|
| Sign-up | 200 |
| `GET /v1/consents` | 200, 14 purposes, all null |
| `GET /v1/consents/notices/memory` | 200, version `2026-12-11.1`, `draft` |
| Grant memory, then retry | 200, 200; one row |
| Stale notice | 409 `notice-outdated`, current version returned |
| `transcript_retention` alone | 422 `consent-dependency`, requires `voice_processing` |
| Grant calls + recording, withdraw calls | 200, 200; both now false |
| Source `voice` | 422 `consent-source-not-allowed` |
| Audit | `consent.granted` ×3, `consent.withdrawn:voip_calls`, `consent.withdrawn:call_recording` with `cascaded_from` |

The log held 20 lines and contained none of the Apple `sub`, install ID, identity token,
access token or user ID.

### Review fixes for PR D (after `7da9884`)

Reviewed: `7da9884`. Fixed: `ac20dcd`. The fixes landed in three commits:

- `ba1fba3`: the review fixes. It sits on `1149246`, which merges PR C's fixes (`255977d`).
- `83ddca1`: replacement rows start at the superseded row's close. Found by the follow-up test for mutation 21.
- `ac20dcd`: a stricter timestamp test.

`ac20dcd` has the same app and migration code as `83ddca1`.

| # | Finding | Fix | Regression tests |
|---|---|---|---|
| P1 | A delayed retry re-applied an old grant after a withdrawal; `Idempotency-Key` was ignored | `POST /v1/consents` requires a UUID `Idempotency-Key`. In the same transaction as the change, `idempotency_records` stores the key, the request's SHA-256 and the reply, scoped to the user. A matching retry within 48 h replays the stored reply (`Idempotent-Replayed: true`). A different body gets 422 `idempotency-key-reused`, and an expired key gets 422 `idempotency-key-expired`. Neither re-executes. Refusals (4xx) are stored and replayed too. 5xx replies are not stored, so a retry after the cause is fixed applies | `test_delayed_retry_never_restores_withdrawn_consent` (checks first that the withdrawal stands), `test_a_key_is_bound_to_its_request`, `test_keys_are_scoped_to_their_user`, `test_expired_keys_are_never_re_executed`, `test_refusals_are_replayed_too`, `test_unpublished_notice_refusal_is_not_stored_under_the_key`, `test_changes_need_an_idempotency_key`, `test_concurrent_retries_apply_once`, `test_idempotency_replies_are_private_and_append_only` |
| P1 | Authorization could end (suspension, logout, revocation) before the consent write committed | The change transaction locks the user row, then the calling session family, `FOR SHARE`, and requires both active. A revocation either commits first (the change is refused with 401) or waits for the change | `test_authorization_ending_mid_request_refuses_the_change` (account suspended, session revoked), `test_a_change_in_flight_holds_off_revocation` |
| P2 | `require_consent()` did not serialize protected work with a withdrawal | Changes take the user's consent advisory lock exclusively. `require_consent(conn, user_id, *purposes)` takes it shared and holds it until commit. The contract for external side effects is documented in DEVELOPMENT.md | `test_withdrawal_waits_for_protected_work_in_flight`, `test_protected_work_after_a_withdrawal_sees_it`, `test_racing_changes_serialize_per_user` (both orders) |
| P2 | Transaction-start timestamps could block a withdrawal (close-after-decide CHECK) | One `clock_timestamp()` is taken after the lock and the reads. If the database clock stepped back behind the open row's decision, the change takes effect at that decision's time: the close is clamped, and the replacement row starts exactly at the close | `test_a_transaction_that_started_earlier_can_still_withdraw` (stamped strictly after the grant it supersedes), `test_a_clock_step_back_keeps_each_history_ordered` (future-dated open row withdrawn and re-granted; all rows kept, each close equals the next row's start, audit ids match) |
| P2 | Instances running different app versions enforced different notices | `consent_notice_versions` is the published catalog. It is written only by the owner (`make db-notices`, a deploy step), is immutable (trigger and privileges), and drafts are publishable only in local/test/ci. Every instance enforces the published catalog. An instance without the current text answers the notice request with 503 rather than other text | `test_every_instance_enforces_the_published_notice`, `test_minor_notice_change_keeps_consent`, `test_published_notices_are_immutable`, `test_drafts_are_published_only_in_development`, `test_app_reads_but_never_writes_published_notices`, unit catalog tests |
| P2 | New dependent grants accepted a parent that needs re-consent | A dependent needs each parent to be *effective*: granted in the same batch, or an existing grant on a notice that still counts | `test_dependent_needs_a_parent_that_still_counts` (API and unit: material bump, renewed in the batch, minor bump, legacy version) |
| P2 | A populated upgrade failed: legacy rows blocked 0004's CHECKs | 0004's new CHECKs are `NOT VALID`: enforced for new rows, while existing evidence is kept as recorded | `test_0004_upgrade_keeps_existing_consent_evidence` |

**`ac20dcd`'s tests against each version.** Each run uses the code and migrations from the commit named, and the test files from `ac20dcd`. `7da9884` has no notice publishing, so on that run the publishing fixture is a no-op.

| Test module | `7da9884` (reviewed) | `ba1fba3` (first fix) | `ac20dcd` (fixed) |
|---|---|---|---|
| unit `test_consent_rules` (29) | **import error** (`NoticeCatalog` doesn't exist) | 29 passed | 29 passed |
| `test_consent_api` (30) | 17 passed, 13 failed | 29 passed, 1 failed (clock step-back) | 30 passed |
| `test_consent_service` (11) | **import error** (`app.consent.publish` doesn't exist) | 11 passed | 11 passed |
| `test_consent_privileges` (8) | 6 passed, 2 failed | 8 passed | 8 passed |
| `test_migration` (15) | 10 passed, 5 failed | 15 passed | 15 passed |

The import errors are not behavioural results. The tests for the authorization and locking findings, and the unit dependency test, cannot run against `7da9884`. For those findings, the evidence is the mutation checks below: undoing each fix in `ac20dcd` turns them red.

Failing on `7da9884` because of a reviewed bug (regression coverage):

| Test | On `7da9884` |
|---|---|
| `test_delayed_retry_never_restores_withdrawn_consent` | The delayed retry restored consent: `granted` was `True` after the withdrawal |
| `test_a_key_is_bound_to_its_request` | 200, not 422: a different body under the same key was executed |
| `test_refusals_are_replayed_too` | 200, not 422: the refused request was executed on retry |
| `test_changes_need_an_idempotency_key` | 200, not 400 |
| `test_a_clock_step_back_keeps_each_history_ordered` | 500: `consent_records_closed_after_decided` CHECK violation, so the user could not withdraw |
| `test_every_instance_enforces_the_published_notice` | The newer instance demanded re-consent before the notice was published |
| `test_minor_notice_change_keeps_consent` | 409: the instance enforced its own registry |
| `test_0004_upgrade_keeps_existing_consent_evidence` | The upgrade failed on `consent_records_notice_version_format` |

Failing on `7da9884` only because the feature or test setup is new (extra safeguards, not regressions):

- `test_expired_keys_are_never_re_executed` and the two new privilege tests: their tables don't exist.
- `test_published_notices_are_immutable` and `test_drafts_are_published_only_in_development`: there is no publishing.
- `test_unpublished_notice_refusal_is_not_stored_under_the_key`: 200, because old code reads notices from the instance, so "unpublished" can't happen.
- `test_notices_are_served_by_purpose`: the test calls the new `text()` signature.
- API `test_dependent_needs_a_parent_that_still_counts`: it stops at an earlier 409 from per-instance notices.
- Migration round trip, schema shape and `downgrade_restores[0004_consent]`: the table counts include the two new tables.
- `test_0003_upgrade_keeps_existing_audit_evidence`: this is PR C's regression test, and `7da9884` predates `255977d`.

Passing on both `7da9884` and `ac20dcd` (33 tests; they guard existing behaviour):

- API (17): initial state; grant/retry/withdraw with audit; first refusal; keys scoped per user; outdated notice; dependent needs its parent; parent withdrawal cascades; 5 invalid requests; users see only their own consent; 3 inactive-account cases; no session.
- All 6 original privilege tests.
- 10 migration/RLS tests: downgrade preserves unrelated objects and refuses to cascade; RLS on every user-owned table; 3 roles-cannot-bypass-RLS cases; NOINHERIT memberships; catalog restore for 0002 and 0003; cluster roles kept.

**Mutation checks on `ac20dcd`'s code.** Each check applies one edit, runs the 93 consent and migration tests, then reverts. 1–7 are from the original PR and still caught. After the full 25-mutation run, one test was made stricter; mutation 14 was then rerun and caught. The others are unaffected.

| # | Mutation | Failing tests |
|---|---|---|
| 8 | Stored key ignored | delayed retry, key bound, expiry, refusals replayed, concurrent retries |
| 9 | Key not bound to its request body | `test_a_key_is_bound_to_its_request` |
| 10 | Expired keys replayed | `test_expired_keys_are_never_re_executed` |
| 11, 23 | Account not re-checked / not locked `FOR SHARE` | `authorization_ending_mid_request[account suspended]` (23 also `a_change_in_flight_holds_off_revocation`) |
| 12, 24 | Session not re-checked / not locked `FOR SHARE` | `authorization_ending_mid_request[session revoked]` |
| 13 | `require_consent` takes no shared lock | both protected-work tests |
| 14 | Transaction-start `now()` instead of `clock_timestamp()` | `test_a_transaction_that_started_earlier_can_still_withdraw` |
| 15 | The notice endpoint trusts the instance's registry | `test_every_instance_enforces_the_published_notice` |
| 16, 17 | Publishing may change a published version; the immutability trigger is dropped | `test_published_notices_are_immutable` |
| 18 | A parent that needs re-consent still counts | the API and unit dependency tests |
| 19, 20 | 0004's CHECKs validated against legacy rows | `test_0004_upgrade_keeps_existing_consent_evidence` |
| 21 | Close time not clamped to the row's decision | `test_a_clock_step_back_keeps_each_history_ordered` (500) |
| 22 | 5xx replies stored under the key | `test_unpublished_notice_refusal_is_not_stored_under_the_key` |
| 25 | Replacement row starts at the clock time, not at the close | `test_a_clock_step_back_keeps_each_history_ordered` |

Result: 25 of 25 caught; none survived.

**Manual run on a disposable database.** A new database was created in the local Postgres container, migrated to 0004 with `make db-migrate`, and given roles with `make db-roles`. Notices were published mid-run with `make db-notices`. The app ran under uvicorn (`local`, synthetic Apple key). The database was dropped afterwards.

| Step | Result |
|---|---|
| Sign-up; `GET /v1/consents` | 200; 14 purposes, all null |
| Notice before publishing | 503 `notice-unpublished` |
| Grant memory with key K0 before publishing | 503 `notice-unpublished`; 0 idempotency records |
| `make db-notices`, then the same K0 and body | 200, memory granted, not a replay |
| Withdraw; grant on the published notice; retry with a new key | 200, 200, 200; 3 rows for memory |
| Stale notice | 409 `notice-outdated`, current version returned |
| `transcript_retention` alone | 422 `consent-dependency`, requires `voice_processing` |
| Grant calls + recording; withdraw calls | 200, 200; both false |
| Grant calendar with key K; withdraw; delayed retry with K | 200, 200; 200 `Idempotent-Replayed: true`, and calendar **stays false** |
| K with a different body; no key; source `voice` | 422 `idempotency-key-reused`; 400 `idempotency-key-required`; 422 `consent-source-not-allowed` |
| Audit | 9 consent events, including `consent.withdrawn:call_recording` with `cascaded_from` `voip_calls` |

The log held 30 lines and contained none of the Apple `sub`, install ID, identity token, access token or user ID.

Local run on `ac20dcd`:

- `make lint`: clean.
- `make backend-typecheck` (pyright): 0 errors.
- `make backend-test`: 155 unit tests passed.
- `make db-test-migrations`: 159 DB tests passed.
- `make licence-check` and `make hooks-check`: passed.

### Third review fixes for PR D (after `13b23a7`)

Reviewed: `13b23a7`. Fixed: `b50029c`.

| # | Finding | Fix | Regression tests |
|---|---|---|---|
| P2 | A historical draft blocked publishing: with draft V1 kept and an approved V2 added, the startup gate passed but `make db-notices` refused V1 before publishing V2 into a new production database | Outside local/test/ci, publishing refuses up front if any purpose's *current* version is a draft, so nothing is published. Otherwise it skips older drafts, which were never live there | `test_historical_drafts_do_not_block_an_approved_rollout`: all 14 V2s are published and no drafts; a rerun is a no-op; the app grants on V2 and refuses V1. `test_drafts_are_published_only_in_development` now also checks that a refused publish writes nothing |
| P2 | Audit timestamps could reverse a grant and a withdrawal: consent events took the transaction-start `now()` | `audit.record()` takes an optional `occurred_at` (default unchanged). Consent passes the decision time, so each event's `occurred_at` equals its row's `granted_at` | `occurred_at` is checked in `test_a_transaction_that_started_earlier_can_still_withdraw`, `test_a_clock_step_back_keeps_each_history_ordered` and `test_grant_retry_and_withdraw_are_recorded_and_audited` |
| P2 | A legacy withdrawal was listed as never asked: a pre-0004 closed row with no open successor gave `granted: null` | Listing reads each purpose's open row or, failing that, its latest closed row, and reports it as withdrawn. `granted` is false and `decided_at` is the close; `source` and `notice_version` are null because they weren't stored. `require_consent` still reads open rows only. Deciding treats the purpose as off, so re-sending "off" is a no-op, and a later decision starts no earlier than the close | `test_a_legacy_withdrawal_is_listed_as_withdrawn` (closed earlier; clock stepped back), and `test_0004_upgrade_keeps_existing_consent_evidence`, which now asserts withdrawn rather than `null`, permission denied, and "off" a no-op |

`b50029c`'s 96 consent and migration tests against each version:

| | `13b23a7` (reviewed) | `b50029c` (fixed) |
|---|---|---|
| Passed | 89 | 96 |
| Failed | 7 | 0 |

The 7 failures on `13b23a7` are all for the reviewed bugs:

- The rollout test raises `NoticeError: memory 2026-12-11.1 is a draft; refusing in production`.
- The three audit-time tests get transaction-start times that differ from the decision times.
- The three legacy-withdrawal tests (two API cases and the migration test) get `granted: None` rather than `False`.

The other 89 pass on both versions.

**Mutation checks:** all 30 run on `b50029c`'s code; all 30 caught, none survived. Mutations 1–25 are as listed above, and still caught.

| # | Mutation | Failing tests |
|---|---|---|
| 26 | Historical drafts refused when publishing | `test_historical_drafts_do_not_block_an_approved_rollout` |
| 27 | Audit rows stamped at transaction start | the three audit-time tests |
| 28 | Listing reads open rows only | both legacy-withdrawal API cases and `test_0004_upgrade_keeps_existing_consent_evidence` |
| 29 | A legacy withdrawal counts as the current grant when deciding | the same three |
| 30 | A new decision may predate the legacy close | `test_a_legacy_withdrawal_is_listed_as_withdrawn[clock stepped back]` |

Local run on `b50029c`:

- `make lint`: clean.
- `make backend-typecheck` (pyright): 0 errors.
- `make backend-test`: 155 unit tests passed.
- `make db-test-migrations`: 162 DB tests passed.
- `make licence-check` and `make hooks-check`: passed.

## Remaining scope

The tool gateway, agent runtime, engines, agent evaluations and iOS tests are
not implemented. Apple bundle/Services IDs are configuration only, set once the developer
account exists. Abandoned rate-limit buckets are removed only on write. The hourly sweep
in DATABASE_SCHEMA §12 belongs with the scheduler.
