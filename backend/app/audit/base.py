"""Typed audit events (D-014, DATABASE_SCHEMA §14).

Every audit action is a subclass of :class:`AuditEvent`. Its fields are the event's metadata,
and they are checked when the class is defined: only enums/``Literal``, ``bool``, ``int``,
``UUID`` and strings constrained to a *reviewed* format (``app.audit.formats``) are allowed.
Free-text strings are refused, so raw content and PII (names, emails, Apple ``sub``, tokens,
IPs) have no field to land in. Identifiers outside the metadata are not free text either:
``record`` derives the actor id and takes entity ids only as UUIDs.
"""

import enum
import re
import types
from collections.abc import Sequence
from typing import Annotated, Any, ClassVar, Literal, Union, get_args, get_origin
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.audit.formats import REVIEWED_STRING_PATTERNS

ActorType = Literal["user", "agent", "system", "admin"]

_ACTION = re.compile(r"^[a-z_]+(\.[a-z_]+)+$")
SYSTEM_ACTOR = re.compile(r"^[a-z_]{1,32}$")
_SAFE_TYPES: tuple[type, ...] = (bool, int, UUID)

REGISTRY: dict[str, type["AuditEvent"]] = {}


class AuditEventError(TypeError):
    """An audit event class or call that could leak data or break the audit contract."""


def actors(*names: ActorType) -> frozenset[ActorType]:
    return frozenset(names)


def _is_safe(annotation: object, metadata: Sequence[object]) -> bool:
    origin = get_origin(annotation)
    if origin is Annotated:
        base, *extra = get_args(annotation)
        return _is_safe(base, [*metadata, *extra])
    if origin is Union or origin is types.UnionType:
        return all(arg is type(None) or _is_safe(arg, metadata) for arg in get_args(annotation))
    if origin is Literal:
        return all(isinstance(arg, str | int | bool) for arg in get_args(annotation))
    if not isinstance(annotation, type):
        return False
    if annotation in _SAFE_TYPES or issubclass(annotation, enum.Enum):
        return True
    if annotation is str:
        return any(getattr(item, "pattern", None) in REVIEWED_STRING_PATTERNS for item in metadata)
    return False


class AuditEvent(BaseModel):
    """Base for audit events. Subclasses set the class variables and declare metadata fields."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    action: ClassVar[str]
    actor_types: ClassVar[frozenset[ActorType]]
    entity_type: ClassVar[str | None] = None
    # Fixed actor id for system events (e.g. "auth"); user events use the user's id.
    system_actor: ClassVar[str | None] = None

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: Any) -> None:
        super().__pydantic_init_subclass__(**kwargs)
        register(cls)


def register(cls: type[AuditEvent]) -> None:
    """Check an event class and add it to the registry (called on class definition)."""
    action = cls.__dict__.get("action")
    if not isinstance(action, str) or not _ACTION.fullmatch(action):
        raise AuditEventError(f"{cls.__name__}: action must be dotted lower-case, got {action!r}")
    if action in REGISTRY:
        raise AuditEventError(f"{cls.__name__}: action {action!r} is already registered")
    actor_types = cls.__dict__.get("actor_types")
    if not actor_types:
        raise AuditEventError(f"{cls.__name__}: actor_types must be set")
    if "admin" in actor_types:
        raise AuditEventError(f"{cls.__name__}: admin events come from break-glass, not the API")
    if "system" in actor_types and not SYSTEM_ACTOR.fullmatch(cls.system_actor or ""):
        raise AuditEventError(f"{cls.__name__}: system events need a lower-case system_actor")
    for name, field in cls.model_fields.items():
        if not _is_safe(field.annotation, field.metadata):
            raise AuditEventError(
                f"{cls.__name__}.{name}: audit metadata must be an enum/Literal, bool, int,"
                " UUID or a str with a reviewed pattern from app.audit.formats (no free text)"
            )
    REGISTRY[action] = cls
