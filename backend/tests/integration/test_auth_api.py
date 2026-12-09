"""Auth API end to end, as forma_api against a migrated database (plan R1-R3, R6, R7).

The app runs under TestClient; checks read the database from a separate owner
connection, so they see only committed state. All identities are synthetic.
"""

import asyncio
import base64
import hashlib
import secrets
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.main import create_app
from app.settings import AuthRateLimits, RateLimit, Settings

pytestmark = pytest.mark.integration


class Clock:
    def __init__(self) -> None:
        self.offset = timedelta(0)

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.offset


def query(dsn: str, sql: str, *args: Any) -> list[asyncpg.Record]:
    async def run() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(dsn)
        try:
            return await conn.fetch(sql, *args)
        finally:
            await conn.close()

    return asyncio.run(run())


class Api:
    def __init__(self, client: TestClient, apple: Any, clock: Clock) -> None:
        self.client = client
        self.apple = apple
        self.clock = clock

    def sign_in(
        self,
        sub: str,
        install: uuid.UUID,
        key: uuid.UUID | None = None,
        *,
        adult: bool | None = True,
        nonce: str = "raw-nonce-0123456789",
    ) -> Any:
        body: dict[str, Any] = {
            "identity_token": self.apple.token(sub, nonce, now=self.clock().timestamp()),
            "nonce": nonce,
            "install_id": str(install),
        }
        if adult is not None:
            body["adult_declared"] = adult
        return self.client.post(
            "/v1/auth/apple", json=body, headers={"Idempotency-Key": str(key or uuid.uuid4())}
        )

    def refresh(self, token: str, install: uuid.UUID, key: uuid.UUID | None = None) -> Any:
        return self.client.post(
            "/v1/auth/refresh",
            json={"refresh_token": token, "install_id": str(install)},
            headers={"Idempotency-Key": str(key or uuid.uuid4())},
        )

    def call(self, method: str, path: str, access: str) -> Any:
        return self.client.request(method, path, headers={"Authorization": f"Bearer {access}"})


@pytest.fixture
def api_settings(
    migrated_dsn: str, as_api_login: Callable[[str], str], auth_key_settings: dict[str, Any]
) -> Callable[..., Settings]:
    url = as_api_login(migrated_dsn).replace("postgresql://", "postgresql+asyncpg://", 1)

    def build(**overrides: Any) -> Settings:
        values: dict[str, Any] = {
            "env": "test",
            "database_url": SecretStr(url),
            **auth_key_settings,
            **overrides,
        }
        return Settings(_env_file=None, **values)

    return build


@pytest.fixture
def api(api_settings: Callable[..., Settings], apple: Any) -> Iterator[Api]:
    clock = Clock()
    app = create_app(api_settings(), apple_keys=apple.keys, clock=clock)
    with TestClient(app) as client:
        yield Api(client, apple, clock)


def _family_of(dsn: str, refresh_token: str) -> asyncpg.Record:
    rows = query(
        dsn,
        "SELECT f.id, f.status, f.revoked_reason, f.current_generation FROM auth_session_families f"
        " JOIN auth_refresh_tokens t ON t.family_id = f.id WHERE t.token_hash = $1",
        hashlib.sha256(refresh_token.encode()).digest(),
    )
    assert len(rows) == 1
    return rows[0]


def _audit(dsn: str, action: str, entity_id: uuid.UUID | None = None) -> list[asyncpg.Record]:
    return query(
        dsn,
        "SELECT user_id, actor_type, metadata::text AS metadata FROM audit_events"
        " WHERE action = $1 AND ($2::text IS NULL OR entity_id = $2)",
        action,
        None if entity_id is None else str(entity_id),
    )


# --- sign-in and the 18+ declaration (R7) ---


