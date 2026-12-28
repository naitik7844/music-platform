import hashlib
from typing import Any

import httpx2
import pytest

from app.catalogue.media_fetch import (
    HttpMediaFetcher,
    MediaFetchError,
    is_public_ip,
    validate_media_url,
)
from app.core.config import Settings

ALLOWED = ("upload.wikimedia.org",)
PUBLIC_IP = "93.184.216.34"
PUBLIC_URL = "https://upload.wikimedia.org/wikipedia/commons/a/ab/Test_Tone.ogg"


def public_resolver(host: str, port: int) -> list[str]:
    if host == "upload.wikimedia.org":
        return [PUBLIC_IP]
    raise OSError("unknown host")


def settings(**overrides: object) -> Settings:
    return Settings(environment="test", **overrides)  # type: ignore[arg-type]


def make_fetcher(
    handler: object,
    *,
    resolver: object = public_resolver,
    **setting_overrides: object,
) -> HttpMediaFetcher:
    return HttpMediaFetcher(
        settings=settings(**setting_overrides),
        transport=httpx2.MockTransport(handler),  # type: ignore[arg-type]
        resolver=resolver,  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("93.184.216.34", True),
        ("2606:2800:220:1:248:1893:25c8:1946", True),
        ("127.0.0.1", False),
        ("10.1.2.3", False),
        ("172.16.0.1", False),
        ("192.168.1.10", False),
        ("169.254.169.254", False),
        ("100.64.0.1", False),
        ("0.0.0.0", False),
        ("224.0.0.1", False),
        ("::1", False),
        ("fe80::1", False),
        ("fc00::1", False),
        ("::ffff:127.0.0.1", False),
        ("not-an-ip", False),
    ],
)
def test_is_public_ip(address: str, expected: bool) -> None:
    assert is_public_ip(address) is expected


def test_validate_media_url_accepts_https_on_approved_public_host() -> None:
    result = validate_media_url(PUBLIC_URL, ALLOWED, resolver=public_resolver)

    assert result.ok is True


@pytest.mark.parametrize(
    ("url", "code", "resolver"),
    [
        ("not a url", "invalid_media_url", public_resolver),
        ("ftp://upload.wikimedia.org/file.ogg", "unsafe_media_url", public_resolver),
        ("http://upload.wikimedia.org/file.ogg", "unsafe_media_url", public_resolver),
        ("https://upload.wikimedia.org:8443/file.ogg", "unsafe_media_url", public_resolver),
        ("https://evil.example/file.ogg", "media_host_not_allowed", public_resolver),
        (
            "https://upload.wikimedia.org.evil.example/file.ogg",
            "media_host_not_allowed",
            public_resolver,
        ),
        ("https://commons.wikimedia.org/file.ogg", "media_host_not_allowed", public_resolver),
        (
            "https://upload.wikimedia.org/file.ogg",
            "media_host_unresolvable",
            lambda h, p: (_ for _ in ()).throw(OSError("dns")),
        ),
        ("https://upload.wikimedia.org/file.ogg", "media_host_unresolvable", lambda h, p: []),
        (
            "https://upload.wikimedia.org/file.ogg",
            "media_host_private_address",
            lambda h, p: ["10.0.0.5"],
        ),
        (
            "https://upload.wikimedia.org/file.ogg",
            "media_host_private_address",
            lambda h, p: [PUBLIC_IP, "127.0.0.1"],
        ),
    ],
)
def test_validate_media_url_rejections(url: str, code: str, resolver: object) -> None:
    result = validate_media_url(url, ALLOWED, resolver=resolver)  # type: ignore[arg-type]

    assert result.ok is False
    assert result.code == code
    assert result.message


