"""Append-only audit events (DATABASE_SCHEMA ``audit_events``, §14).

Events are typed (``app.audit.events``); metadata can never hold raw content or PII.
The database also scopes inserts per role: ``forma_app`` only for the session's user,
``forma_auth`` only ``auth.*`` actions.
"""

import json
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.audit import events
from app.audit.base import REGISTRY, ActorType, AuditEvent, AuditEventError

__all__ = ["REGISTRY", "ActorType", "AuditEvent", "AuditEventError", "events", "record"]


async def record(
    conn: AsyncConnection,
    event: AuditEvent,
    *,
    user_id: UUID,
    actor_type: ActorType,
    actor_id: str | None = None,
    entity_id: str | None = None,
) -> None:
    """Insert one event in the caller's transaction (and therefore its role)."""
    cls = type(event)
    if REGISTRY.get(cls.action) is not cls:
        raise AuditEventError(f"{cls.__name__} is not a registered audit event")
    if actor_type not in cls.actor_types:
        raise AuditEventError(f"{cls.action} cannot be recorded with actor_type {actor_type!r}")
    if entity_id is not None and cls.entity_type is None:
        raise AuditEventError(f"{cls.action} has no entity type, so it takes no entity_id")
    await conn.execute(
        text(
            "INSERT INTO audit_events"
            " (user_id, actor_type, actor_id, action, entity_type, entity_id, metadata)"
            " VALUES (:user_id, :actor_type, :actor_id, :action, :entity_type, :entity_id,"
            " CAST(:metadata AS jsonb))"
        ),
        {
            "user_id": user_id,
            "actor_type": actor_type,
            "actor_id": actor_id,
            "action": cls.action,
            "entity_type": cls.entity_type,
            "entity_id": entity_id,
            "metadata": json.dumps(
                event.model_dump(mode="json", exclude_none=True), separators=(",", ":")
            ),
        },
    )