def test_sign_up_issues_tokens_and_audits_without_identifiers(
    api: Api, migrated_dsn: str, sub_factory: Callable[[], str]
) -> None:
    sub, install = sub_factory(), uuid.uuid4()
    response = api.sign_in(sub, install)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    tokens = response.json()
    assert tokens["token_type"] == "Bearer" and tokens["expires_in"] == 900
    session = api.call("GET", "/v1/auth/session", tokens["access_token"])
    assert session.status_code == 200
    user_id = uuid.UUID(session.json()["user_id"])
    family = _family_of(migrated_dsn, tokens["refresh_token"])
    assert session.json()["session_id"] == str(family["id"])
    assert family["status"] == "active" and family["current_generation"] == 0

    users = query(migrated_dsn, "SELECT id, adult_declared_at FROM users WHERE apple_sub = $1", sub)
    assert users[0]["id"] == user_id and users[0]["adult_declared_at"] is not None
    created = query(
        migrated_dsn,
        "SELECT action, metadata::text AS metadata FROM audit_events WHERE user_id = $1"
        " ORDER BY id",
        user_id,
    )
    assert [row["action"] for row in created] == ["auth.user_created", "auth.signed_in"]
    assert all(sub not in row["metadata"] for row in created)


def test_new_account_needs_an_explicit_adult_declaration(
    api: Api, migrated_dsn: str, sub_factory: Callable[[], str]
) -> None:
    counters = "SELECT count(*) AS n, coalesce(sum(hits), 0) AS hits FROM auth_rate_limits"
    for adult in (False, None):
        before = query(migrated_dsn, counters)[0]
        sub = sub_factory()
        response = api.sign_in(sub, uuid.uuid4(), adult=adult)
        assert response.status_code == 403
        assert response.json()["type"] == "urn:forma:problem:adult-declaration-required"
        assert "access_token" not in response.text
        assert query(migrated_dsn, "SELECT 1 FROM users WHERE apple_sub = $1", sub) == []
        after = query(migrated_dsn, counters)[0]
        if adult is False:
            # Refused before anything touched the database, even a rate-limit counter.
            assert tuple(after) == tuple(before)
        else:
            assert after["hits"] - before["hits"] == 2  # counted: one IP + one account hit


def test_existing_account_explicit_under_18_is_refused_omitted_signs_in(
    api: Api, migrated_dsn: str, sub_factory: Callable[[], str]
) -> None:
    sub = sub_factory()
    assert api.sign_in(sub, uuid.uuid4()).status_code == 200
    families = (
        "SELECT count(*) AS n FROM auth_session_families f"
        " JOIN users u ON u.id = f.user_id WHERE u.apple_sub = $1"
    )
    assert query(migrated_dsn, families, sub)[0]["n"] == 1

    refused = api.sign_in(sub, uuid.uuid4(), adult=False)
    assert refused.status_code == 403 and "access_token" not in refused.text
    assert query(migrated_dsn, families, sub)[0]["n"] == 1

    assert api.sign_in(sub, uuid.uuid4(), adult=None).status_code == 200
    assert query(migrated_dsn, families, sub)[0]["n"] == 2


@pytest.mark.parametrize("status", ["suspended", "deleting", "deleted"])
def test_inactive_accounts_cannot_sign_in_refresh_or_use_access_tokens(
    api: Api, migrated_dsn: str, sub_factory: Callable[[], str], status: str
) -> None:
    """R2: an access token issued before the account changed status stops working."""
    sub, install = sub_factory(), uuid.uuid4()
    tokens = api.sign_in(sub, install).json()
    query(migrated_dsn, "UPDATE users SET status = $1 WHERE apple_sub = $2", status, sub)

    assert api.call("GET", "/v1/auth/session", tokens["access_token"]).status_code == 401
    assert api.refresh(tokens["refresh_token"], install).status_code == 401
    refused = api.sign_in(sub, uuid.uuid4())
    assert refused.status_code == 403
    assert refused.json()["type"] == "urn:forma:problem:account-inactive"


# --- rotation, reuse detection, commit before 401 (R1) ---


