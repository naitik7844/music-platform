import asyncio
from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import APIRouter, Request, Response, status

from app import __version__
from app.core.config import Settings
from app.core.runtime import Runtime
from app.schemas.health import HealthResponse, ReadinessResponse

router = APIRouter(prefix="/health", tags=["health"])

ReadinessValue = Literal["ok", "unavailable"]


async def _run_check(check: Callable[[], Awaitable[bool]]) -> ReadinessValue:
    try:
        result = await asyncio.wait_for(check(), timeout=2.0)
    except Exception:
        result = False
    return "ok" if result else "unavailable"


@router.get(
    "",
    response_model=HealthResponse,
    summary="Liveness check",
    description="Returns immediately when the API process is able to serve requests.",
)
async def liveness(request: Request) -> HealthResponse:
    settings: Settings = request.app.state.settings
    return HealthResponse(
        service=settings.service_name,
        environment=settings.environment,
        version=__version__,
    )


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    summary="Readiness check",
    responses={503: {"model": ReadinessResponse, "description": "A dependency is unavailable"}},
)
async def readiness(request: Request, response: Response) -> ReadinessResponse:
    runtime: Runtime = request.app.state.runtime
    database, redis = await asyncio.gather(
        _run_check(runtime.check_database), _run_check(runtime.check_redis)
    )
    checks: dict[str, ReadinessValue] = {"database": database, "redis": redis}
    ready = all(value == "ok" for value in checks.values())

    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReadinessResponse(status="ready" if ready else "not_ready", checks=checks)
