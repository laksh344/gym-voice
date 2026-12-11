"""String formats reviewed for audit metadata (D-014).

An audit metadata ``str`` field must carry one of these exact patterns. Each is anchored,
bounded and cannot hold names, emails, tokens or other free text. Adding a format is a
privacy review: keep it here, with a comment saying what it is for.
"""

# Consent notice versions, e.g. "2026-12-11.1" (D-013).
NOTICE_VERSION = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9]{1,4}$"

REVIEWED_STRING_PATTERNS: frozenset[str] = frozenset({NOTICE_VERSION})
