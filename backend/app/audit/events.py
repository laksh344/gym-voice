"""Every audit action the backend writes, with its metadata fields.

Keep all events in this file so a reviewer can see, in one place, everything the audit log
can hold. Adding an event: subclass ``AuditEvent``; fields are checked on definition.
"""

from app.audit.base import AuditEvent, actors

SESSION_FAMILY = "auth_session_family"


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