def test_refresh_rotates_and_reuse_revokes_the_family_before_401(
    api: Api, migrated_dsn: str, sub_factory: Callable[[], str]
) -> None:
    install = uuid.uuid4()
    first = api.sign_in(sub_factory(), install).json()
    second = api.refresh(first["refresh_token"], install)
    assert second.status_code == 200
    rotated = second.json()
    assert rotated["refresh_token"] != first["refresh_token"]
    family = _family_of(migrated_dsn, rotated["refresh_token"])
    assert family["current_generation"] == 1

    reused = api.refresh(first["refresh_token"], install)  # an old token, new request
    assert reused.status_code == 401
    assert reused.json()["type"] == "urn:forma:problem:invalid-refresh-token"
    # Read back from a separate connection: the revocation and its audit row committed.
    after = _family_of(migrated_dsn, rotated["refresh_token"])
    assert (after["status"], after["revoked_reason"]) == ("revoked", "reuse_detected")
    events = _audit(migrated_dsn, "auth.refresh_reuse_detected", family["id"])
    assert len(events) == 1 and events[0]["actor_type"] == "system"
    # The legitimate newer token is now dead too, as is its access token.
    assert api.refresh(rotated["refresh_token"], install).status_code == 401
    assert api.call("GET", "/v1/auth/session", rotated["access_token"]).status_code == 401


def test_install_id_mismatch_is_rejected_without_revoking(
    api: Api, migrated_dsn: str, sub_factory: Callable[[], str]
) -> None:
    install = uuid.uuid4()
    tokens = api.sign_in(sub_factory(), install).json()
    assert api.refresh(tokens["refresh_token"], uuid.uuid4()).status_code == 401
    assert _family_of(migrated_dsn, tokens["refresh_token"])["status"] == "active"
    assert api.refresh(tokens["refresh_token"], install).status_code == 200


# --- lost responses and the retry contract (R3, D-012) ---


def test_refresh_retry_after_lost_response_returns_the_same_token(
    api: Api, migrated_dsn: str, sub_factory: Callable[[], str]
) -> None:
    install, key = uuid.uuid4(), uuid.uuid4()
    original = api.sign_in(sub_factory(), install).json()["refresh_token"]
    lost = api.refresh(original, install, key).json()  # the client never sees this
    retried = api.refresh(original, install, key)
    assert retried.status_code == 200
    assert retried.json()["refresh_token"] == lost["refresh_token"]
    family = _family_of(migrated_dsn, lost["refresh_token"])
    assert family["status"] == "active" and family["current_generation"] == 1
    # The new token works normally.
    assert api.refresh(lost["refresh_token"], install).status_code == 200


def test_refresh_retry_with_a_different_key_is_reuse(
    api: Api, migrated_dsn: str, sub_factory: Callable[[], str]
) -> None:
    install = uuid.uuid4()
    original = api.sign_in(sub_factory(), install).json()["refresh_token"]
    issued = api.refresh(original, install, uuid.uuid4()).json()["refresh_token"]
    assert api.refresh(original, install, uuid.uuid4()).status_code == 401
    assert _family_of(migrated_dsn, issued)["revoked_reason"] == "reuse_detected"


def test_refresh_retry_after_the_new_token_was_used_is_reuse(
    api: Api, migrated_dsn: str, sub_factory: Callable[[], str]
) -> None:
    install, key = uuid.uuid4(), uuid.uuid4()
    original = api.sign_in(sub_factory(), install).json()["refresh_token"]
    issued = api.refresh(original, install, key).json()["refresh_token"]
    assert api.refresh(issued, install).status_code == 200
    assert api.refresh(original, install, key).status_code == 401
    assert _family_of(migrated_dsn, issued)["status"] == "revoked"


def test_refresh_retry_after_the_replay_window_is_reuse(
    api: Api, migrated_dsn: str, sub_factory: Callable[[], str]
) -> None:
    install, key = uuid.uuid4(), uuid.uuid4()
    original = api.sign_in(sub_factory(), install).json()["refresh_token"]
    issued = api.refresh(original, install, key).json()["refresh_token"]
    api.clock.offset = timedelta(hours=48, minutes=1)
    assert api.refresh(original, install, key).status_code == 401
    assert _family_of(migrated_dsn, issued)["status"] == "revoked"


def test_sign_in_retry_after_lost_response_returns_the_same_session(
    api: Api, migrated_dsn: str, sub_factory: Callable[[], str]
) -> None:
    sub, install, key = sub_factory(), uuid.uuid4(), uuid.uuid4()
    lost = api.sign_in(sub, install, key).json()
    retried = api.sign_in(sub, install, key)
    assert retried.status_code == 200
    assert retried.json()["refresh_token"] == lost["refresh_token"]
    assert _family_of(migrated_dsn, lost["refresh_token"])["status"] == "active"
    # A different key is simply a new sign-in (a new session), not a retry.
    other = api.sign_in(sub, install).json()["refresh_token"]
    assert (
        _family_of(migrated_dsn, other)["id"]
        != _family_of(migrated_dsn, lost["refresh_token"])["id"]
    )

    # Once the first refresh token has been used, the same retry is reuse.
    assert api.refresh(lost["refresh_token"], install).status_code == 200
    assert api.sign_in(sub, install, key).status_code == 401
    assert _family_of(migrated_dsn, lost["refresh_token"])["revoked_reason"] == "reuse_detected"


