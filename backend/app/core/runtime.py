from collections.abc import Callable
from dataclasses import dataclass, field

from redis.asyncio import Redis

from app.catalogue.media_fetch import HttpMediaFetcher, MediaFetcher
from app.catalogue.openverse import OpenverseAdapter
from app.catalogue.provider import AdapterSettings, CuratorSourceAdapter
from app.catalogue.sources import OPENVERSE
from app.core.config import Settings
from app.core.db import Database
from app.core.redis import create_redis_client
from app.core.storage import ObjectStorage, build_storage

AdapterFactory = Callable[[Settings, str], CuratorSourceAdapter]


def default_adapter_factory(settings: Settings, source_slug: str) -> CuratorSourceAdapter:
    if source_slug == OPENVERSE.slug:
        token = settings.openverse_access_token.get_secret_value().strip() or None
        return OpenverseAdapter(
            AdapterSettings(
                base_url=settings.openverse_api_url,
                user_agent=settings.curator_user_agent,
                access_token=token,
            )
        )
    raise KeyError(f"Unknown source adapter: {source_slug}")


@dataclass
class Runtime:
    """Infrastructure adapters shared by the API process and background workers."""

    settings: Settings
    db: Database
    redis: Redis
    storage: ObjectStorage
    adapter_factory: AdapterFactory = default_adapter_factory
    media_fetcher: MediaFetcher | None = field(default=None)

    async def check_database(self) -> bool:
        return await self.db.check()

    async def check_redis(self) -> bool:
        try:
            return bool(await self.redis.ping())
        except Exception:
            return False

    async def aclose(self) -> None:
        await self.db.dispose()
        try:
            await self.redis.aclose()
        except Exception:
            # Closing a lazily connected client that never connected is best-effort.
            pass
        if self.media_fetcher is not None:
            try:
                await self.media_fetcher.aclose()
            except Exception:
                pass


def build_runtime(
    settings: Settings,
    *,
    storage: ObjectStorage | None = None,
    redis: Redis | None = None,
    adapter_factory: AdapterFactory | None = None,
    media_fetcher: MediaFetcher | None = None,
) -> Runtime:
    return Runtime(
        settings=settings,
        db=Database(
            settings.database_url,
            use_null_pool=settings.environment == "test",
        ),
        redis=redis or create_redis_client(settings.redis_url),
        storage=storage or build_storage(settings),
        adapter_factory=adapter_factory or default_adapter_factory,
        media_fetcher=media_fetcher
        if media_fetcher is not None
        else HttpMediaFetcher(settings=settings),
    )
