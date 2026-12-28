"""Integration-test harness helpers.

A `Harness` bundles the TestClient-backed API (running on its own event loop inside the
TestClient portal) with a factory for worker/DB runtimes that run on the test thread's loop.
PostgreSQL uses NullPool in the test environment, and every runtime gets its own Redis client,
so sharing one `MemoryObjectStorage` across the two loops is safe.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import Settings
from app.core.redis import create_redis_client
from app.core.runtime import Runtime, build_runtime
from app.core.storage import MemoryObjectStorage
from app.worker.runner import JobOutcome, Worker
from tests.factories import (
    FakeAdapter,
    FakeMediaFetcher,
    fetch_result,
    openverse_payload,
)

__all__ = [
    "CURATOR_TOKEN",
    "PUBLISH_TRACK_SQL",
    "PUBLISH_TRACK_WITHOUT_TIME_SQL",
    "QUEUE_KEY",
    "Harness",
    "attempt_direct_publish",
    "attempt_sql",
    "execute_sql",
    "fixture_bytes",
    "flush_redis",
    "redis_list",
    "redis_lpush",
]

FIXTURES = Path(__file__).resolve().parent / "fixtures"
CURATOR_TOKEN = "test-curator-token"
QUEUE_KEY = "music-platform:media-jobs"
T = TypeVar("T")


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


@dataclass
class Harness:
    settings: Settings
    runtime: Runtime
    adapter: FakeAdapter
    fetcher: FakeMediaFetcher
    storage: MemoryObjectStorage
    client: TestClient

    @property
    def auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {CURATOR_TOKEN}"}

    def worker_runtime(self) -> Runtime:
        return build_runtime(
            self.settings,
            storage=self.storage,
            redis=create_redis_client(self.settings.redis_url, socket_timeout=5.0),
            adapter_factory=lambda _settings, _slug: self.adapter,
            media_fetcher=self.fetcher,
        )

    def run_worker(self, *, max_jobs: int | None = None) -> list[JobOutcome]:
        async def _run() -> list[JobOutcome]:
            runtime = self.worker_runtime()
            try:
                return await Worker(runtime).run_until_idle(max_jobs=max_jobs)
            finally:
                await runtime.aclose()

        return asyncio.run(_run())

    def run_db(self, operation: Callable[[Any], Awaitable[T]]) -> T:
        async def _run() -> T:
            runtime = self.worker_runtime()
            try:
                async with runtime.db.session_factory() as session:
                    return await operation(session)
            finally:
                await runtime.aclose()

        return asyncio.run(_run())

    # ------------------------------------------------------------------ API shortcuts

    def curator_track(self, track_id: str) -> dict[str, Any]:
        response = self.client.get(f"/api/v1/curator/tracks/{track_id}", headers=self.auth)
        assert response.status_code == 200, response.text
        data: dict[str, Any] = response.json()
        return data

    def register_media(
        self,
        payload: dict[str, Any] | None = None,
        *,
        content: bytes | None = None,
        content_type: str = "audio/wav",
    ) -> tuple[dict[str, Any], str]:
        """Add a record to the fake provider and its bytes to the fake media fetcher."""
        record = payload if payload is not None else openverse_payload()
        audio = self.adapter.add(record)
        self.fetcher.responses[audio.download_url] = fetch_result(
            content if content is not None else fixture_bytes("tone-4s.wav"),
            content_type=content_type,
        )
        return record, audio.provider_record_id

    def post_import(self, provider_record_id: str, *, source: str = "openverse") -> Any:
        return self.client.post(
            "/api/v1/curator/imports",
            json={"source": source, "provider_record_id": provider_record_id},
            headers=self.auth,
        )

    def import_track(
        self,
        payload: dict[str, Any] | None = None,
        *,
        content: bytes | None = None,
        content_type: str = "audio/wav",
    ) -> dict[str, Any]:
        _, record_id = self.register_media(payload, content=content, content_type=content_type)
        response = self.post_import(record_id)
        assert response.status_code == 201, response.text
        data: dict[str, Any] = response.json()
        return data

    def process(self, *, max_jobs: int | None = None) -> list[JobOutcome]:
        return self.run_worker(max_jobs=max_jobs)

    def approve(self, track_id: str, *, notes: str | None = None) -> Any:
        body = {"notes": notes} if notes is not None else None
        return self.client.post(
            f"/api/v1/curator/tracks/{track_id}/approve", json=body, headers=self.auth
        )

    def publish_track(
        self,
        payload: dict[str, Any] | None = None,
        *,
        content: bytes | None = None,
        content_type: str = "audio/wav",
    ) -> dict[str, Any]:
        """Import → run the real FFmpeg worker → approve. Returns the curator track detail."""
        imported = self.import_track(payload, content=content, content_type=content_type)
        outcomes = self.process()
        assert [outcome.status for outcome in outcomes] == ["succeeded"], outcomes
        response = self.approve(imported["id"], notes="Checked the source file page.")
        assert response.status_code == 200, response.text
        data: dict[str, Any] = response.json()
        return data

    def public_track(self, track_id: str) -> Any:
        return self.client.get(f"/api/v1/tracks/{track_id}")


# --------------------------------------------------------------------------- async helpers


async def flush_redis(url: str) -> None:
    client = create_redis_client(url, socket_timeout=5.0)
    try:
        await client.flushdb()
    finally:
        await client.aclose()


async def redis_list(url: str, key: str) -> list[str]:
    client = create_redis_client(url, socket_timeout=5.0)
    try:
        return list(await client.lrange(key, 0, -1))
    finally:
        await client.aclose()


async def redis_lpush(url: str, key: str, value: str) -> None:
    client = create_redis_client(url, socket_timeout=5.0)
    try:
        await client.lpush(key, value)
    finally:
        await client.aclose()


async def attempt_sql(
    session: Any, statement: str, params: dict[str, object] | None = None
) -> str | None:
    """Run raw SQL inside a savepoint; return the database error text, or None on success."""
    try:
        async with session.begin_nested():
            await session.execute(text(statement), params or {})
    except DBAPIError as exc:
        origin = exc.orig
        detail = getattr(origin, "message", None) or str(origin)
        return f"{type(origin).__name__}: {detail}"
    return None


PUBLISH_TRACK_SQL = (
    "UPDATE tracks SET status = 'published', published_at = now() "
    "WHERE id = CAST(:track_id AS uuid)"
)
PUBLISH_TRACK_WITHOUT_TIME_SQL = (
    "UPDATE tracks SET status = 'published', published_at = NULL WHERE id = CAST(:track_id AS uuid)"
)


async def attempt_direct_publish(
    session: Any, track_id: str | UUID, *, with_published_at: bool = True
) -> str | None:
    """Run the publish UPDATE as raw SQL inside a savepoint; return the gate error or None."""
    statement = PUBLISH_TRACK_SQL if with_published_at else PUBLISH_TRACK_WITHOUT_TIME_SQL
    return await attempt_sql(session, statement, {"track_id": str(track_id)})


async def execute_sql(
    session: Any, statement: str, params: dict[str, object] | None = None
) -> None:
    await session.execute(text(statement), params or {})
    await session.commit()