# --- revoked sessions and their access tokens (R2) ---


def test_logout_revokes_the_session_and_its_access_token(
    api: Api, migrated_dsn: str, sub_factory: Callable[[], str]
) -> None:
    install = uuid.uuid4()
    tokens = api.sign_in(sub_factory(), install).json()
    assert api.call("POST", "/v1/auth/logout", tokens["access_token"]).status_code == 204
    family = _family_of(migrated_dsn, tokens["refresh_token"])
    assert (family["status"], family["revoked_reason"]) == ("revoked", "logout")
    assert api.call("GET", "/v1/auth/session", tokens["access_token"]).status_code == 401
    assert api.refresh(tokens["refresh_token"], install).status_code == 401
    # A retried logout (lost response) succeeds without another audit event.
    assert api.call("POST", "/v1/auth/logout", tokens["access_token"]).status_code == 204
    assert len(_audit(migrated_dsn, "auth.logout", family["id"])) == 1


def test_revoke_all_revokes_every_session(
    api: Api, migrated_dsn: str, sub_factory: Callable[[], str]
) -> None:
    sub = sub_factory()
    devices = [uuid.uuid4() for _ in range(3)]
    sessions = [api.sign_in(sub, device).json() for device in devices]
    assert api.call("POST", "/v1/auth/revoke-all", sessions[0]["access_token"]).status_code == 204
    for device, tokens in zip(devices, sessions, strict=True):
        family = _family_of(migrated_dsn, tokens["refresh_token"])
        assert (family["status"], family["revoked_reason"]) == ("revoked", "revoke_all")
        assert api.call("GET", "/v1/auth/session", tokens["access_token"]).status_code == 401
        assert api.refresh(tokens["refresh_token"], device).status_code == 401
    # Retry succeeds; a session revoked for another reason cannot trigger revoke-all.
    assert api.call("POST", "/v1/auth/revoke-all", sessions[0]["access_token"]).status_code == 204
    other = api.sign_in(sub, uuid.uuid4()).json()
    api.call("POST", "/v1/auth/logout", other["access_token"])
    assert api.call("POST", "/v1/auth/revoke-all", other["access_token"]).status_code == 401


def test_access_token_dies_with_reuse_detection(api: Api, sub_factory: Callable[[], str]) -> None:
    install = uuid.uuid4()
    first = api.sign_in(sub_factory(), install).json()
    api.refresh(first["refresh_token"], install)
    assert api.call("GET", "/v1/auth/session", first["access_token"]).status_code == 200
    api.refresh(first["refresh_token"], install)  # reuse
    assert api.call("GET", "/v1/auth/session", first["access_token"]).status_code == 401


def test_access_token_for_another_users_session_is_rejected(
    api: Api, sub_factory: Callable[[], str]
) -> None:
    """sid must belong to sub: a token naming someone else's session is useless."""
    a = api.sign_in(sub_factory(), uuid.uuid4()).json()
    b = api.sign_in(sub_factory(), uuid.uuid4()).json()
    a_session = api.call("GET", "/v1/auth/session", a["access_token"]).json()
    b_session = api.call("GET", "/v1/auth/session", b["access_token"]).json()
    rt = api.client.app.state.auth  # type: ignore[attr-defined]
    forged = rt.access.issue(
        uuid.UUID(a_session["user_id"]), uuid.UUID(b_session["session_id"]), api.clock()
    )
    assert api.call("GET", "/v1/auth/session", forged).status_code == 401
    assert api.call("POST", "/v1/auth/logout", forged).status_code == 401


# --- review fixes (after 68bf994) ---


