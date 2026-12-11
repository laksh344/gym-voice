"""Consent records as a supersede chain (D-013, DATABASE_SCHEMA §15).

A purpose's current decision is its open row (``withdrawn_at IS NULL``); no row means it was
never asked, which counts as not granted. A change closes the open row and inserts the new
decision, so history is never edited or deleted. Each user's changes are serialized by a
transaction-scoped advisory lock. Timestamps come from the database clock.

``plan_changes`` is pure (no I/O) so the dependency and notice rules are unit-testable;
``apply_decisions`` locks, reads, plans, writes and audits in one transaction.
"""

import hashlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app import audit
from app.consent.notices import NoticeRegistry
from app.consent.purposes import PURPOSES, Purpose, Source, ancestors
from app.db import user_transaction


@dataclass(frozen=True)
class Decision:
    purpose: Purpose
    granted: bool
    notice_version: str | None = None


@dataclass(frozen=True)
class ConsentState:
    purpose: Purpose
    granted: bool | None
    notice_version: str | None
    decided_at: datetime | None
    source: str | None
    reconsent_required: bool


@dataclass(frozen=True)
class Change:
    purpose: Purpose
    kind: Literal["granted", "declined", "withdrawn"]
    notice_version: str
    cascaded_from: Purpose | None = None


@dataclass(frozen=True)
class Applied:
    states: list[ConsentState]
    changes: list[Change]


@dataclass(frozen=True)
class DuplicatePurpose:
    purpose: Purpose


@dataclass(frozen=True)
class NoticeOutdated:
    purpose: Purpose
    current_version: str


@dataclass(frozen=True)
class DependencyMissing:
    purpose: Purpose
    requires: Purpose


PlanError = DuplicatePurpose | NoticeOutdated | DependencyMissing
ApplyOutcome = Applied | PlanError


@dataclass(frozen=True)
class Current:
    """The open row's decision for one purpose."""

    granted: bool
    notice_version: str


def plan_changes(
    registry: NoticeRegistry, current: dict[Purpose, Current], decisions: Sequence[Decision]
) -> list[Change] | PlanError:
    """Decide which rows to write. Re-sending the current state yields no change."""
    requested: dict[Purpose, bool] = {}
    for decision in decisions:
        if decision.purpose in requested:
            return DuplicatePurpose(decision.purpose)
        requested[decision.purpose] = decision.granted
        notice = registry.current(decision.purpose).version
        if decision.granted and decision.notice_version != notice:
            return NoticeOutdated(decision.purpose, notice)

    final: dict[Purpose, bool] = {p: c.granted for p, c in current.items()}
    final.update(requested)

    cascaded: dict[Purpose, Purpose] = {}
    for purpose in PURPOSES:
        if not final.get(purpose):
            continue
        missing: Purpose | None = next((a for a in ancestors(purpose) if not final.get(a)), None)
        if missing is None:
            continue
        if requested.get(purpose):
            return DependencyMissing(purpose, missing)
        final[purpose] = False
        cascaded[purpose] = missing

    changes: list[Change] = []
    for purpose in PURPOSES:
        if purpose not in requested and purpose not in cascaded:
            continue
        granted = final[purpose]
        notice = registry.current(purpose).version
        before = current.get(purpose)
        if before is not None and before.granted == granted:
            if not granted or before.notice_version == notice:
                continue
        if granted:
            kind: Literal["granted", "declined", "withdrawn"] = "granted"
        elif before is not None and before.granted:
            kind = "withdrawn"
        else:
            kind = "declined"
        changes.append(Change(purpose, kind, notice, cascaded.get(purpose)))
    return changes


def _consent_lock_key(user_id: UUID) -> int:
    digest = hashlib.sha256(b"forma:consent:" + user_id.bytes).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


async def _open_rows(
    conn: AsyncConnection, user_id: UUID, purposes: Iterable[Purpose] | None = None
) -> dict[Purpose, RowMapping]:
    params: dict[str, Any] = {"uid": user_id}
    sql = (
        "SELECT purpose, granted, notice_version, source, granted_at FROM consent_records"
        " WHERE user_id = :uid AND withdrawn_at IS NULL"
    )
    if purposes is not None:
        sql += " AND purpose = ANY(:purposes)"
        params["purposes"] = list(purposes)
    rows = (await conn.execute(text(sql), params)).mappings().all()
    return {row["purpose"]: row for row in rows}


