"""Liveness and readiness probes."""

import logging

from fastapi import APIRouter, Request

from app.api.problems import ProblemError
from app.db import ping

router = APIRouter(tags=["health"])
logger = logging.getLogger("app.health")


@router.get("/health")
async def health() -> dict[str, str]:
    """Liveness: the process is up. Does not touch the database."""
    return {"status": "ok"}


@router.get("/health/ready")
async def ready(request: Request) -> dict[str, str]:
    """Readiness: the database answers ``SELECT 1``."""
    try:
        await ping(request.app.state.engine)
    except Exception as exc:
        logger.warning("database not ready", extra={"error_type": type(exc).__name__})
        raise ProblemError(503, "database-unavailable", "Database is not reachable.") from None
    return {"status": "ready"}