@pytest.mark.parametrize("status", ["suspended", "deleting", "deleted"])
def test_inactive_accounts_cannot_logout_or_revoke_all(
    api: Api, migrated_dsn: str, sub_factory: Callable[[], str], status: str
) -> None:
    """Second review: the account check applies before the retry exceptions."""
    sub = sub_factory()
    first = api.sign_in(sub, uuid.uuid4()).json()
    second = api.sign_in(sub, uuid.uuid4()).json()
    query(migrated_dsn, "UPDATE users SET status = $1 WHERE apple_sub = $2", status, sub)
    for path in ("/v1/auth/revoke-all", "/v1/auth/logout"):
        response = api.call("POST", path, first["access_token"])
        assert response.status_code == 401, path
        assert response.json()["type"] == "urn:forma:problem:invalid-token"
    for tokens in (first, second):
        assert _family_of(migrated_dsn, tokens["refresh_token"])["status"] == "active"


def test_refresh_on_an_instance_with_a_slower_clock(
    api_settings: Callable[..., Settings],
    apple: Any,
    migrated_dsn: str,
    sub_factory: Callable[[], str],
) -> None:
    """Second review: the refreshing instance runs 5 s behind the issuing one."""
    settings = api_settings()
    ahead, behind = Clock(), Clock()
    behind.offset = timedelta(seconds=-5)
    with (
        TestClient(create_app(settings, apple_keys=apple.keys, clock=ahead)) as one,
        TestClient(create_app(settings, apple_keys=apple.keys, clock=behind)) as two,
    ):
        issuing, refreshing = Api(one, apple, ahead), Api(two, apple, behind)
        install = uuid.uuid4()
        first = issuing.sign_in(sub_factory(), install).json()["refresh_token"]
        rotated = refreshing.refresh(first, install)
        assert rotated.status_code == 200
        second = rotated.json()["refresh_token"]
        rows = query(
            migrated_dsn,
            "SELECT issued_at, rotated_at FROM auth_refresh_tokens WHERE token_hash = $1",
            hashlib.sha256(first.encode()).digest(),
        )
        assert rows[0]["rotated_at"] >= rows[0]["issued_at"]
        # And back again on the faster instance.
        assert issuing.refresh(second, install).status_code == 200


def test_revoke_all_retry_does_not_revoke_sessions_created_since(
    api: Api, migrated_dsn: str, sub_factory: Callable[[], str]
) -> None:
    """P1: sign in, revoke-all, sign in again, then the old revoke-all is retried."""
    sub = sub_factory()
    old = api.sign_in(sub, uuid.uuid4()).json()
    assert api.call("POST", "/v1/auth/revoke-all", old["access_token"]).status_code == 204
    new = api.sign_in(sub, uuid.uuid4()).json()

    retry = api.call("POST", "/v1/auth/revoke-all", old["access_token"])
    assert retry.status_code == 204  # the retry is a no-op ...
    assert api.call("GET", "/v1/auth/session", new["access_token"]).status_code == 200
    assert _family_of(migrated_dsn, new["refresh_token"])["status"] == "active"  # ... really
    user_id = uuid.UUID(api.call("GET", "/v1/auth/session", new["access_token"]).json()["user_id"])
    assert (
        len(
            query(
                migrated_dsn,
                "SELECT 1 FROM audit_events WHERE user_id = $1 AND action = 'auth.revoke_all'",
                user_id,
            )
        )
        == 1
    )


def test_refresh_retry_survives_predecessor_expiry(
    api_settings: Callable[..., Settings],
    apple: Any,
    migrated_dsn: str,
    sub_factory: Callable[[], str],
) -> None:
    """P2: rotate one minute before the old token expires, retry two minutes later."""
    clock = Clock()
    app = create_app(api_settings(refresh_token_ttl_s=3600), apple_keys=apple.keys, clock=clock)
    with TestClient(app) as client:
        api = Api(client, apple, clock)
        install, key = uuid.uuid4(), uuid.uuid4()
        first = api.sign_in(sub_factory(), install).json()["refresh_token"]
        clock.offset = timedelta(minutes=59)
        lost = api.refresh(first, install, key).json()
        clock.offset = timedelta(minutes=61)  # the predecessor has now expired
        retried = api.refresh(first, install, key)
        assert retried.status_code == 200
        assert retried.json()["refresh_token"] == lost["refresh_token"]
        assert _family_of(migrated_dsn, lost["refresh_token"])["status"] == "active"

        # Presenting the expired predecessor with another key is still reuse.
        assert api.refresh(first, install, uuid.uuid4()).status_code == 401
        family = _family_of(migrated_dsn, lost["refresh_token"])
        assert (family["status"], family["revoked_reason"]) == ("revoked", "reuse_detected")


