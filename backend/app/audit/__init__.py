"""Append-only audit events (DATABASE_SCHEMA ``audit_events``, §14).

Events are typed (``app.audit.events``); metadata can never hold raw content or PII. No
identifier is free text either: the actor id is derived (the user's id for user events, the
event's fixed ``system_actor`` for system events) and entity ids are UUIDs. The database
also scopes inserts per role and checks the same shapes.
"""

import json
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.audit import events
from app.audit.base import REGISTRY, ActorType, AuditEvent, AuditEventError

__all__ = ["REGISTRY", "ActorType", "AuditEvent", "AuditEventError", "events", "record"]


def _is_uuid(value: object) -> bool:
    """Runtime guard: callers outside the type checker must not pass free-text ids."""
    return isinstance(value, UUID)


def _actor_id(cls: type[AuditEvent], actor_type: ActorType, user_id: UUID) -> str | None:
    if actor_type == "user":
        return str(user_id)
    if actor_type == "system":
        return cls.system_actor
    if actor_type == "agent":
        return None  # agent runs get a typed id with the agent runtime (M2)
    raise AuditEventError("admin events come from the break-glass path, never the API")


async def record(
    conn: AsyncConnection,
    event: AuditEvent,
    *,
    user_id: UUID,
    actor_type: ActorType,
    entity_id: UUID | None = None,
    occurred_at: datetime | None = None,
) -> None:
    """Insert one event in the caller's transaction (and therefore its role).

    ``occurred_at`` defaults to the transaction's start (``now()``). Pass the time the
    recorded change took effect when the caller computed one, so audit order matches it.
    """
    cls = type(event)
    if REGISTRY.get(cls.action) is not cls:
        raise AuditEventError(f"{cls.__name__} is not a registered audit event")
    if actor_type not in cls.actor_types:
        raise AuditEventError(f"{cls.action} cannot be recorded with actor_type {actor_type!r}")
    if (entity_id is None) != (cls.entity_type is None):
        raise AuditEventError(f"{cls.action}: entity_id is required exactly when it has an entity")
    if entity_id is not None and not _is_uuid(entity_id):
        raise AuditEventError(f"{cls.action}: entity_id must be a UUID")
    if not _is_uuid(user_id):
        raise AuditEventError(f"{cls.action}: user_id must be a UUID")
    await conn.execute(
        text(
            "INSERT INTO audit_events"
            " (user_id, actor_type, actor_id, action, entity_type, entity_id, metadata,"
            " occurred_at)"
            " VALUES (:user_id, :actor_type, :actor_id, :action, :entity_type, :entity_id,"
            " CAST(:metadata AS jsonb), COALESCE(CAST(:occurred_at AS timestamptz), now()))"
        ),
        {
            "user_id": user_id,
            "actor_type": actor_type,
            "actor_id": _actor_id(cls, actor_type, user_id),
            "action": cls.action,
            "entity_type": cls.entity_type,
            "entity_id": None if entity_id is None else str(entity_id),
            "metadata": json.dumps(
                event.model_dump(mode="json", exclude_none=True), separators=(",", ":")
            ),
            "occurred_at": occurred_at,
        },
    )
