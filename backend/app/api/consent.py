"""Consent centre endpoints (FR-PRV-001, D-013, TRD §4.4).

Only the signed-in user can change consent (T3): every endpoint needs an active session and
account, and a change re-checks both inside its transaction. No agent tool writes consent.
``POST /v1/consents`` requires an ``Idempotency-Key``: the reply is stored with the change,
a retry within 48 h gets the same reply, and a key is never applied twice.

Current notice versions come from the published catalog in the database, so every instance
agrees; this instance's files only supply the text, and only if it matches the published
hash.
"""

import hashlib
import json
import uuid
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api.auth import CurrentSession
from app.api.problems import PROBLEM_JSON, ProblemError, problem_body
from app.auth.runtime import auth_runtime
from app.consent import service
from app.consent.notices import VERSION_PATTERN, Locale, NoticeRegistry, text_sha256
from app.consent.publish import published_catalog
from app.consent.purposes import DEPENDS_ON, GROUP_OF, PURPOSES, Group, Purpose, Source
from app.db import user_transaction

router = APIRouter(prefix="/v1/consents", tags=["consent"])

_BEARER_CHALLENGE = {"WWW-Authenticate": 'Bearer error="invalid_token"'}
IdempotencyKeyHeader = Annotated[str | None, Header(alias="Idempotency-Key")]


class ConsentItem(BaseModel):
    purpose: Purpose
    group: Group
    depends_on: Purpose | None
    granted: bool | None = Field(description="null: never asked (not granted)")
    notice_version: str | None = Field(
        description="null when never asked, or for a withdrawal recorded before 0004 (not stored)"
    )
    current_notice_version: str | None = Field(description="null: no notice published yet")
    reconsent_required: bool
    decided_at: datetime | None
    source: str | None = Field(
        description="null when never asked, or for a withdrawal recorded before 0004 (not stored)"
    )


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


def _listing(states: list[service.ConsentState]) -> ConsentList:
    return ConsentList(
        purposes=[
            ConsentItem(
                purpose=s.purpose,
                group=GROUP_OF[s.purpose],
                depends_on=DEPENDS_ON.get(s.purpose),
                granted=s.granted,
                notice_version=s.notice_version,
                current_notice_version=s.current_notice_version,
                reconsent_required=s.reconsent_required,
                decided_at=s.decided_at,
                source=s.source,
            )
            for s in states
        ]
    )


def _problem(status: int, slug: str, detail: str, **extensions: Any) -> tuple[int, dict[str, Any]]:
    return status, {**problem_body(status, slug, detail), **extensions}


def _render(outcome: service.Decided) -> tuple[int, dict[str, Any]]:
    """The reply for a decided outcome; stored under the Idempotency-Key with the change."""
    match outcome:
        case service.Applied(states=states):
            return 200, _listing(states).model_dump(mode="json")
        case service.NoticeOutdated(purpose=purpose, current_version=current):
            return _problem(
                409,
                "notice-outdated",
                "The notice has changed; show the current version and ask again.",
                purpose=purpose,
                current_notice_version=current,
            )
        case service.DependencyMissing(purpose=purpose, requires=requires):
            return _problem(
                422,
                "consent-dependency",
                "This choice needs another one to be on (and up to date) first.",
                purpose=purpose,
                requires=requires,
            )
        case service.DuplicatePurpose(purpose=purpose):
            return _problem(
                422, "duplicate-purpose", "Each purpose may appear once.", purpose=purpose
            )
        case service.NoticeUnpublished(purpose=purpose):
            return _problem(
                503,
                "notice-unpublished",
                "This choice isn't available yet; try again later.",
                purpose=purpose,
            )


def _reply(status: int, body: dict[str, Any], *, replayed: bool = False) -> JSONResponse:
    headers = {"Idempotent-Replayed": "true"} if replayed else {}
    media_type = PROBLEM_JSON if status >= 400 else "application/json"
    return JSONResponse(body, status_code=status, media_type=media_type, headers=headers)


@router.get("", response_model=ConsentList)
async def list_consents(request: Request, session: CurrentSession) -> ConsentList:
    return _listing(await service.list_states(_engine(request), session.user_id))


@router.get("/notices/{purpose}", response_model=Notice)
async def get_notice(
    request: Request,
    purpose: Purpose,
    session: CurrentSession,
    registry: Notices,
    locale: Annotated[Locale, Query()] = "en",
) -> Notice:
    async with user_transaction(_engine(request), session.user_id) as conn:
        current = (await published_catalog(conn)).current(purpose)
    if current is None:
        raise ProblemError(503, "notice-unpublished", "This notice isn't available yet.")
    if locale not in current.sha256:
        raise ProblemError(404, "notice-locale-unavailable", "No notice in that language yet.")
    text = registry.text(purpose, current.version, locale)
    if text is None or text_sha256(text) != current.sha256[locale]:
        # This instance doesn't have the published text (mid-deploy); never show other text.
        raise ProblemError(503, "notice-unavailable", "This notice isn't available here yet.")
    return Notice(
        purpose=purpose, version=current.version, locale=locale, status=current.status, text=text
    )


@router.post("", response_model=ConsentList)
async def change_consents(
    request: Request,
    body: ConsentRequest,
    session: CurrentSession,
    idempotency_key: IdempotencyKeyHeader = None,
) -> JSONResponse:
    try:
        key = uuid.UUID(idempotency_key or "")
    except ValueError:
        raise ProblemError(
            400, "idempotency-key-required", "Send a UUID Idempotency-Key header."
        ) from None
    if body.source == "voice":
        raise ProblemError(
            422,
            "consent-source-not-allowed",
            "Consent can't be changed by voice yet; use the consent screen.",
        )
    source: Source = body.source
    settings = auth_runtime(request).settings
    fingerprint = hashlib.sha256(
        json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()
    ).digest()
    outcome = await service.apply_decisions(
        _engine(request),
        user_id=session.user_id,
        session_id=session.session_id,
        source=source,
        decisions=[
            service.Decision(d.purpose, d.granted, d.notice_version) for d in body.decisions
        ],
        idempotency=service.Idempotency(
            key, fingerprint, timedelta(seconds=settings.idempotency_window_s)
        ),
        render=_render,
    )
    match outcome:
        case service.SessionInactive():
            raise ProblemError(401, "invalid-token", "Sign in again.", _BEARER_CHALLENGE)
        case service.IdempotencyKeyReused():
            raise ProblemError(
                422,
                "idempotency-key-reused",
                "This Idempotency-Key was used for a different request.",
            )
        case service.IdempotencyKeyExpired():
            raise ProblemError(
                422,
                "idempotency-key-expired",
                "This Idempotency-Key has expired; send the request with a new key.",
            )
        case service.Replayed(status=status, body=stored):
            return _reply(status, stored, replayed=True)
        case _:
            status, reply = _render(outcome)
            return _reply(status, reply)