def _states(registry: NoticeRegistry, rows: dict[Purpose, RowMapping]) -> list[ConsentState]:
    states: list[ConsentState] = []
    for purpose in PURPOSES:
        row = rows.get(purpose)
        if row is None:
            states.append(ConsentState(purpose, None, None, None, None, False))
            continue
        granted = bool(row["granted"])
        states.append(
            ConsentState(
                purpose=purpose,
                granted=granted,
                notice_version=row["notice_version"],
                decided_at=row["granted_at"],
                source=row["source"],
                reconsent_required=granted
                and registry.reconsent_required(purpose, row["notice_version"]),
            )
        )
    return states


async def list_states(
    engine: AsyncEngine, user_id: UUID, registry: NoticeRegistry
) -> list[ConsentState]:
    async with user_transaction(engine, user_id) as conn:
        return _states(registry, await _open_rows(conn, user_id))


async def apply_decisions(
    engine: AsyncEngine,
    user_id: UUID,
    registry: NoticeRegistry,
    *,
    source: Source,
    decisions: Sequence[Decision],
) -> ApplyOutcome:
    """Apply a batch atomically: every decision is written, or none (a plan error)."""
    async with user_transaction(engine, user_id) as conn:
        await conn.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": _consent_lock_key(user_id)}
        )
        rows = await _open_rows(conn, user_id)
        current: dict[Purpose, Current] = {
            p: Current(bool(r["granted"]), str(r["notice_version"])) for p, r in rows.items()
        }
        planned = plan_changes(registry, current, decisions)
        if not isinstance(planned, list):
            return planned
        for change in planned:
            await _write(conn, user_id, source, change)
        return Applied(_states(registry, await _open_rows(conn, user_id)), planned)


async def _write(conn: AsyncConnection, user_id: UUID, source: Source, change: Change) -> None:
    await conn.execute(
        text(
            "UPDATE consent_records SET withdrawn_at = now()"
            " WHERE user_id = :uid AND purpose = :purpose AND withdrawn_at IS NULL"
        ),
        {"uid": user_id, "purpose": change.purpose},
    )
    record_id = (
        await conn.execute(
            text(
                "INSERT INTO consent_records (user_id, purpose, granted, notice_version, source)"
                " VALUES (:uid, :purpose, :granted, :notice, :source) RETURNING id"
            ),
            {
                "uid": user_id,
                "purpose": change.purpose,
                "granted": change.kind == "granted",
                "notice": change.notice_version,
                "source": source,
            },
        )
    ).scalar_one()
    event: audit.AuditEvent
    if change.kind == "granted":
        event = audit.events.ConsentGranted(
            purpose=change.purpose, notice_version=change.notice_version, source=source
        )
    elif change.kind == "declined":
        event = audit.events.ConsentDeclined(
            purpose=change.purpose, notice_version=change.notice_version, source=source
        )
    else:
        event = audit.events.ConsentWithdrawn(
            purpose=change.purpose,
            notice_version=change.notice_version,
            source=source,
            cascaded_from=change.cascaded_from,
        )
    await audit.record(
        conn,
        event,
        user_id=user_id,
        actor_type="user",
        actor_id=str(user_id),
        entity_id=str(record_id),
    )


async def require_consent(
    conn: AsyncConnection, user_id: UUID, registry: NoticeRegistry, *purposes: Purpose
) -> bool:
    """The single exact-match consent check for features (no embeddings, no LLM).

    True only if every purpose, and every purpose it depends on, has a current grant whose
    notice is still covered (no later material notice). Run inside a user transaction.
    """
    needed: set[Purpose] = set(purposes)
    for purpose in purposes:
        needed.update(ancestors(purpose))
    rows = await _open_rows(conn, user_id, sorted(needed))
    for purpose in needed:
        row = rows.get(purpose)
        if row is None or not row["granted"]:
            return False
        if registry.reconsent_required(purpose, row["notice_version"]):
            return False
    return True
