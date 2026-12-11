"""Consent purposes, their dependencies and UI groups (FR-PRV-001, D-013).

Pure data, no I/O. Purposes match the ``consent_records.purpose`` CHECK constraint.
"""

from typing import Literal, get_args

Purpose = Literal[
    "memory",
    "health_data",
    "voice_processing",
    "transcript_retention",
    "cloud_image_processing",
    "physique_photos",
    "notifications",
    "alarms",
    "voip_calls",
    "call_recording",
    "healthkit",
    "calendar",
    "model_improvement",
    "ai_provider_sharing",
]
PURPOSES: tuple[Purpose, ...] = get_args(Purpose)

# Sources the API accepts. 'voice' is in the table's CHECK but refused until spoken consent
# is designed: changing consent is a T3 (user-only) action (D-013).
Source = Literal["onboarding", "settings", "in_context"]
SOURCES: tuple[Source, ...] = get_args(Source)

# A dependent purpose needs its parent granted, and is withdrawn when the parent is.
DEPENDS_ON: dict[Purpose, Purpose] = {
    "transcript_retention": "voice_processing",
    "call_recording": "voip_calls",
    "physique_photos": "cloud_image_processing",
}

Group = Literal[
    "memory",
    "health_data",
    "voice",
    "images",
    "calls",
    "reminders",
    "integrations",
    "ai_providers",
    "model_improvement",
]

# How the consent centre groups purposes (PRD FR-PRV-001 lists memory, health data, voice,
# cloud image processing, calls and model improvement; the rest are grouped alongside).
GROUP_OF: dict[Purpose, Group] = {
    "memory": "memory",
    "health_data": "health_data",
    "healthkit": "health_data",
    "voice_processing": "voice",
    "transcript_retention": "voice",
    "cloud_image_processing": "images",
    "physique_photos": "images",
    "voip_calls": "calls",
    "call_recording": "calls",
    "notifications": "reminders",
    "alarms": "reminders",
    "calendar": "integrations",
    "ai_provider_sharing": "ai_providers",
    "model_improvement": "model_improvement",
}


def ancestors(purpose: Purpose) -> list[Purpose]:
    """Parents of ``purpose``, nearest first."""
    chain: list[Purpose] = []
    current = DEPENDS_ON.get(purpose)
    while current is not None:
        if current in chain or current == purpose:
            raise ValueError(f"consent dependency cycle at {purpose}")
        chain.append(current)
        current = DEPENDS_ON.get(current)
    return chain


def dependents(purpose: Purpose) -> list[Purpose]:
    """Every purpose that (transitively) depends on ``purpose``."""
    return [p for p in PURPOSES if purpose in ancestors(p)]
