"""The typed audit registry refuses free text and enforces each event's contract (D-014)."""

import enum
import json
import uuid
from collections.abc import Iterator
from typing import Annotated, Any, Literal, cast

import pytest
from pydantic import BaseModel, Field, StringConstraints, ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection

from app import audit
from app.audit import REGISTRY, AuditEvent, AuditEventError, events
from app.audit.base import actors
from app.audit.formats import NOTICE_VERSION

USER = uuid.UUID("00000000-0000-4000-8000-0000000000a1")

AUTH_ACTIONS = {
    "auth.user_created",
    "auth.signed_in",
    "auth.refresh_reuse_detected",
    "auth.logout",
    "auth.revoke_all",
}


@pytest.fixture(autouse=True)
def restore_registry() -> Iterator[None]:
    saved = dict(REGISTRY)
    yield
    REGISTRY.clear()
    REGISTRY.update(saved)


class Colour(enum.Enum):
    RED = "red"


class Nested(BaseModel):
    note: str


def test_every_backend_event_is_registered() -> None:
    assert set(REGISTRY) >= AUTH_ACTIONS
    for action, cls in REGISTRY.items():
        assert cls.action == action
        assert cls.actor_types


def test_safe_field_types_are_accepted() -> None:
    class Safe(AuditEvent):
        action = "test.safe"
        actor_types = actors("user")

        flag: bool
        count: int
        ref: uuid.UUID
        colour: Colour
        kind: Literal["a", "b"]
        code: Annotated[str, Field(pattern=NOTICE_VERSION)]
        other: Annotated[str, StringConstraints(pattern=NOTICE_VERSION)] | None = None

    assert REGISTRY["test.safe"] is Safe


@pytest.mark.parametrize(
    "annotation",
    [
        str,
        str | None,
        Annotated[str, Field(max_length=10)],
        Annotated[str, Field(pattern=".*")],
        Annotated[str, Field(pattern=r"^[a-z]{1,8}$")],
        dict[str, str],
        list[int],
        Nested,
        float,
    ],
    ids=[
        "str",
        "optional str",
        "length-only str",
        "match-anything pattern",
        "unreviewed pattern",
        "dict",
        "list",
        "nested model",
        "float",
    ],
)
def test_free_text_and_structured_fields_are_refused(annotation: Any) -> None:
    with pytest.raises(AuditEventError, match="no free text"):
        type(
            "Leaky",
            (AuditEvent,),
            {
                "__annotations__": {"value": annotation},
                "action": "test.leaky",
                "actor_types": actors("user"),
            },
        )
    assert "test.leaky" not in REGISTRY


@pytest.mark.parametrize("action", ["leaky", "Test.leaky", "test.", "test leaky", ""])
def test_malformed_action_names_are_refused(action: str) -> None:
    with pytest.raises(AuditEventError, match="dotted lower-case"):
        type("Bad", (AuditEvent,), {"action": action, "actor_types": actors("user")})


def test_duplicate_and_incomplete_events_are_refused() -> None:
    with pytest.raises(AuditEventError, match="already registered"):
        type("Dup", (AuditEvent,), {"action": "auth.logout", "actor_types": actors("user")})
    with pytest.raises(AuditEventError, match="actor_types"):
        type("NoActors", (AuditEvent,), {"action": "test.no_actors"})
    with pytest.raises(AuditEventError, match="dotted lower-case"):
        # A subclass must declare its own action rather than inherit one.
        type("Inherited", (events.AuthLogout,), {})
    with pytest.raises(AuditEventError, match="system_actor"):
        type(
            "NoSystemActor", (AuditEvent,), {"action": "test.sys", "actor_types": actors("system")}
        )
    with pytest.raises(AuditEventError, match="system_actor"):
        type(
            "FreeTextActor",
            (AuditEvent,),
            {
                "action": "test.sys",
                "actor_types": actors("system"),
                "system_actor": "synthetic.person@example.invalid",
            },
        )
    with pytest.raises(AuditEventError, match="break-glass"):
        type("Admin", (AuditEvent,), {"action": "test.admin", "actor_types": actors("admin")})


def test_event_payloads_are_strict_and_closed() -> None:
    with pytest.raises(ValidationError):
        events.AuthSignedIn(new_user=True, email="synthetic@example.invalid")  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        events.AuthSignedIn(new_user="yes")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        events.AuthRevokeAll(sessions_revoked="3")  # type: ignore[arg-type]


class FakeConnection:
    def __init__(self) -> None:
        self.params: list[dict[str, Any]] = []

    async def execute(self, _statement: Any, params: dict[str, Any]) -> None:
        self.params.append(params)


@pytest.mark.anyio
async def test_record_writes_the_event_contract() -> None:
    fake = FakeConnection()
    family = uuid.uuid4()
    await audit.record(
        cast(AsyncConnection, fake),
        events.AuthSignedIn(new_user=True),
        user_id=USER,
        actor_type="user",
        entity_id=family,
    )
    await audit.record(
        cast(AsyncConnection, fake), events.AuthUserCreated(), user_id=USER, actor_type="system"
    )
    signed_in, created = fake.params
    assert signed_in["actor_id"] == str(USER)  # derived, never passed in
    assert created["actor_id"] == "auth" and created["entity_id"] is None
    params = signed_in
    assert params["action"] == "auth.signed_in"
    assert params["entity_type"] == "auth_session_family"
    assert params["entity_id"] == str(family)
    assert json.loads(params["metadata"]) == {"new_user": True}


@pytest.mark.anyio
async def test_record_refuses_contract_violations() -> None:
    fake = cast(AsyncConnection, FakeConnection())
    with pytest.raises(AuditEventError, match="actor_type"):
        await audit.record(fake, events.AuthUserCreated(), user_id=USER, actor_type="user")
    with pytest.raises(AuditEventError, match="entity"):
        await audit.record(
            fake, events.AuthUserCreated(), user_id=USER, actor_type="system", entity_id=USER
        )
    with pytest.raises(AuditEventError, match="entity"):
        await audit.record(fake, events.AuthLogout(), user_id=USER, actor_type="user")
    leaky: Any = "synthetic.person@example.invalid"
    with pytest.raises(AuditEventError, match="must be a UUID"):
        await audit.record(
            fake, events.AuthLogout(), user_id=USER, actor_type="user", entity_id=leaky
        )
    with pytest.raises(AuditEventError, match="must be a UUID"):
        await audit.record(
            fake, events.AuthRevokeAll(sessions_revoked=1), user_id=leaky, actor_type="user"
        )
    with pytest.raises(AuditEventError, match="actor_type"):
        await audit.record(
            fake, events.AuthRevokeAll(sessions_revoked=1), user_id=USER, actor_type="admin"
        )
    with pytest.raises(TypeError):
        await audit.record(  # type: ignore[call-arg]
            fake,
            events.AuthLogout(),
            user_id=USER,
            actor_type="user",
            entity_id=USER,
            actor_id=leaky,
        )
    del REGISTRY["auth.logout"]
    with pytest.raises(AuditEventError, match="not a registered"):
        await audit.record(fake, events.AuthLogout(), user_id=USER, actor_type="user")
