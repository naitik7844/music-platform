"""Safe fetcher for original audio files from approved upstream hosts.

Checks, in order and again on every redirect hop: https on port 443, hostname on the upstream
allowlist, every DNS answer is a public unicast address, response is an audio payload, and the
body stays under the configured byte cap.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import socket
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urljoin

import httpx2 as httpx

from app.catalogue.sources import URLValidation, host_matches, parsed_host
from app.core.config import Settings

MAX_REDIRECTS = 3
ALLOWED_NON_AUDIO_TYPES = frozenset(
    {"application/octet-stream", "binary/octet-stream", "application/ogg"}
)


class MediaFetchError(Exception):
    """The media URL or response was rejected. `code` is safe to show to curators."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class FetchResult:
    content: bytes
    content_type: str
    sha256: str
    final_url: str
    byte_size: int


class MediaFetcher(Protocol):
    async def fetch(self, url: str, allowed_hosts: tuple[str, ...]) -> FetchResult: ...

    async def aclose(self) -> None: ...


def resolve_host(host: str, port: int) -> list[str]:
    """Return every address the hostname resolves to (IPv4 and IPv6)."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses: list[str] = []
    for info in infos:
        address = str(info[4][0])
        if address not in addresses:
            addresses.append(address)
    return addresses


def is_public_ip(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def validate_media_url(
    url: str,
    allowed_hosts: tuple[str, ...],
    *,
    resolver: Callable[[str, int], list[str]] = resolve_host,
) -> URLValidation:
    parsed = parsed_host(url)
    if parsed is None or not parsed[1]:
        return URLValidation(
            ok=False, code="invalid_media_url", message="The media URL is malformed."
        )
    scheme, hostname, port = parsed
    if scheme != "https" or port not in (None, 443):
        return URLValidation(
            ok=False,
            code="unsafe_media_url",
            message="Media URLs must use https on port 443.",
        )
    if not hostname or not host_matches(hostname, allowed_hosts):
        return URLValidation(
            ok=False,
            code="media_host_not_allowed",
            message="The media URL host is not an approved upstream media host.",
        )
    try:
        addresses = resolver(hostname, 443)
    except OSError:
        return URLValidation(
            ok=False,
            code="media_host_unresolvable",
            message="The media host could not be resolved.",
        )
    if not addresses:
        return URLValidation(
            ok=False,
            code="media_host_unresolvable",
            message="The media host did not resolve to any address.",
        )
    if any(not is_public_ip(address) for address in addresses):
        return URLValidation(
            ok=False,
            code="media_host_private_address",
            message="The media host resolves to a non-public network address.",
        )
    return URLValidation(ok=True)


def _allowed_content_type(content_type: str) -> bool:
    return content_type.startswith("audio/") or content_type in ALLOWED_NON_AUDIO_TYPES


class HttpMediaFetcher:
    """Downloads original audio with SSRF-resistant URL checks and a byte cap."""

    def __init__(
        self,
        *,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: Callable[[str, int], list[str]] = resolve_host,
        user_agent: str | None = None,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._resolver = resolver
        self._user_agent = user_agent or settings.curator_user_agent
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._settings.media_fetch_timeout_seconds, connect=10.0),
                follow_redirects=False,
                transport=self._transport,
                headers={"User-Agent": self._user_agent, "Accept": "*/*"},
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def fetch(self, url: str, allowed_hosts: tuple[str, ...]) -> FetchResult:
        client = self._get_client()
        current_url = url
        max_bytes = self._settings.media_fetch_max_bytes

        for hop in range(MAX_REDIRECTS + 1):
            validation = await asyncio.to_thread(
                validate_media_url, current_url, allowed_hosts, resolver=self._resolver
            )
            if not validation.ok:
                raise MediaFetchError(validation.code, validation.message)

            try:
                async with client.stream("GET", current_url) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")
                        if not location:
                            raise MediaFetchError(
                                "media_fetch_failed",
                                "The media host sent a redirect without a Location header.",
                            )
                        if hop >= MAX_REDIRECTS:
                            raise MediaFetchError(
                                "too_many_redirects",
                                "The media host redirected too many times.",
                            )
                        current_url = urljoin(current_url, location)
                        continue
                    if response.status_code != 200:
                        raise MediaFetchError(
                            "media_fetch_failed",
                            f"The media host returned HTTP {response.status_code}.",
                        )
                    content_type = (
                        response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                    )
                    if not content_type:
                        raise MediaFetchError(
                            "unsupported_media_type",
                            "The media host did not declare a content type.",
                        )
                    if not _allowed_content_type(content_type):
                        raise MediaFetchError(
                            "unsupported_media_type",
                            f"The media host returned '{content_type}', which is not audio.",
                        )
                    declared = response.headers.get("content-length")
                    if declared is not None:
                        try:
                            declared_size = int(declared)
                        except ValueError:
                            declared_size = 0
                        if declared_size > max_bytes:
                            raise MediaFetchError(
                                "media_too_large",
                                f"The media file exceeds the {max_bytes} byte limit.",
                            )
                    buffer = bytearray()
                    async for chunk in response.aiter_bytes():
                        buffer.extend(chunk)
                        if len(buffer) > max_bytes:
                            raise MediaFetchError(
                                "media_too_large",
                                f"The media file exceeds the {max_bytes} byte limit.",
                            )
            except httpx.TimeoutException as exc:
                raise MediaFetchError(
                    "media_fetch_timeout", "The media download timed out."
                ) from exc
            except httpx.HTTPError as exc:
                raise MediaFetchError("media_fetch_failed", "The media download failed.") from exc

            if not buffer:
                raise MediaFetchError("empty_media", "The media host returned an empty file.")
            content = bytes(buffer)
            return FetchResult(
                content=content,
                content_type=content_type,
                sha256=hashlib.sha256(content).hexdigest(),
                final_url=current_url,
                byte_size=len(content),
            )

        raise MediaFetchError("too_many_redirects", "The media host redirected too many times.")
