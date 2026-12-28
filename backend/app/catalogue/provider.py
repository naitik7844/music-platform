"""Provider-neutral curation adapter boundary.

A source adapter turns an approved provider's API responses into `ProviderAudio` records and
never fetches media: media downloads go through `app.catalogue.media_fetch` with its own host
and network checks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class ProviderAudio:
    source: str
    provider_record_id: str
    title: str
    creator: str
    creator_url: str | None
    landing_url: str
    download_url: str
    upstream_provider: str
    upstream_provider_name: str
    upstream_licence: str
    upstream_licence_version: str
    upstream_licence_url: str
    upstream_attribution: str | None
    duration_ms: int | None
    filetype: str | None
    filesize: int | None
    thumbnail_url: str | None
    album_title: str | None
    fetched_at: datetime
    raw_payload: dict[str, Any]
    raw_sha256: str


@dataclass(frozen=True, slots=True)
class SearchPage:
    items: list[ProviderAudio]
    page: int
    page_size: int
    page_count: int
    result_count: int


class ProviderError(Exception):
    """Base class for provider failures, carrying a stable machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ProviderRecordNotFound(ProviderError):
    def __init__(self, record_id: str) -> None:
        super().__init__(
            "provider_record_not_found",
            f"The provider has no audio record with id '{record_id}'.",
        )


class ProviderRateLimited(ProviderError):
    def __init__(self, retry_after: str | None = None) -> None:
        message = "The provider rate limit was reached. Try again later."
        if retry_after:
            message = f"{message} Retry after {retry_after} seconds."
        super().__init__("provider_rate_limited", message)
        self.retry_after = retry_after


class ProviderUnavailable(ProviderError):
    def __init__(self, message: str = "The provider API is unavailable right now.") -> None:
        super().__init__("provider_unavailable", message)


class ProviderProtocolError(ProviderError):
    def __init__(self, message: str) -> None:
        super().__init__("provider_protocol_error", message)


@dataclass(frozen=True, slots=True)
class AdapterSettings:
    """Everything an adapter needs to talk to its provider, independent of app settings."""

    base_url: str
    user_agent: str
    access_token: str | None = field(default=None, repr=False)


class CuratorSourceAdapter(Protocol):
    slug: str

    async def search(self, *, query: str, page: int, page_size: int) -> SearchPage: ...

    async def fetch_record(self, record_id: str) -> ProviderAudio: ...

    async def aclose(self) -> None: ...
