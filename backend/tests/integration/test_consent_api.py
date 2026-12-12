"""Consent centre end to end, as forma_api against a migrated database (D-013, FR-PRV-001).

Users sign in through the real auth flow with a synthetic Apple key. Checks read the
database from a separate owner connection, so they see only committed state. Tests that
publish synthetic notice versions use a database of their own.
"""

import asyncio
import json
import uuid
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.consent.notices import (
    NoticeError,
    NoticeRegistry,
    NoticeVersion,
    load_notices,
    require_servable,
    synthetic_registry,
    text_sha256,
)
from app.consent.purposes import PURPOSES
from app.main import create_app
from app.settings import Settings

pytestmark = pytest.mark.integration

V1, V2 = "2026-12-11.1", "2026-12-20.1"
NOTICES = synthetic_registry(V1)  # what the fixtures publish and the test app serves


def query(dsn: str, sql: str, *args: Any) -> list[asyncpg.Record]:
    async def run() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(dsn)
        try:
            return await conn.fetch(sql, *args)
        finally:
            await conn.close()

    return asyncio.run(run())


def bumped(purpose: str, *, material: bool, status: str = "approved") -> NoticeRegistry:
    """The test notices plus a newer synthetic version for one purpose."""
    base = NOTICES
    text = f"# Synthetic notice {V2}\n"
    entry = NoticeVersion.model_validate(
        {"version": V2, "status": status, "material": material, "sha256": {"en": text_sha256(text)}}
    )
    key: Any = purpose
    versions = dict(base.versions)
    versions[key] = (*versions[key], entry)
    return NoticeRegistry(versions=versions, texts={**base.texts, (key, V2, "en"): text})


def approved_rollout() -> NoticeRegistry:
    """Draft V1s kept as history, each followed by an approved current version."""
    base = NOTICES
    text = f"# Synthetic approved notice {V2}\n"
    entry = NoticeVersion.model_validate(
        {"version": V2, "status": "approved", "material": True, "sha256": {"en": text_sha256(text)}}
    )
    versions = {p: (*entries, entry) for p, entries in base.versions.items()}
    texts = {**base.texts, **{(p, V2, "en"): text for p in base.versions}}
    return NoticeRegistry(versions=versions, texts=texts)


class Client:
    def __init__(self, http: TestClient, access: str, user_id: uuid.UUID) -> None:
        self.http = http
        self.access = access
        self.user_id = user_id

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.access}"}

    def states(self) -> dict[str, Any]:
        response = self.http.get("/v1/consents", headers=self.headers)
        assert response.status_code == 200, response.text
        return {item["purpose"]: item for item in response.json()["purposes"]}

    def decide(
        self,
        *decisions: tuple[str, bool, str | None],
        source: str = "settings",
        key: uuid.UUID | None = None,
    ) -> Any:
        body = {
            "source": source,
            "decisions": [
                {"purpose": p, "granted": g, **({"notice_version": n} if n else {})}
                for p, g, n in decisions
            ],
        }
        return self.http.post(
            "/v1/consents",
            json=body,
            headers={**self.headers, "Idempotency-Key": str(key or uuid.uuid4())},
        )


@pytest.fixture
def build_app(
    as_api_login: Callable[[str], str], auth_key_settings: dict[str, Any], apple: Any
) -> Callable[..., Any]:
    def build(dsn: str, notices: NoticeRegistry | None = None) -> Any:
        url = as_api_login(dsn).replace("postgresql://", "postgresql+asyncpg://", 1)
        settings = Settings(
            _env_file=None,  # type: ignore[call-arg]
            env="test",
            database_url=SecretStr(url),
            **auth_key_settings,
        )
        return create_app(settings, apple_keys=apple.keys, notices=notices or NOTICES)

    return build


@pytest.fixture
def http(build_app: Callable[..., Any], consent_dsn: str) -> Iterator[TestClient]:
    with TestClient(build_app(consent_dsn)) as client:
        yield client


