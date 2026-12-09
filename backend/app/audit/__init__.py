"""Append-only audit events (DATABASE_SCHEMA ``audit_events``).

Metadata must never contain raw content or PII: no Apple ``sub``, email, tokens or IPs.
"""

import json
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

ActorType = Literal["user", "agent", "system", "admin"]
MetadataValue = str | int | bool | None


async def record(
    conn: AsyncConnection,
    *,
    action: str,
    actor_type: ActorType,
    user_id: UUID | None,
    actor_id: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    metadata: dict[str, MetadataValue] | None = None,
) -> None:
    """Insert one event in the caller's transaction (and therefore its role)."""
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
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "metadata": json.dumps(metadata or {}, separators=(",", ":")),
        },
    )
