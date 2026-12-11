"""Every audit action the backend writes, with its metadata fields.

Keep all events in this file so a reviewer can see, in one place, everything the audit log
can hold. Adding an event: subclass ``AuditEvent``; fields are checked on definition.
"""

from typing import Annotated

from pydantic import Field

from app.audit.base import AuditEvent, actors
from app.consent.notices import VERSION_PATTERN
from app.consent.purposes import Purpose, Source

SESSION_FAMILY = "auth_session_family"
CONSENT_RECORD = "consent_record"

NoticeVersion = Annotated[str, Field(pattern=VERSION_PATTERN)]


class AuthUserCreated(AuditEvent):
    action = "auth.user_created"
    actor_types = actors("system")
    system_actor = "auth"


class AuthSignedIn(AuditEvent):
    action = "auth.signed_in"
    actor_types = actors("user")
    entity_type = SESSION_FAMILY

    new_user: bool


class AuthRefreshReuseDetected(AuditEvent):
    action = "auth.refresh_reuse_detected"
    actor_types = actors("system")
    system_actor = "auth"
    entity_type = SESSION_FAMILY

    generation_presented: int


class AuthLogout(AuditEvent):
    action = "auth.logout"
    actor_types = actors("user")
    entity_type = SESSION_FAMILY


class AuthRevokeAll(AuditEvent):
    action = "auth.revoke_all"
    actor_types = actors("user")

    sessions_revoked: int


class ConsentGranted(AuditEvent):
    action = "consent.granted"
    actor_types = actors("user")
    entity_type = CONSENT_RECORD

    purpose: Purpose
    notice_version: NoticeVersion
    source: Source


class ConsentDeclined(AuditEvent):
    """A first answer of no (nothing was granted before)."""

    action = "consent.declined"
    actor_types = actors("user")
    entity_type = CONSENT_RECORD

    purpose: Purpose
    notice_version: NoticeVersion
    source: Source


class ConsentWithdrawn(AuditEvent):
    """A grant taken back; ``cascaded_from`` names the parent purpose when withdrawn with it."""

    action = "consent.withdrawn"
    actor_types = actors("user")
    entity_type = CONSENT_RECORD

    purpose: Purpose
    notice_version: NoticeVersion
    source: Source
    cascaded_from: Purpose | None = None