@pytest.fixture
def sign_in(
    apple: Any, sub_factory: Callable[[], str], nonce_factory: Callable[[], str]
) -> Callable[..., Client]:
    def run(http: TestClient) -> Client:
        nonce = nonce_factory()
        response = http.post(
            "/v1/auth/apple",
            json={
                "identity_token": apple.token(sub_factory(), nonce),
                "nonce": nonce,
                "install_id": str(uuid.uuid4()),
                "adult_declared": True,
            },
            headers={"Idempotency-Key": str(uuid.uuid4())},
        )
        assert response.status_code == 200, response.text
        access = response.json()["access_token"]
        session = http.get("/v1/auth/session", headers={"Authorization": f"Bearer {access}"})
        return Client(http, access, uuid.UUID(session.json()["user_id"]))

    return run


def records(dsn: str, user_id: uuid.UUID) -> list[asyncpg.Record]:
    return query(
        dsn,
        "SELECT id, purpose, granted, notice_version, source, granted_at, withdrawn_at"
        " FROM consent_records WHERE user_id = $1 ORDER BY granted_at, id",
        user_id,
    )


def idempotency_rows(dsn: str, user_id: uuid.UUID) -> list[tuple[uuid.UUID, int]]:
    rows = query(
        dsn,
        "SELECT idempotency_key, response_status FROM idempotency_records WHERE user_id = $1",
        user_id,
    )
    return [(r["idempotency_key"], r["response_status"]) for r in rows]


def consent_audit(dsn: str, user_id: uuid.UUID) -> list[asyncpg.Record]:
    return query(
        dsn,
        "SELECT action, actor_type, actor_id, entity_type, entity_id, metadata::text AS metadata,"
        " occurred_at FROM audit_events WHERE user_id = $1 AND action LIKE 'consent.%' ORDER BY id",
        user_id,
    )


# --------------------------------------------------------------- basics


def test_everything_starts_off(http: TestClient, sign_in: Callable[..., Client]) -> None:
    states = sign_in(http).states()
    assert list(states) == list(PURPOSES)
    for item in states.values():
        assert item["granted"] is None and item["decided_at"] is None
        assert item["current_notice_version"] == V1 and not item["reconsent_required"]
        assert item["group"]
    assert states["transcript_retention"]["depends_on"] == "voice_processing"
    assert states["memory"]["depends_on"] is None


def test_notices_are_served_by_purpose(http: TestClient, sign_in: Callable[..., Client]) -> None:
    client = sign_in(http)
    response = http.get("/v1/consents/notices/memory", headers=client.headers)
    assert response.status_code == 200
    notice = response.json()
    assert notice["version"] == V1 and notice["status"] == "draft"
    assert notice["text"] == NOTICES.text("memory", V1, "en")
    missing = http.get("/v1/consents/notices/memory?locale=hi", headers=client.headers)
    assert missing.status_code == 404
    assert missing.json()["type"].endswith("notice-locale-unavailable")
    assert http.get("/v1/consents/notices/unknown", headers=client.headers).status_code == 422


def test_the_shipped_notices_publish_and_serve(
    build_app: Callable[..., Any],
    sign_in: Callable[..., Client],
    unpublished_consent_dsn: str,
    publish_notices_to: Callable[..., Any],
) -> None:
    """The other tests use synthetic notices; this runs the real files end to end."""
    shipped = load_notices()
    published = publish_notices_to(unpublished_consent_dsn, shipped, "test")
    assert set(published) == {(p, v.version) for p, vs in shipped.versions.items() for v in vs}
    with TestClient(build_app(unpublished_consent_dsn, shipped)) as http:
        client = sign_in(http)
        for purpose in PURPOSES:
            current = shipped.current(purpose)
            assert current is not None
            response = http.get(f"/v1/consents/notices/{purpose}", headers=client.headers)
            assert response.status_code == 200, (purpose, response.text)
            assert response.json()["version"] == current.version
            assert response.json()["text"] == shipped.text(purpose, current.version, "en")
        memory = shipped.current("memory")
        assert memory is not None
        assert client.decide(("memory", True, memory.version)).status_code == 200