def test_expired_current_token_is_rejected_without_revoking(
    api_settings: Callable[..., Settings],
    apple: Any,
    migrated_dsn: str,
    sub_factory: Callable[[], str],
) -> None:
    clock = Clock()
    app = create_app(api_settings(refresh_token_ttl_s=3600), apple_keys=apple.keys, clock=clock)
    with TestClient(app) as client:
        api = Api(client, apple, clock)
        install = uuid.uuid4()
        token = api.sign_in(sub_factory(), install).json()["refresh_token"]
        clock.offset = timedelta(minutes=61)
        assert api.refresh(token, install).status_code == 401
        assert _family_of(migrated_dsn, token)["status"] == "active"


def test_replay_after_refresh_key_change_never_returns_a_dead_token(
    api_settings: Callable[..., Settings],
    apple: Any,
    migrated_dsn: str,
    sub_factory: Callable[[], str],
) -> None:
    """P2: after FORMA_REFRESH_TOKEN_KEY changes, a retry must not get a 200 with a token
    the server will not accept."""
    clock = Clock()
    before = api_settings()
    rotated_key = SecretStr(base64url(32))
    after = api_settings(refresh_token_key=rotated_key)
    sub, install, sign_in_key, refresh_key = sub_factory(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with TestClient(create_app(before, apple_keys=apple.keys, clock=clock)) as client:
        old = Api(client, apple, clock)
        lost_sign_in = old.sign_in(sub, install, sign_in_key).json()
        other_install = uuid.uuid4()
        session = old.sign_in(sub, other_install).json()["refresh_token"]
        lost_refresh = old.refresh(session, other_install, refresh_key).json()
    with TestClient(create_app(after, apple_keys=apple.keys, clock=clock)) as client:
        new = Api(client, apple, clock)
        # Refresh retry: cannot reproduce the token, so 401, and nothing is revoked.
        retried = new.refresh(session, other_install, refresh_key)
        assert retried.status_code == 401
        assert _family_of(migrated_dsn, lost_refresh["refresh_token"])["status"] == "active"
        # Sign-in retry: the Apple token was verified, so it becomes a fresh, working session.
        again = new.sign_in(sub, install, sign_in_key)
        assert again.status_code == 200
        token = again.json()["refresh_token"]
        assert token != lost_sign_in["refresh_token"]
        assert new.refresh(token, install).status_code == 200


def test_replayed_tokens_report_their_remaining_lifetime(
    api: Api, sub_factory: Callable[[], str]
) -> None:
    """P2: a retry 47 hours later must not advertise another full 30 days."""
    month = 30 * 86_400
    sub, install, key = sub_factory(), uuid.uuid4(), uuid.uuid4()
    issued = api.sign_in(sub, install, key).json()
    assert abs(issued["refresh_expires_in"] - month) <= 5
    api.clock.offset = timedelta(hours=47)
    replayed = api.sign_in(sub, install, key).json()
    assert replayed["refresh_token"] == issued["refresh_token"]
    assert abs(replayed["refresh_expires_in"] - (month - 47 * 3600)) <= 5

    refresh_key = uuid.uuid4()
    rotated = api.refresh(issued["refresh_token"], install, refresh_key).json()
    assert abs(rotated["refresh_expires_in"] - month) <= 5
    api.clock.offset = timedelta(hours=47 + 46)
    again = api.refresh(issued["refresh_token"], install, refresh_key).json()
    assert again["refresh_token"] == rotated["refresh_token"]
    assert abs(again["refresh_expires_in"] - (month - 46 * 3600)) <= 5


def test_expired_replay_candidates_are_not_replayed(
    api_settings: Callable[..., Settings],
    apple: Any,
    migrated_dsn: str,
    sub_factory: Callable[[], str],
) -> None:
    clock = Clock()
    app = create_app(api_settings(refresh_token_ttl_s=3600), apple_keys=apple.keys, clock=clock)
    with TestClient(app) as client:
        api = Api(client, apple, clock)
        sub, install, key = sub_factory(), uuid.uuid4(), uuid.uuid4()
        first = api.sign_in(sub, install, key).json()["refresh_token"]
        clock.offset = timedelta(hours=2)  # within 48 h, but the token itself has expired
        again = api.sign_in(sub, install, key)
        assert again.status_code == 200
        assert again.json()["refresh_token"] != first  # a new session, not a dead replay
        assert abs(again.json()["refresh_expires_in"] - 3600) <= 5

        refresh_key = uuid.uuid4()
        current = again.json()["refresh_token"]
        lost = api.refresh(current, install, refresh_key).json()["refresh_token"]
        clock.offset = timedelta(hours=3, minutes=1)  # successor expired too
        assert api.refresh(current, install, refresh_key).status_code == 401
        assert _family_of(migrated_dsn, lost)["status"] == "revoked"


def base64url(size: int) -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(size)).rstrip(b"=").decode()