@pytest.mark.anyio
async def test_fetch_returns_audio_bytes_and_checksum() -> None:
    body = b"RIFF....WAVEfmt "
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(
            200,
            content=body,
            headers={"content-type": "audio/ogg; charset=binary", "content-length": str(len(body))},
        )

    fetcher = make_fetcher(handler)
    try:
        result = await fetcher.fetch(PUBLIC_URL, ALLOWED)
    finally:
        await fetcher.aclose()

    assert result.content == body
    assert result.content_type == "audio/ogg"
    assert result.sha256 == hashlib.sha256(body).hexdigest()
    assert result.byte_size == len(body)
    assert result.final_url == PUBLIC_URL
    assert str(seen[0].url) == PUBLIC_URL
    assert seen[0].headers["user-agent"].startswith("music-platform-curator/")


@pytest.mark.anyio
async def test_fetch_allows_octet_stream_and_ogg_application_types() -> None:
    for content_type in ("application/octet-stream", "binary/octet-stream", "application/ogg"):
        fetcher = make_fetcher(
            lambda _, ct=content_type: httpx2.Response(
                200, content=b"x", headers={"content-type": ct}
            )
        )
        try:
            result = await fetcher.fetch(PUBLIC_URL, ALLOWED)
        finally:
            await fetcher.aclose()
        assert result.content == b"x"


@pytest.mark.anyio
async def test_fetch_follows_redirect_to_another_approved_url() -> None:
    final_url = "https://upload.wikimedia.org/wikipedia/commons/b/bb/Redirected.ogg"
    seen: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(str(request.url))
        if str(request.url) == PUBLIC_URL:
            return httpx2.Response(
                302, headers={"location": "/wikipedia/commons/b/bb/Redirected.ogg"}
            )
        return httpx2.Response(200, content=b"audio", headers={"content-type": "audio/mpeg"})

    fetcher = make_fetcher(handler)
    try:
        result = await fetcher.fetch(PUBLIC_URL, ALLOWED)
    finally:
        await fetcher.aclose()

    assert seen == [PUBLIC_URL, final_url]
    assert result.final_url == final_url


@pytest.mark.anyio
async def test_fetch_rejects_redirect_to_unapproved_host() -> None:
    seen: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(str(request.url))
        return httpx2.Response(302, headers={"location": "https://evil.example/file.ogg"})

    fetcher = make_fetcher(handler)
    try:
        with pytest.raises(MediaFetchError) as excinfo:
            await fetcher.fetch(PUBLIC_URL, ALLOWED)
    finally:
        await fetcher.aclose()

    assert excinfo.value.code == "media_host_not_allowed"
    assert len(seen) == 1


