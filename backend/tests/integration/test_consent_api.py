"""Consent centre end to end, as forma_api against a migrated database (D-013, FR-PRV-001).

Users sign in through the real auth flow with a synthetic Apple key. Checks read the
database from a separate owner connection, so they see only committed state.
"""

import asyncio
import json
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.consent.notices import NoticeRegistry, NoticeVersion, load_notices, text_sha256
from app.consent.purposes import PURPOSES
from app.main import create_app
from app.settings import Settings

pytestmark = pytest.mark.integration

V1, V2 = "2026-12-11.1", "2026-12-20.1"


def query(dsn: str, sql: str, *args: Any) -> list[asyncpg.Record]:
    async def run() -> list[asyncpg.Record]:
        conn = await asyncpg.connect(dsn)
        try:
            return await conn.fetch(sql, *args)
        finally:
            await conn.close()

    return asyncio.run(run())


def bumped(purpose: str, *, material: bool) -> NoticeRegistry:
    """The shipped notices plus a newer synthetic version for one purpose."""
    base = load_notices()
    text = f"Synthetic notice {V2}"
    entry = NoticeVersion.model_validate(
        {
            "version": V2,
            "status": "draft",
            "material": material,
            "sha256": {"en": text_sha256(text)},
        }
    )
    key: Any = purpose
    versions = dict(base.versions)
    versions[key] = (*versions[key], entry)
    return NoticeRegistry(versions=versions, texts={**base.texts, (key, V2, "en"): text})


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

    def decide(self, *decisions: tuple[str, bool, str | None], source: str = "settings") -> Any:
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
            headers={**self.headers, "Idempotency-Key": str(uuid.uuid4())},
        )


@pytest.fixture
def build_app(
    migrated_dsn: str,
    as_api_login: Callable[[str], str],
    auth_key_settings: dict[str, Any],
    apple: Any,
) -> Callable[..., Any]:
    url = as_api_login(migrated_dsn).replace("postgresql://", "postgresql+asyncpg://", 1)

    def build(notices: NoticeRegistry | None = None) -> Any:
        settings = Settings(
            _env_file=None,  # type: ignore[call-arg]
            env="test",
            database_url=SecretStr(url),
            **auth_key_settings,
        )
        return create_app(settings, apple_keys=apple.keys, notices=notices)

    return build


@pytest.fixture
def http(build_app: Callable[..., Any]) -> Iterator[TestClient]:
    with TestClient(build_app()) as client:
        yield client


