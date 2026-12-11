"""Consent centre endpoints (FR-PRV-001, D-013, TRD §4.4).

Only the signed-in user can change consent (T3): every endpoint needs an active session
and account, and runs as ``forma_app`` for that user. No agent tool writes consent.
Re-sending the current state is a no-op, so retries are safe without stored keys.
"""

from datetime import datetime
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api.auth import CurrentSession
from app.api.problems import ProblemError
from app.consent import service
from app.consent.notices import VERSION_PATTERN, Locale, NoticeRegistry
from app.consent.purposes import DEPENDS_ON, GROUP_OF, PURPOSES, Group, Purpose, Source

router = APIRouter(prefix="/v1/consents", tags=["consent"])


class ConsentItem(BaseModel):
    purpose: Purpose
    group: Group
    depends_on: Purpose | None
    granted: bool | None = Field(description="null: never asked (not granted)")
    notice_version: str | None
    current_notice_version: str
    reconsent_required: bool
    decided_at: datetime | None
    source: str | None


class ConsentList(BaseModel):
    purposes: list[ConsentItem]


class Notice(BaseModel):
    purpose: Purpose
    version: str
    locale: Locale
    status: Literal["draft", "approved"]
    text: str


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: Purpose
    granted: StrictBool
    # Required to grant (must be the notice shown); optional to decline or withdraw.
    notice_version: str | None = Field(default=None, pattern=VERSION_PATTERN)


class ConsentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 'voice' is listed so it gets a specific refusal rather than a generic one (D-013).
    source: Literal["onboarding", "settings", "in_context", "voice"]
    decisions: list[DecisionIn] = Field(min_length=1, max_length=len(PURPOSES))


def _engine(request: Request) -> AsyncEngine:
    engine: AsyncEngine = request.app.state.engine
    return engine


def notice_registry(request: Request) -> NoticeRegistry:
    return cast(NoticeRegistry, request.app.state.consent_notices)


Notices = Annotated[NoticeRegistry, Depends(notice_registry)]


def _listing(registry: NoticeRegistry, states: list[service.ConsentState]) -> ConsentList:
    return ConsentList(
        purposes=[
            ConsentItem(
                purpose=s.purpose,
                group=GROUP_OF[s.purpose],
                depends_on=DEPENDS_ON.get(s.purpose),
                granted=s.granted,
                notice_version=s.notice_version,
                current_notice_version=registry.current(s.purpose).version,
                reconsent_required=s.reconsent_required,
                decided_at=s.decided_at,
                source=s.source,
            )
            for s in states
        ]
    )


@router.get("", response_model=ConsentList)
async def list_consents(
    request: Request, session: CurrentSession, registry: Notices
) -> ConsentList:
    states = await service.list_states(_engine(request), session.user_id, registry)
    return _listing(registry, states)


@router.get("/notices/{purpose}", response_model=Notice)
async def get_notice(
    purpose: Purpose,
    _session: CurrentSession,
    registry: Notices,
    locale: Annotated[Locale, Query()] = "en",
) -> Notice:
    text = registry.text(purpose, locale)
    if text is None:
        raise ProblemError(404, "notice-locale-unavailable", "No notice in that language yet.")
    current = registry.current(purpose)
    return Notice(
        purpose=purpose, version=current.version, locale=locale, status=current.status, text=text
    )


@router.post("", response_model=ConsentList)
async def change_consents(
    request: Request,
    body: ConsentRequest,
    session: CurrentSession,
    registry: Notices,
    _idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ConsentList:
    if body.source == "voice":
        raise ProblemError(
            422,
            "consent-source-not-allowed",
            "Consent can't be changed by voice yet; use the consent screen.",
        )
    source: Source = body.source
    outcome = await service.apply_decisions(
        _engine(request),
        session.user_id,
        registry,
        source=source,
        decisions=[
            service.Decision(d.purpose, d.granted, d.notice_version) for d in body.decisions
        ],
    )
    match outcome:
        case service.Applied(states=states):
            return _listing(registry, states)
        case service.NoticeOutdated(purpose=purpose, current_version=current):
            raise ProblemError(
                409,
                "notice-outdated",
                "The notice has changed; show the current version and ask again.",
                extensions={"purpose": purpose, "current_notice_version": current},
            )
        case service.DependencyMissing(purpose=purpose, requires=requires):
            raise ProblemError(
                422,
                "consent-dependency",
                "This choice needs another one to be on first.",
                extensions={"purpose": purpose, "requires": requires},
            )
        case service.DuplicatePurpose(purpose=purpose):
            raise ProblemError(
                422,
                "duplicate-purpose",
                "Each purpose may appear once.",
                extensions={"purpose": purpose},
            )
