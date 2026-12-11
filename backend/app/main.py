"""FastAPI application factory.

Run with: ``uvicorn app.main:create_app --factory``
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from app.api.auth import router as auth_router
from app.api.consent import router as consent_router
from app.api.health import router as health_router
from app.api.middleware import RequestContextMiddleware
from app.api.problems import install_problem_handlers
from app.auth.apple import AppleKeySource, JwksAppleKeys
from app.auth.runtime import Clock, build_auth_runtime, utc_now
from app.auth.tokens import load_auth_keys
from app.consent.notices import NoticeRegistry, load_notices, require_servable
from app.db import create_engine
from app.log_config import configure_logging
from app.settings import Settings, get_settings


def create_app(
    settings: Settings | None = None,
    *,
    apple_keys: AppleKeySource | None = None,
    clock: Clock = utc_now,
    notices: NoticeRegistry | None = None,
) -> FastAPI:
    """``apple_keys``, ``clock`` and ``notices`` are injectable for tests and synthetic runs.

    Fails fast when auth keys are missing (AuthKeyError) or consent notices are still drafts
    (NoticeError) outside local/test/ci.
    """
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    keys = load_auth_keys(settings)
    notices = notices or load_notices()
    require_servable(notices, settings.env)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        app.state.engine = create_engine(settings)
        http = httpx.AsyncClient()
        app.state.auth = build_auth_runtime(
            settings, keys, apple_keys or JwksAppleKeys(settings.apple_jwks_url, http), clock
        )
        try:
            yield
        finally:
            await http.aclose()
            await app.state.engine.dispose()

    app = FastAPI(
        title="Forma API",
        version="0.1.0",
        openapi_url="/v1/openapi.json",
        docs_url=None if settings.env == "production" else "/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.consent_notices = notices
    app.add_middleware(RequestContextMiddleware)
    install_problem_handlers(app)
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(consent_router)
    return app
