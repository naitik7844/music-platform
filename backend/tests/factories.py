"""Shared test factories for provider records, fake adapters, and fake media fetchers."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.catalogue.media_fetch import FetchResult, MediaFetchError
from app.catalogue.openverse import parse_openverse_audio
from app.catalogue.provider import (
    ProviderAudio,
    ProviderError,
    SearchPage,
)

FIXED_TIME = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
FIXED_TIME_ISO = FIXED_TIME.isoformat().replace("+00:00", "Z")

RECORD_ID = "11111111-2222-4333-8444-555555555555"
SECOND_RECORD_ID = "22222222-3333-4444-8555-666666666666"
THIRD_RECORD_ID = "33333333-4444-4555-8666-777777777777"

DEFAULT_MEDIA_URL = "https://upload.wikimedia.org/wikipedia/commons/a/ab/Test_Tone.ogg"
DEFAULT_LANDING_URL = "https://commons.wikimedia.org/wiki/File:Test_Tone.ogg"


def openverse_payload(**overrides: Any) -> dict[str, Any]:
    """A complete, gate-passing Openverse audio record (CC-BY 4.0, Wikimedia Commons)."""
    payload: dict[str, Any] = {
        "id": RECORD_ID,
        "title": "Test Tone",
        "creator": "Test Composer",
        "creator_url": "https://commons.wikimedia.org/wiki/User:Test",
        "foreign_landing_url": DEFAULT_LANDING_URL,
        "url": DEFAULT_MEDIA_URL,
        "license": "by",
        "license_version": "4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "provider": "wikimedia_audio",
        "source": "wikimedia_audio",
        "attribution": (
            '"Test Tone" by Test Composer is licensed under CC BY 4.0 '
            "(https://creativecommons.org/licenses/by/4.0/)."
        ),
        "duration": 4000,
        "filetype": "ogg",
        "filesize": 12345,
        "thumbnail": None,
        "audio_set": None,
    }
    payload.update(overrides)
    return payload


def cc0_payload(**overrides: Any) -> dict[str, Any]:
    payload = openverse_payload(
        id=SECOND_RECORD_ID,
        title="Second Tone",
        license="cc0",
        license_version="1.0",
        license_url="https://creativecommons.org/publicdomain/zero/1.0/deed.en/",
        url="https://upload.wikimedia.org/wikipedia/commons/c/cd/Second_Tone.ogg",
        foreign_landing_url="https://commons.wikimedia.org/wiki/File:Second_Tone.ogg",
        attribution=(
            '"Second Tone" by Test Composer is marked with CC0 1.0. '
            "To view the terms, visit https://creativecommons.org/publicdomain/zero/1.0/deed.en/."
        ),
    )
    payload.update(overrides)
    return payload


def provider_audio_from_payload(payload: dict[str, Any]) -> ProviderAudio:
    return parse_openverse_audio(payload, fetched_at=FIXED_TIME)


def provider_audio(**overrides: Any) -> ProviderAudio:
    return provider_audio_from_payload(openverse_payload(**overrides))


def fetch_result(content: bytes, *, content_type: str = "audio/wav") -> FetchResult:
    import hashlib

    return FetchResult(
        content=content,
        content_type=content_type,
        sha256=hashlib.sha256(content).hexdigest(),
        final_url=DEFAULT_MEDIA_URL,
        byte_size=len(content),
    )


class FakeAdapter:
    """In-memory provider adapter used by service/API tests."""

    slug = "openverse"

    def __init__(self) -> None:
        self.records: dict[str, ProviderAudio] = {}
        self.search_result: SearchPage | None = None
        self.search_error: ProviderError | None = None
        self.fetch_error: ProviderError | None = None
        self.search_calls: list[dict[str, Any]] = []
        self.fetch_calls: list[str] = []

    def add(self, payload: dict[str, Any]) -> ProviderAudio:
        audio = provider_audio_from_payload(payload)
        self.records[audio.provider_record_id] = audio
        return audio

    async def search(self, *, query: str, page: int, page_size: int) -> SearchPage:
        self.search_calls.append({"query": query, "page": page, "page_size": page_size})
        if self.search_error is not None:
            raise self.search_error
        if self.search_result is not None:
            return self.search_result
        items = list(self.records.values())
        return SearchPage(
            items=items,
            page=page,
            page_size=page_size,
            page_count=1 if items else 0,
            result_count=len(items),
        )

    async def fetch_record(self, record_id: str) -> ProviderAudio:
        self.fetch_calls.append(record_id)
        if self.fetch_error is not None:
            raise self.fetch_error
        if record_id not in self.records:
            from app.catalogue.provider import ProviderRecordNotFound

            raise ProviderRecordNotFound(record_id)
        return self.records[record_id]

    async def aclose(self) -> None:
        return None


class FakeMediaFetcher:
    """In-memory media fetcher: returns bytes per URL or raises a configured error."""

    def __init__(self) -> None:
        self.responses: dict[str, FetchResult | MediaFetchError] = {}
        self.default: FetchResult | MediaFetchError | None = None
        self.calls: list[tuple[str, tuple[str, ...]]] = []

    async def fetch(self, url: str, allowed_hosts: tuple[str, ...]) -> FetchResult:
        self.calls.append((url, allowed_hosts))
        response = self.responses.get(url, self.default)
        if response is None:
            raise MediaFetchError("media_fetch_failed", "No fake media configured for this URL.")
        if isinstance(response, MediaFetchError):
            raise response
        return response

    async def aclose(self) -> None:
        return None