@pytest.fixture
def sign_in(
    apple: Any, sub_factory: Callable[[], str], nonce_factory: Callable[[], str]
) -> Callable[[TestClient], Client]:
    def run(http: TestClient, sub: str | None = None) -> Client:
        nonce = nonce_factory()
        response = http.post(
            "/v1/auth/apple",
            json={
                "identity_token": apple.token(sub or sub_factory(), nonce),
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
        "SELECT id, purpose, granted, notice_version, source, withdrawn_at FROM consent_records"
        " WHERE user_id = $1 ORDER BY granted_at, id",
        user_id,
    )


def consent_audit(dsn: str, user_id: uuid.UUID) -> list[asyncpg.Record]:
    return query(
        dsn,
        "SELECT action, actor_type, entity_type, entity_id, metadata::text AS metadata"
        " FROM audit_events WHERE user_id = $1 AND action LIKE 'consent.%' ORDER BY id",
        user_id,
    )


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
    assert notice["text"] == load_notices().text("memory", "en")
    missing = http.get("/v1/consents/notices/memory?locale=hi", headers=client.headers)
    assert missing.status_code == 404
    assert missing.json()["type"].endswith("notice-locale-unavailable")
    assert http.get("/v1/consents/notices/unknown", headers=client.headers).status_code == 422


def test_grant_retry_and_withdraw_are_recorded_and_audited(
    http: TestClient, sign_in: Callable[..., Client], migrated_dsn: str
) -> None:
    client = sign_in(http)
    for _ in range(2):  # the retry is a no-op
        response = client.decide(("memory", True, V1))
        assert response.status_code == 200, response.text
    granted = {i["purpose"]: i for i in response.json()["purposes"]}["memory"]
    assert granted["granted"] is True and granted["source"] == "settings"
    assert len(records(migrated_dsn, client.user_id)) == 1

    response = client.decide(("memory", False, None))
    assert response.status_code == 200
    first, second = records(migrated_dsn, client.user_id)
    assert first["granted"] and first["withdrawn_at"] is not None
    assert not second["granted"] and second["withdrawn_at"] is None
    assert second["notice_version"] == V1

    events = consent_audit(migrated_dsn, client.user_id)
    assert [e["action"] for e in events] == ["consent.granted", "consent.withdrawn"]
    assert [e["entity_id"] for e in events] == [str(first["id"]), str(second["id"])]
    assert all(e["actor_type"] == "user" and e["entity_type"] == "consent_record" for e in events)
    assert json.loads(events[0]["metadata"]) == {
        "purpose": "memory",
        "notice_version": V1,
        "source": "settings",
    }


def test_first_refusal_is_a_decline(
    http: TestClient, sign_in: Callable[..., Client], migrated_dsn: str
) -> None:
    client = sign_in(http)
    response = client.decide(("model_improvement", False, None), source="onboarding")
    assert response.status_code == 200
    states = {i["purpose"]: i for i in response.json()["purposes"]}
    assert states["model_improvement"]["granted"] is False
    assert [e["action"] for e in consent_audit(migrated_dsn, client.user_id)] == [
        "consent.declined"
    ]


def test_outdated_notice_is_refused_and_nothing_is_written(
    http: TestClient, sign_in: Callable[..., Client], migrated_dsn: str
) -> None:
    client = sign_in(http)
    # One good decision and one stale one: the whole batch is refused.
    response = client.decide(("memory", True, V1), ("health_data", True, "2020-01-01.1"))
    assert response.status_code == 409
    problem = response.json()
    assert problem["type"].endswith("notice-outdated")
    assert problem["purpose"] == "health_data" and problem["current_notice_version"] == V1
    assert records(migrated_dsn, client.user_id) == []
    assert consent_audit(migrated_dsn, client.user_id) == []


def test_dependent_needs_its_parent(
    http: TestClient, sign_in: Callable[..., Client], migrated_dsn: str
) -> None:
    client = sign_in(http)
    response = client.decide(("transcript_retention", True, V1))
    assert response.status_code == 422
    problem = response.json()
    assert problem["type"].endswith("consent-dependency")
    assert problem["purpose"] == "transcript_retention"
    assert problem["requires"] == "voice_processing"
    assert records(migrated_dsn, client.user_id) == []

    both = client.decide(("voice_processing", True, V1), ("transcript_retention", True, V1))
    assert both.status_code == 200


def test_withdrawing_a_parent_withdraws_its_dependents(
    http: TestClient, sign_in: Callable[..., Client], migrated_dsn: str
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
        for e in consent_audit(migrated_dsn, client.user_id)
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
    migrated_dsn: str,
    body: dict[str, Any],
    problem: str,
) -> None:
    client = sign_in(http)
    response = http.post("/v1/consents", json=body, headers=client.headers)
    assert response.status_code == 422
    assert response.json()["type"].endswith(problem)
    assert records(migrated_dsn, client.user_id) == []


def test_material_notice_change_requires_consent_again(
    http: TestClient,
    build_app: Callable[..., Any],
    sign_in: Callable[..., Client],
) -> None:
    client = sign_in(http)
    assert client.decide(("memory", True, V1), ("calendar", True, V1)).status_code == 200

    with TestClient(build_app(bumped("memory", material=True))) as newer:
        client.http = newer
        states = client.states()
        assert states["memory"]["reconsent_required"] is True
        assert states["memory"]["current_notice_version"] == V2
        assert states["calendar"]["reconsent_required"] is False
        stale = client.decide(("memory", True, V1))
        assert stale.status_code == 409 and stale.json()["current_notice_version"] == V2
        assert client.decide(("memory", True, V2)).status_code == 200
        assert client.states()["memory"]["reconsent_required"] is False

    with TestClient(build_app(bumped("calendar", material=False))) as minor:
        client.http = minor
        assert client.states()["calendar"]["reconsent_required"] is False


def test_users_see_only_their_own_consent(http: TestClient, sign_in: Callable[..., Client]) -> None:
    alice, bob = sign_in(http), sign_in(http)
    assert alice.decide(("memory", True, V1)).status_code == 200
    assert bob.states()["memory"]["granted"] is None


@pytest.mark.parametrize("status", ["suspended", "deleting", "deleted"])
def test_inactive_accounts_cannot_read_or_change_consent(
    http: TestClient, sign_in: Callable[..., Client], migrated_dsn: str, status: str
) -> None:
    client = sign_in(http)
    query(migrated_dsn, "UPDATE users SET status = $1 WHERE id = $2", status, client.user_id)
    assert http.get("/v1/consents", headers=client.headers).status_code == 401
    assert client.decide(("memory", True, V1)).status_code == 401
    assert records(migrated_dsn, client.user_id) == []


def test_consent_needs_a_session(http: TestClient) -> None:
    assert http.get("/v1/consents").status_code == 401
    assert http.get("/v1/consents/notices/memory").status_code == 401
    body = {"source": "settings", "decisions": [{"purpose": "memory", "granted": False}]}
    assert http.post("/v1/consents", json=body).status_code == 401