def test_grant_retry_and_withdraw_are_recorded_and_audited(
    http: TestClient, sign_in: Callable[..., Client], consent_dsn: str
) -> None:
    client = sign_in(http)
    response = client.decide(("memory", True, V1))
    assert response.status_code == 200, response.text
    granted = {i["purpose"]: i for i in response.json()["purposes"]}["memory"]
    assert granted["granted"] is True and granted["source"] == "settings"
    # Re-sending the same choice with a new key changes nothing.
    assert client.decide(("memory", True, V1)).status_code == 200
    assert len(records(consent_dsn, client.user_id)) == 1

    assert client.decide(("memory", False, None)).status_code == 200
    first, second = records(consent_dsn, client.user_id)
    assert first["granted"] and first["withdrawn_at"] == second["granted_at"]
    assert not second["granted"] and second["withdrawn_at"] is None
    assert second["notice_version"] == V1

    events = consent_audit(consent_dsn, client.user_id)
    assert [e["action"] for e in events] == ["consent.granted", "consent.withdrawn"]
    assert [e["entity_id"] for e in events] == [str(first["id"]), str(second["id"])]
    assert [e["occurred_at"] for e in events] == [first["granted_at"], second["granted_at"]]
    for event in events:
        assert event["actor_type"] == "user" and event["actor_id"] == str(client.user_id)
        assert event["entity_type"] == "consent_record"
    assert json.loads(events[0]["metadata"]) == {
        "purpose": "memory",
        "notice_version": V1,
        "source": "settings",
    }


def test_a_clock_step_back_keeps_each_history_ordered(
    http: TestClient, sign_in: Callable[..., Client], consent_dsn: str
) -> None:
    """An open row decided "in the future" (the database clock later stepped back)."""
    client = sign_in(http)
    future = query(
        consent_dsn,
        "INSERT INTO consent_records (user_id, purpose, granted, notice_version, source,"
        " granted_at) VALUES ($1, 'memory', true, $2, 'settings', now() + interval '1 hour')"
        " RETURNING granted_at",
        client.user_id,
        V1,
    )[0]["granted_at"]

    withdrawn = client.decide(("memory", False, None))
    assert withdrawn.status_code == 200, withdrawn.text
    assert client.decide(("memory", True, V1)).status_code == 200

    # Rows can share a timestamp here, so identify them by their audit events.
    events = consent_audit(consent_dsn, client.user_id)
    assert [e["action"] for e in events] == ["consent.withdrawn", "consent.granted"]
    by_id = {str(r["id"]): r for r in records(consent_dsn, client.user_id)}
    second, third = by_id.pop(events[0]["entity_id"]), by_id.pop(events[1]["entity_id"])
    [first] = by_id.values()

    # Every row survives; each close is the next row's start, and none predates its row.
    assert [r["granted"] for r in (first, second, third)] == [True, False, True]
    assert first["granted_at"] == future and first["withdrawn_at"] == future
    assert second["granted_at"] == future and second["withdrawn_at"] == third["granted_at"]
    assert third["granted_at"] >= future and third["withdrawn_at"] is None
    # The audit trail carries the same times, so it orders the same way.
    assert [e["occurred_at"] for e in events] == [second["granted_at"], third["granted_at"]]
    state = client.states()["memory"]
    assert state["granted"] is True and not state["reconsent_required"]


@pytest.mark.parametrize(
    "closed", ["1 day ago", "in 1 hour"], ids=["closed earlier", "clock stepped back"]
)
def test_a_legacy_withdrawal_is_listed_as_withdrawn(
    http: TestClient, sign_in: Callable[..., Client], consent_dsn: str, closed: str
) -> None:
    """A closed row with no successor (how a withdrawal was stored before 0004)."""
    client = sign_in(http)
    offset = "- interval '1 day'" if closed == "1 day ago" else "+ interval '1 hour'"
    closed_at = query(
        consent_dsn,
        "INSERT INTO consent_records (user_id, purpose, granted, notice_version, source,"
        " granted_at, withdrawn_at) VALUES ($1, 'calendar', true, 'v1', 'voice',"
        f" now() - interval '2 days', now() {offset}) RETURNING withdrawn_at",
        client.user_id,
    )[0]["withdrawn_at"]

    state = client.states()["calendar"]
    assert state["granted"] is False and not state["reconsent_required"]
    assert datetime.fromisoformat(state["decided_at"]) == closed_at
    assert state["source"] is None and state["notice_version"] is None

    # Withdrawing again changes nothing; granting starts a new decision after the close.
    assert client.decide(("calendar", False, None)).status_code == 200
    assert len(records(consent_dsn, client.user_id)) == 1
    assert client.decide(("calendar", True, V1)).status_code == 200
    legacy, granted = records(consent_dsn, client.user_id)
    assert legacy["withdrawn_at"] == closed_at and granted["granted_at"] >= closed_at
    assert client.states()["calendar"]["granted"] is True