# --- rate limits shared across instances (R6, D-011) ---


def test_rate_limit_is_shared_across_app_instances(
    api_settings: Callable[..., Settings], apple: Any
) -> None:
    limits = AuthRateLimits(ip=RateLimit(limit=3, window_s=60))
    settings = api_settings(auth_rate_limits=limits)
    clock = Clock()
    clock.offset = timedelta(seconds=60 - datetime.now(UTC).timestamp() % 60 + 1)  # window start
    first = create_app(settings, apple_keys=apple.keys, clock=clock)
    second = create_app(settings, apple_keys=apple.keys, clock=clock)  # own engine and pool
    with TestClient(first) as one, TestClient(second) as two:
        a, b = Api(one, apple, clock), Api(two, apple, clock)
        bogus, install = "A" * 43, uuid.uuid4()
        statuses = [
            a.refresh(bogus, install).status_code,
            b.refresh(bogus, install).status_code,
            a.refresh(bogus, install).status_code,
        ]
        assert statuses == [401, 401, 401]
        limited = b.refresh(bogus, install)
        assert limited.status_code == 429
        assert limited.json()["type"] == "urn:forma:problem:rate-limited"
        assert 1 <= int(limited.headers["retry-after"]) <= 60
        assert a.refresh(bogus, install).status_code == 429
        clock.offset += timedelta(seconds=60)  # next window
        assert a.refresh(bogus, install).status_code == 401


def test_sign_in_is_rate_limited_per_account(
    api_settings: Callable[..., Settings], apple: Any, sub_factory: Callable[[], str]
) -> None:
    limits = AuthRateLimits(apple_sub=RateLimit(limit=2, window_s=300))
    clock = Clock()
    with TestClient(
        create_app(api_settings(auth_rate_limits=limits), apple_keys=apple.keys, clock=clock)
    ) as client:
        api = Api(client, apple, clock)
        sub = sub_factory()
        assert [api.sign_in(sub, uuid.uuid4()).status_code for _ in range(2)] == [200, 200]
        assert api.sign_in(sub, uuid.uuid4()).status_code == 429
        assert (
            api.sign_in(sub_factory(), uuid.uuid4()).status_code == 200
        )  # other accounts unaffected


# --- nothing sensitive in logs ---


def test_auth_flow_logs_no_tokens_or_identifiers(
    api_settings: Callable[..., Settings],
    apple: Any,
    sub_factory: Callable[[], str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    clock = Clock()
    with TestClient(create_app(api_settings(), apple_keys=apple.keys, clock=clock)) as client:
        api = Api(client, apple, clock)
        sub, install = sub_factory(), uuid.uuid4()
        tokens = api.sign_in(sub, install).json()
        rotated = api.refresh(tokens["refresh_token"], install).json()
        api.refresh(tokens["refresh_token"], install)  # reuse
        api.call("POST", "/v1/auth/logout", rotated["access_token"])
    output = capsys.readouterr().out
    assert '"route":"/v1/auth/refresh"' in output
    for secret in (
        sub,
        str(install),
        tokens["refresh_token"],
        tokens["access_token"],
        rotated["refresh_token"],
    ):
        assert secret not in output
