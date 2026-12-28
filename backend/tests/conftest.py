from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.core.redis import create_redis_client
from app.core.runtime import build_runtime
from app.core.storage import MemoryObjectStorage
from app.main import create_app
from tests.factories import FakeAdapter, FakeMediaFetcher
from tests.support import CURATOR_TOKEN, Harness, flush_redis

BACKEND_DIR = Path(__file__).resolve().parents[1]
TRUNCATE_SQL = (
    "TRUNCATE TABLE curator_audit_events, processing_jobs, media_assets, licence_evidence, "
    "source_records, tracks, releases, artists RESTART IDENTITY CASCADE"
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def client() -> Iterator[TestClient]:
    app = create_app(Settings(environment="test"))
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


# --------------------------------------------------------------------------- integration


def _require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        pytest.skip(f"{name} is not set; skipping integration test")
    return value


async def _truncate_catalogue(database_url: str) -> None:
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(TRUNCATE_SQL))
    finally:
        await engine.dispose()


@pytest.fixture(scope="session")
def migrated_database() -> Iterator[str]:
    """Run Alembic migrations against TEST_DATABASE_URL once per test session."""
    url = _require_env("TEST_DATABASE_URL")
    env = {**os.environ, "DATABASE_URL": url}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(
            "alembic upgrade head failed against TEST_DATABASE_URL:\n"
            f"{result.stdout}\n{result.stderr}"
        )
    yield url


@pytest.fixture(scope="session")
def ffmpeg_binary() -> str:
    configured = os.environ.get("TEST_FFMPEG_BINARY", "").strip() or "ffmpeg"
    resolved = shutil.which(configured)
    if resolved is None:
        pytest.skip(
            "FFmpeg was not found (set TEST_FFMPEG_BINARY or install ffmpeg); "
            "skipping worker integration test"
        )
    return resolved


@pytest.fixture
def harness(migrated_database: str, ffmpeg_binary: str) -> Iterator[Harness]:
    redis_url = _require_env("TEST_REDIS_URL")
    asyncio.run(_truncate_catalogue(migrated_database))
    asyncio.run(flush_redis(redis_url))

    settings = Settings(
        environment="test",
        log_level="WARNING",
        database_url=migrated_database,
        redis_url=redis_url,
        s3_endpoint_url=None,
        s3_access_key="testing",
        s3_secret_key=SecretStr("testing"),
        curator_api_token=SecretStr(CURATOR_TOKEN),
        curator_name="test-curator",
        ffmpeg_binary=ffmpeg_binary,
        ffmpeg_timeout_seconds=90,
        max_audio_duration_seconds=60,
        media_presign_ttl_seconds=300,
    )
    adapter = FakeAdapter()
    fetcher = FakeMediaFetcher()
    storage = MemoryObjectStorage()
    runtime = build_runtime(
        settings,
        storage=storage,
        redis=create_redis_client(redis_url, socket_timeout=5.0),
        adapter_factory=lambda _settings, _slug: adapter,
        media_fetcher=fetcher,
    )
    app = create_app(settings, runtime=runtime)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield Harness(
            settings=settings,
            runtime=runtime,
            adapter=adapter,
            fetcher=fetcher,
            storage=storage,
            client=test_client,
        )