def test_first_refusal_is_a_decline(
    http: TestClient, sign_in: Callable[..., Client], consent_dsn: str
) -> None:
    client = sign_in(http)
    response = client.decide(("model_improvement", False, None), source="onboarding")
    assert response.status_code == 200
    states = {i["purpose"]: i for i in response.json()["purposes"]}
    assert states["model_improvement"]["granted"] is False
    assert [e["action"] for e in consent_audit(consent_dsn, client.user_id)] == ["consent.declined"]


# --------------------------------------------------------------- idempotency (review P1)


def test_delayed_retry_never_restores_withdrawn_consent(
    http: TestClient, sign_in: Callable[..., Client], consent_dsn: str
) -> None:
    client = sign_in(http)
    key = uuid.uuid4()
    first = client.decide(("memory", True, V1), key=key)
    assert first.status_code == 200
    assert client.decide(("memory", False, None)).status_code == 200
    rows_before = records(consent_dsn, client.user_id)

    retry = client.decide(("memory", True, V1), key=key)
    # The privacy property first: the withdrawal stands and nothing new was written.
    assert client.states()["memory"]["granted"] is False
    assert records(consent_dsn, client.user_id) == rows_before
    assert len(consent_audit(consent_dsn, client.user_id)) == 2
    # Then the mechanism: the original reply is replayed, not a new decision made.
    assert retry.status_code == 200
    assert retry.headers["idempotent-replayed"] == "true"
    assert retry.json() == first.json()


def test_a_key_is_bound_to_its_request(
    http: TestClient, sign_in: Callable[..., Client], consent_dsn: str
) -> None:
    client = sign_in(http)
    key = uuid.uuid4()
    assert client.decide(("memory", False, None), key=key).status_code == 200
    reused = client.decide(("memory", True, V1), key=key)
    assert reused.status_code == 422
    assert reused.json()["type"].endswith("idempotency-key-reused")
    assert [r["granted"] for r in records(consent_dsn, client.user_id)] == [False]


def test_keys_are_scoped_to_their_user(
    http: TestClient, sign_in: Callable[..., Client], consent_dsn: str
) -> None:
    alice, bob = sign_in(http), sign_in(http)
    key = uuid.uuid4()
    assert alice.decide(("memory", True, V1), key=key).status_code == 200
    reply = bob.decide(("memory", True, V1), key=key)
    assert reply.status_code == 200 and "idempotent-replayed" not in reply.headers
    assert [r["granted"] for r in records(consent_dsn, bob.user_id)] == [True]


def test_expired_keys_are_never_re_executed(
    http: TestClient, sign_in: Callable[..., Client], consent_dsn: str
) -> None:
    client = sign_in(http)
    key = uuid.uuid4()
    assert client.decide(("memory", True, V1), key=key).status_code == 200
    assert client.decide(("memory", False, None)).status_code == 200
    query(
        consent_dsn,
        "UPDATE idempotency_records SET created_at = created_at - interval '49 hours'"
        " WHERE user_id = $1 AND idempotency_key = $2",
        client.user_id,
        key,
    )
    expired = client.decide(("memory", True, V1), key=key)
    assert expired.status_code == 422
    assert expired.json()["type"].endswith("idempotency-key-expired")
    assert client.states()["memory"]["granted"] is False


def test_refusals_are_replayed_too(http: TestClient, sign_in: Callable[..., Client]) -> None:
    client = sign_in(http)
    key = uuid.uuid4()
    first = client.decide(("transcript_retention", True, V1), key=key)
    assert first.status_code == 422
    assert client.decide(("voice_processing", True, V1)).status_code == 200
    retry = client.decide(("transcript_retention", True, V1), key=key)
    assert retry.status_code == 422 and retry.headers["idempotent-replayed"] == "true"
    assert retry.json() == first.json()
    assert client.states()["transcript_retention"]["granted"] is None