@pytest.mark.anyio
async def test_fetch_rejects_redirect_to_private_address() -> None:
    def handler(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(302, headers={"location": "https://upload.wikimedia.org/next.ogg"})

    def resolver(host: str, port: int) -> list[str]:
        return [PUBLIC_IP]

    call_count = 0

    def flaky_resolver(host: str, port: int) -> list[str]:
        nonlocal call_count
        call_count += 1
        return [PUBLIC_IP] if call_count == 1 else ["192.168.1.5"]

    fetcher = make_fetcher(handler, resolver=flaky_resolver)
    try:
        with pytest.raises(MediaFetchError) as excinfo:
            await fetcher.fetch(PUBLIC_URL, ALLOWED)
    finally:
        await fetcher.aclose()

    assert excinfo.value.code == "media_host_private_address"
    assert resolver("upload.wikimedia.org", 443) == [PUBLIC_IP]


@pytest.mark.anyio
async def test_fetch_limits_redirects_and_handles_missing_location() -> None:
    def loop_handler(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(301, headers={"location": PUBLIC_URL})

    fetcher = make_fetcher(loop_handler)
    try:
        with pytest.raises(MediaFetchError) as excinfo:
            await fetcher.fetch(PUBLIC_URL, ALLOWED)
    finally:
        await fetcher.aclose()
    assert excinfo.value.code == "too_many_redirects"

    missing_location = make_fetcher(lambda _: httpx2.Response(302))
    try:
        with pytest.raises(MediaFetchError) as excinfo:
            await missing_location.fetch(PUBLIC_URL, ALLOWED)
    finally:
        await missing_location.aclose()
    assert excinfo.value.code == "media_fetch_failed"


@pytest.mark.anyio
async def test_fetch_rejects_non_audio_and_missing_content_type() -> None:
    for headers, expected_code in (
        ({"content-type": "text/html"}, "unsupported_media_type"),
        ({}, "unsupported_media_type"),
        ({"content-type": "image/png"}, "unsupported_media_type"),
    ):
        fetcher = make_fetcher(lambda _, h=headers: httpx2.Response(200, content=b"x", headers=h))
        try:
            with pytest.raises(MediaFetchError) as excinfo:
                await fetcher.fetch(PUBLIC_URL, ALLOWED)
        finally:
            await fetcher.aclose()
        assert excinfo.value.code == expected_code


@pytest.mark.anyio
async def test_fetch_enforces_size_cap_from_header_and_stream() -> None:
    def declared_handler(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200, content=b"12345", headers={"content-type": "audio/wav", "content-length": "5000"}
        )

    fetcher = make_fetcher(declared_handler, media_fetch_max_bytes=100)
    try:
        with pytest.raises(MediaFetchError) as excinfo:
            await fetcher.fetch(PUBLIC_URL, ALLOWED)
    finally:
        await fetcher.aclose()
    assert excinfo.value.code == "media_too_large"

    class AsyncChunks(httpx2.AsyncByteStream):
        async def __aiter__(self) -> Any:
            yield b"a" * 60
            yield b"b" * 60

    def chunked_handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, stream=AsyncChunks(), headers={"content-type": "audio/wav"})

    fetcher = make_fetcher(chunked_handler, media_fetch_max_bytes=100)
    try:
        with pytest.raises(MediaFetchError) as excinfo:
            await fetcher.fetch(PUBLIC_URL, ALLOWED)
    finally:
        await fetcher.aclose()
    assert excinfo.value.code == "media_too_large"


@pytest.mark.anyio
async def test_fetch_handles_http_errors_empty_body_and_timeouts() -> None:
    for status in (404, 403, 500):
        fetcher = make_fetcher(
            lambda _, s=status: httpx2.Response(s, headers={"content-type": "audio/wav"})
        )
        try:
            with pytest.raises(MediaFetchError) as excinfo:
                await fetcher.fetch(PUBLIC_URL, ALLOWED)
        finally:
            await fetcher.aclose()
        assert excinfo.value.code == "media_fetch_failed"
        assert str(status) in excinfo.value.message

    empty = make_fetcher(
        lambda _: httpx2.Response(200, content=b"", headers={"content-type": "audio/wav"})
    )
    try:
        with pytest.raises(MediaFetchError) as excinfo:
            await empty.fetch(PUBLIC_URL, ALLOWED)
    finally:
        await empty.aclose()
    assert excinfo.value.code == "empty_media"

    def raise_timeout(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow", request=request)

    slow = make_fetcher(raise_timeout)
    try:
        with pytest.raises(MediaFetchError) as excinfo:
            await slow.fetch(PUBLIC_URL, ALLOWED)
    finally:
        await slow.aclose()
    assert excinfo.value.code == "media_fetch_timeout"


@pytest.mark.anyio
async def test_fetch_rejects_private_resolution_before_any_request() -> None:
    def handler(_: httpx2.Request) -> httpx2.Response:
        raise AssertionError("A request must not be made for a private address")

    fetcher = make_fetcher(handler, resolver=lambda h, p: ["127.0.0.1"])
    try:
        with pytest.raises(MediaFetchError) as excinfo:
            await fetcher.fetch(PUBLIC_URL, ALLOWED)
    finally:
        await fetcher.aclose()
    assert excinfo.value.code == "media_host_private_address"
