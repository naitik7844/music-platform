"""Shared FastAPI dependencies."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.runtime import Runtime

bearer_scheme = HTTPBearer(
    auto_error=False,
    description="Curator API token: Authorization: Bearer <CURATOR_API_TOKEN>.",
)


def get_runtime(request: Request) -> Runtime:
    runtime: Runtime = request.app.state.runtime
    return runtime


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    runtime: Runtime = request.app.state.runtime
    async with runtime.db.session_factory() as session:
        yield session


async def require_curator(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    runtime: Annotated[Runtime, Depends(get_runtime)],
) -> str:
    """Authenticate a curator with a constant-time bearer token comparison.

    Until curator accounts exist (Phase 3), CURATOR_API_TOKEN is the single shared secret. An
    empty token disables the whole Curator Desk API.
    """
    expected = runtime.settings.curator_api_token.get_secret_value().strip()
    if not expected:
        raise AppError(
            status_code=503,
            code="curator_disabled",
            title="Curator Desk disabled",
            detail="The curator API is disabled because CURATOR_API_TOKEN is not configured.",
        )
    unauthorized = AppError(
        status_code=401,
        code="invalid_curator_token",
        title="Unauthorized",
        detail="A valid curator bearer token is required.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized
    provided = credentials.credentials.encode("utf-8")
    if not secrets.compare_digest(provided, expected.encode("utf-8")):
        raise unauthorized
    return runtime.settings.curator_name


CurrentCurator = Annotated[str, Depends(require_curator)]
DbSession = Annotated[AsyncSession, Depends(get_session)]
RuntimeDep = Annotated[Runtime, Depends(get_runtime)]