def test_unpublished_notice_refusal_is_not_stored_under_the_key(
    build_app: Callable[..., Any],
    sign_in: Callable[..., Client],
    unpublished_consent_dsn: str,
    publish_notices_to: Callable[..., Any],
) -> None:
    with TestClient(build_app(unpublished_consent_dsn)) as http:
        client = sign_in(http)
        key = uuid.uuid4()
        early = client.decide(("memory", True, V1), key=key)
        assert early.status_code == 503 and early.json()["type"].endswith("notice-unpublished")
        assert records(unpublished_consent_dsn, client.user_id) == []
        assert idempotency_rows(unpublished_consent_dsn, client.user_id) == []

        publish_notices_to(unpublished_consent_dsn)
        retry = client.decide(("memory", True, V1), key=key)  # same key, same body
        assert retry.status_code == 200, retry.text
        assert "idempotent-replayed" not in retry.headers
        assert client.states()["memory"]["granted"] is True
        assert [r["granted"] for r in records(unpublished_consent_dsn, client.user_id)] == [True]
        assert idempotency_rows(unpublished_consent_dsn, client.user_id) == [(key, 200)]


def test_changes_need_an_idempotency_key(
    http: TestClient, sign_in: Callable[..., Client], consent_dsn: str
) -> None:
    client = sign_in(http)
    body = {"source": "settings", "decisions": [{"purpose": "memory", "granted": False}]}
    for headers in (client.headers, {**client.headers, "Idempotency-Key": "not-a-uuid"}):
        response = http.post("/v1/consents", json=body, headers=headers)
        assert response.status_code == 400
        assert response.json()["type"].endswith("idempotency-key-required")
    assert records(consent_dsn, client.user_id) == []


# --------------------------------------------------------------- rules


def test_outdated_notice_is_refused_and_nothing_is_written(
    http: TestClient, sign_in: Callable[..., Client], consent_dsn: str
) -> None:
    client = sign_in(http)
    # One good decision and one stale one: the whole batch is refused.
    response = client.decide(("memory", True, V1), ("health_data", True, "2020-01-01.1"))
    assert response.status_code == 409
    problem = response.json()
    assert problem["type"].endswith("notice-outdated")
    assert problem["purpose"] == "health_data" and problem["current_notice_version"] == V1
    assert records(consent_dsn, client.user_id) == []
    assert consent_audit(consent_dsn, client.user_id) == []


def test_dependent_needs_its_parent(
    http: TestClient, sign_in: Callable[..., Client], consent_dsn: str
) -> None:
    client = sign_in(http)
    response = client.decide(("transcript_retention", True, V1))
    assert response.status_code == 422
    problem = response.json()
    assert problem["type"].endswith("consent-dependency")
    assert problem["purpose"] == "transcript_retention"
    assert problem["requires"] == "voice_processing"
    assert records(consent_dsn, client.user_id) == []

    both = client.decide(("voice_processing", True, V1), ("transcript_retention", True, V1))
    assert both.status_code == 200


