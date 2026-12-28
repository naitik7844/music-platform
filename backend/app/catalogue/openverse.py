"""Openverse audio adapter (https://api.openverse.org/v1).

The adapter only reads metadata from the Openverse API. It filters searches to allowlisted
licence families and the one approved upstream provider (Wikimedia Commons), and refuses to
guess missing licence fields: anything unclear is returned verbatim for the licence gate to
reject.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx2 as httpx

from app.catalogue.evidence import canonical_json, sha256_hex
from app.catalogue.provider import (
    AdapterSettings,
    ProviderAudio,
    ProviderProtocolError,
    ProviderRateLimited,
    ProviderRecordNotFound,
    ProviderUnavailable,
    SearchPage,
)
from app.catalogue.sources import OPENVERSE

MAX_PAGE_SIZE = 20


def _optional_str(value: Any) -> str | None:
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    return None


def _optional_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and value > 0:
        return int(value)
    return None


def _https_or_none(value: Any) -> str | None:
    cleaned = _optional_str(value)
    if cleaned is not None and cleaned.lower().startswith("https://"):
        return cleaned
    return None


def parse_openverse_audio(raw_payload: dict[str, Any], *, fetched_at: datetime) -> ProviderAudio:
    """Map one Openverse audio object to the provider-neutral record shape.

    Missing or unexpected field types become empty values instead of exceptions so the licence
    gate can report every problem at once (for example a record without a creator).
    """
    record_id = _optional_str(raw_payload.get("id"))
    if record_id is None:
        raise ProviderProtocolError("Openverse returned an audio record without an id.")

    audio_set = raw_payload.get("audio_set")
    album_title: str | None = None
    if isinstance(audio_set, dict):
        album_title = _optional_str(audio_set.get("title"))

    raw_license_url = raw_payload.get("license_url")
    licence_url = raw_license_url.strip() if isinstance(raw_license_url, str) else ""

    return ProviderAudio(
        source=OPENVERSE.slug,
        provider_record_id=record_id,
        title=str(raw_payload.get("title") or "").strip(),
        creator=str(raw_payload.get("creator") or "").strip(),
        creator_url=_https_or_none(raw_payload.get("creator_url")),
        landing_url=str(raw_payload.get("foreign_landing_url") or "").strip(),
        download_url=str(raw_payload.get("url") or "").strip(),
        upstream_provider=str(raw_payload.get("source") or "").strip().lower(),
        upstream_provider_name=str(raw_payload.get("provider") or "").strip(),
        upstream_licence=str(raw_payload.get("license") or "").strip().lower(),
        upstream_licence_version=str(raw_payload.get("license_version") or "").strip(),
        upstream_licence_url=licence_url,
        upstream_attribution=_optional_str(raw_payload.get("attribution")),
        duration_ms=_optional_int(raw_payload.get("duration")),
        filetype=_optional_str(raw_payload.get("filetype")),
        filesize=_optional_int(raw_payload.get("filesize")),
        thumbnail_url=_https_or_none(raw_payload.get("thumbnail")),
        album_title=album_title,
        fetched_at=fetched_at,
        raw_payload=raw_payload,
        raw_sha256=sha256_hex(canonical_json(raw_payload)),
    )


class OpenverseAdapter:
    slug = OPENVERSE.slug

    def __init__(
        self,
        config: AdapterSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 20.0,
    ) -> None:
        headers = {
            "Accept": "application/json",
            "User-Agent": config.user_agent,
        }
        if config.access_token:
            headers["Authorization"] = f"Bearer {config.access_token}"
        self._client = httpx.AsyncClient(
            base_url=f"{config.base_url.rstrip('/')}/",
            headers=headers,
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> OpenverseAdapter:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def _get_json(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        try:
            response = await self._client.get(path, params=params)
        except httpx.TimeoutException as exc:
            raise ProviderUnavailable("The Openverse API timed out.") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailable("Could not reach the Openverse API.") from exc
        return self._handle_response(response)

    def _handle_response(self, response: httpx.Response) -> Any:
        if response.status_code == 404:
            raise ProviderRecordNotFound("")
        if response.status_code == 429:
            raise ProviderRateLimited(response.headers.get("Retry-After"))
        if response.status_code >= 500:
            raise ProviderUnavailable(f"The Openverse API returned HTTP {response.status_code}.")
        if response.status_code != 200:
            raise ProviderProtocolError(
                f"The Openverse API returned an unexpected HTTP {response.status_code}."
            )
        try:
            return response.json()
        except ValueError as exc:
            raise ProviderProtocolError("The Openverse API returned invalid JSON.") from exc

    async def search(self, *, query: str, page: int, page_size: int) -> SearchPage:
        cleaned_query = query.strip()
        if not cleaned_query:
            raise ProviderProtocolError("Search query must not be empty.")
        if page < 1:
            raise ProviderProtocolError("Search page must be at least 1.")
        if page_size < 1 or page_size > MAX_PAGE_SIZE:
            raise ProviderProtocolError(f"Search page size must be between 1 and {MAX_PAGE_SIZE}.")

        params: dict[str, Any] = {
            "q": cleaned_query,
            "license": ",".join(OPENVERSE.licence_search_codes),
            "source": ",".join(OPENVERSE.approved_upstreams),
            "page": page,
            "page_size": page_size,
        }
        try:
            payload = await self._get_json("audio/", params=params)
        except ProviderRecordNotFound as exc:
            raise ProviderProtocolError("Openverse search response was missing.") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise ProviderProtocolError("The Openverse search response has an unexpected shape.")

        fetched_at = datetime.now(UTC)
        items: list[ProviderAudio] = []
        for entry in payload["results"]:
            if not isinstance(entry, dict):
                # A single malformed search hit must not discard the rest of the page.
                continue
            try:
                items.append(parse_openverse_audio(entry, fetched_at=fetched_at))
            except ProviderProtocolError:
                # A single malformed search hit must not discard the rest of the page.
                continue

        return SearchPage(
            items=items,
            page=_optional_int(payload.get("page")) or page,
            page_size=_optional_int(payload.get("page_size")) or page_size,
            page_count=_optional_int(payload.get("page_count")) or 0,
            result_count=_optional_int(payload.get("result_count")) or 0,
        )

    async def fetch_record(self, record_id: str) -> ProviderAudio:
        cleaned = record_id.strip()
        if not cleaned:
            raise ProviderProtocolError("A provider record id is required.")
        # Openverse ids are UUIDs; restrict the path segment so no caller can traverse endpoints.
        if "/" in cleaned or "?" in cleaned or "#" in cleaned or len(cleaned) > 200:
            raise ProviderProtocolError("The provider record id contains unsupported characters.")
        try:
            payload = await self._get_json(f"audio/{quote(cleaned, safe='')}/")
        except ProviderRecordNotFound as exc:
            raise ProviderRecordNotFound(cleaned) from exc
        if not isinstance(payload, dict):
            raise ProviderProtocolError("The Openverse audio response has an unexpected shape.")
        audio = parse_openverse_audio(payload, fetched_at=datetime.now(UTC))
        if audio.provider_record_id.casefold() != cleaned.casefold():
            raise ProviderProtocolError("Openverse returned a different record than requested.")
        return audio