def test_withdrawing_a_parent_withdraws_its_dependents(
    http: TestClient, sign_in: Callable[..., Client], consent_dsn: str
) -> None:
    client = sign_in(http)
    assert client.decide(("voip_calls", True, V1), ("call_recording", True, V1)).status_code == 200
    response = client.decide(("voip_calls", False, None))
    assert response.status_code == 200
    states = {i["purpose"]: i for i in response.json()["purposes"]}
    assert states["voip_calls"]["granted"] is False
    assert states["call_recording"]["granted"] is False

    withdrawn = [
        json.loads(e["metadata"])
        for e in consent_audit(consent_dsn, client.user_id)
        if e["action"] == "consent.withdrawn"
    ]
    assert {"purpose": "voip_calls", "notice_version": V1, "source": "settings"} in withdrawn
    assert {
        "purpose": "call_recording",
        "notice_version": V1,
        "source": "settings",
        "cascaded_from": "voip_calls",
    } in withdrawn


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        (
            {"source": "voice", "decisions": [{"purpose": "memory", "granted": False}]},
            "consent-source-not-allowed",
        ),
        (
            {
                "source": "settings",
                "decisions": [
                    {"purpose": "memory", "granted": False},
                    {"purpose": "memory", "granted": False},
                ],
            },
            "duplicate-purpose",
        ),
        ({"source": "settings", "decisions": []}, "validation-error"),
        (
            {"source": "agent", "decisions": [{"purpose": "memory", "granted": False}]},
            "validation-error",
        ),
        (
            {"source": "settings", "decisions": [{"purpose": "memory", "granted": "yes"}]},
            "validation-error",
        ),
    ],
    ids=["voice", "duplicate", "empty", "unknown source", "non-boolean"],
)
def test_invalid_requests_write_nothing(
    http: TestClient,
    sign_in: Callable[..., Client],
    consent_dsn: str,
    body: dict[str, Any],
    problem: str,
) -> None:
    client = sign_in(http)
    response = http.post(
        "/v1/consents",
        json=body,
        headers={**client.headers, "Idempotency-Key": str(uuid.uuid4())},
    )
    assert response.status_code == 422
    assert response.json()["type"].endswith(problem)
    assert records(consent_dsn, client.user_id) == []


def test_users_see_only_their_own_consent(http: TestClient, sign_in: Callable[..., Client]) -> None:
    alice, bob = sign_in(http), sign_in(http)
    assert alice.decide(("memory", True, V1)).status_code == 200
    assert bob.states()["memory"]["granted"] is None


@pytest.mark.parametrize("status", ["suspended", "deleting", "deleted"])
def test_inactive_accounts_cannot_read_or_change_consent(
    http: TestClient, sign_in: Callable[..., Client], consent_dsn: str, status: str
) -> None:
    client = sign_in(http)
    query(consent_dsn, "UPDATE users SET status = $1 WHERE id = $2", status, client.user_id)
    assert http.get("/v1/consents", headers=client.headers).status_code == 401
    assert client.decide(("memory", True, V1)).status_code == 401
    assert records(consent_dsn, client.user_id) == []


def test_consent_needs_a_session(http: TestClient) -> None:
    assert http.get("/v1/consents").status_code == 401
    assert http.get("/v1/consents/notices/memory").status_code == 401
    body = {"source": "settings", "decisions": [{"purpose": "memory", "granted": False}]}
    assert http.post("/v1/consents", json=body).status_code == 401


# --------------------------------------------------------------- published notices (review P2)


def test_every_instance_enforces_the_published_notice(
    build_app: Callable[..., Any],
    sign_in: Callable[..., Client],
    fresh_consent_dsn: str,
    publish_notices_to: Callable[..., Any],
) -> None:
    newer = bumped("memory", material=True)
    with (
        TestClient(build_app(fresh_consent_dsn)) as old_http,
        TestClient(build_app(fresh_consent_dsn, newer)) as new_http,
    ):
        client = sign_in(old_http)
        assert client.decide(("memory", True, V1), ("calendar", True, V1)).status_code == 200

        # Newer code alone changes nothing: V2 is not published yet.
        client.http = new_http
        assert client.states()["memory"]["reconsent_required"] is False
        assert client.states()["memory"]["current_notice_version"] == V1

        publish_notices_to(fresh_consent_dsn, newer)
        for instance in (old_http, new_http):
            client.http = instance
            states = client.states()
            assert states["memory"]["reconsent_required"] is True
            assert states["memory"]["current_notice_version"] == V2
            assert states["calendar"]["reconsent_required"] is False

        # The old instance lacks V2's text: it never shows other text in its place.
        stale = old_http.get("/v1/consents/notices/memory", headers=client.headers)
        assert stale.status_code == 503 and stale.json()["type"].endswith("notice-unavailable")
        fresh = new_http.get("/v1/consents/notices/memory", headers=client.headers)
        assert fresh.status_code == 200 and fresh.json()["version"] == V2

        # Either instance refuses V1 and accepts V2.
        client.http = old_http
        refused = client.decide(("memory", True, V1))
        assert refused.status_code == 409 and refused.json()["current_notice_version"] == V2
        assert client.decide(("memory", True, V2)).status_code == 200
        client.http = new_http
        assert client.states()["memory"]["reconsent_required"] is False


def test_minor_notice_change_keeps_consent(
    build_app: Callable[..., Any],
    sign_in: Callable[..., Client],
    fresh_consent_dsn: str,
    publish_notices_to: Callable[..., Any],
) -> None:
    newer = bumped("calendar", material=False)
    with TestClient(build_app(fresh_consent_dsn, newer)) as http:
        client = sign_in(http)
        assert client.decide(("calendar", True, V1)).status_code == 200
        publish_notices_to(fresh_consent_dsn, newer)
        state = client.states()["calendar"]
        assert state["granted"] is True and state["reconsent_required"] is False
        assert state["current_notice_version"] == V2


def test_published_notices_are_immutable(
    fresh_consent_dsn: str, publish_notices_to: Callable[..., Any]
) -> None:
    versions = dict(NOTICES.versions)
    edited = versions["memory"][0].model_copy(update={"sha256": {"en": "0" * 64}})
    versions["memory"] = (edited,)
    with pytest.raises(NoticeError, match="immutable"):
        publish_notices_to(fresh_consent_dsn, NoticeRegistry(versions=versions, texts={}))
    for sql in (
        "UPDATE consent_notice_versions SET material = NOT material",
        "DELETE FROM consent_notice_versions",
    ):
        with pytest.raises(asyncpg.PostgresError, match="immutable"):
            query(fresh_consent_dsn, sql)


def test_drafts_are_published_only_in_development(
    fresh_consent_dsn: str, publish_notices_to: Callable[..., Any]
) -> None:
    draft = bumped("memory", material=False, status="draft")
    count = "SELECT count(*) AS n FROM consent_notice_versions"
    before = query(fresh_consent_dsn, count)[0]["n"]
    with pytest.raises(NoticeError, match="draft"):
        publish_notices_to(fresh_consent_dsn, draft, "production")
    assert query(fresh_consent_dsn, count)[0]["n"] == before  # nothing published
    assert publish_notices_to(fresh_consent_dsn, draft, "local") == [("memory", V2)]


def test_historical_drafts_do_not_block_an_approved_rollout(
    build_app: Callable[..., Any],
    sign_in: Callable[..., Client],
    unpublished_consent_dsn: str,
    publish_notices_to: Callable[..., Any],
) -> None:
    """Draft V1 kept in the files, approved V2 current: a new production database."""
    rollout = approved_rollout()
    require_servable(rollout, "production")  # the startup gate passes
    published = publish_notices_to(unpublished_consent_dsn, rollout, "production")
    assert published == [(purpose, V2) for purpose in rollout.versions]
    live = query(unpublished_consent_dsn, "SELECT version, status FROM consent_notice_versions")
    assert len(live) == len(PURPOSES)
    assert {(r["version"], r["status"]) for r in live} == {(V2, "approved")}  # drafts skipped
    assert publish_notices_to(unpublished_consent_dsn, rollout, "production") == []

    with TestClient(build_app(unpublished_consent_dsn, rollout)) as http:
        client = sign_in(http)
        assert client.states()["memory"]["current_notice_version"] == V2
        assert client.decide(("memory", True, V1)).status_code == 409  # never published here
        assert client.decide(("memory", True, V2)).status_code == 200


def test_dependent_needs_a_parent_that_still_counts(
    build_app: Callable[..., Any],
    sign_in: Callable[..., Client],
    fresh_consent_dsn: str,
    publish_notices_to: Callable[..., Any],
) -> None:
    newer = bumped("voice_processing", material=True)
    with TestClient(build_app(fresh_consent_dsn, newer)) as http:
        client = sign_in(http)
        assert client.decide(("voice_processing", True, V1)).status_code == 200
        publish_notices_to(fresh_consent_dsn, newer)

        refused = client.decide(("transcript_retention", True, V1))
        assert refused.status_code == 422
        assert refused.json()["requires"] == "voice_processing"
        renewed = client.decide(("voice_processing", True, V2), ("transcript_retention", True, V1))
        assert renewed.status_code == 200, renewed.text
