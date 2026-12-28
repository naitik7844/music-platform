import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx2
import pytest

from app.catalogue.evidence import canonical_json, sha256_hex
from app.catalogue.openverse import MAX_PAGE_SIZE, OpenverseAdapter, parse_openverse_audio
from app.catalogue.provider import (
    AdapterSettings,
    ProviderProtocolError,
    ProviderRateLimited,
    ProviderRecordNotFound,
    ProviderUnavailable,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
BASE_URL = "https://api.openverse.example/v1"
USER_AGENT = "music-platform-tests/0.2"


def load_fixture(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return data


def adapter_settings(token: str | None = None) -> AdapterSettings:
    return AdapterSettings(base_url=BASE_URL, user_agent=USER_AGENT, access_token=token)


def test_parse_real_openverse_cc0_record() -> None:
    payload = load_fixture("openverse_record_cc0.json")
    audio = parse_openverse_audio(payload, fetched_at=json_time())

    assert audio.source == "openverse"
    assert audio.provider_record_id == payload["id"]
    assert audio.title == payload["title"]
    assert audio.creator == "Frédéric Chopin"
    assert audio.upstream_provider == "wikimedia_audio"
    assert audio.upstream_provider_name == "wikimedia_audio"
    assert audio.upstream_licence == "cc0"
    assert audio.upstream_licence_version == "1.0"
    assert (
        audio.upstream_licence_url == "https://creativecommons.org/publicdomain/zero/1.0/deed.en/"
    )
    assert audio.landing_url.startswith("https://commons.wikimedia.org/")
    assert audio.download_url.startswith("https://upload.wikimedia.org/")
    assert audio.duration_ms == payload["duration"]
    assert audio.filetype == "ogg"
    assert audio.filesize == payload["filesize"]
    assert audio.raw_payload == payload
    assert audio.raw_sha256 == sha256_hex(canonical_json(payload))
    assert len(audio.raw_sha256) == 64


def json_time() -> Any:
    from datetime import UTC, datetime

    return datetime(2026, 12, 28, tzinfo=UTC)


def test_parse_rejects_payload_without_id() -> None:
    with pytest.raises(ProviderProtocolError):
        parse_openverse_audio({"title": "No id"}, fetched_at=json_time())


def test_parse_tolerates_bad_optional_fields() -> None:
    audio = parse_openverse_audio(
        {
            "id": "12345",
            "title": None,
            "creator": None,
            "creator_url": "javascript:alert(1)",
            "foreign_landing_url": None,
            "url": None,
            "license": None,
            "license_version": None,
            "license_url": None,
            "source": "Wikimedia_Audio",
            "provider": None,
            "duration": "not-a-number",
            "filesize": -5,
            "filetype": "",
            "thumbnail": "http://insecure.example/thumb.jpg",
            "audio_set": "not-a-dict",
        },
        fetched_at=json_time(),
    )

    assert audio.provider_record_id == "12345"
    assert audio.title == ""
    assert audio.creator == ""
    assert audio.creator_url is None
    assert audio.landing_url == ""
    assert audio.download_url == ""
    assert audio.upstream_provider == "wikimedia_audio"
    assert audio.upstream_licence == ""
    assert audio.upstream_licence_url == ""
    assert audio.duration_ms is None
    assert audio.filesize is None
    assert audio.filetype is None
    assert audio.thumbnail_url is None
    assert audio.album_title is None


def test_parse_reads_audio_set_title_as_album() -> None:
    audio = parse_openverse_audio(
        {"id": "abc", "audio_set": {"title": "Fixture Album"}}, fetched_at=json_time()
    )
    assert audio.album_title == "Fixture Album"


@pytest.mark.anyio
async def test_search_sends_approved_filters_and_auth_headers() -> None:
    captured: list[httpx2.Request] = []
    fixture = load_fixture("openverse_search_page.json")

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured.append(request)
        return httpx2.Response(200, json=fixture)

    adapter = OpenverseAdapter(
        adapter_settings(token="secret-token"), transport=httpx2.MockTransport(handler)
    )
    try:
        page = await adapter.search(query=" piano ", page=2, page_size=10)
    finally:
        await adapter.aclose()

    assert len(captured) == 1
    request = captured[0]
    assert request.method == "GET"
    assert request.url.host == "api.openverse.example"
    assert request.url.path == "/v1/audio/"
    params = parse_qs(request.url.query.decode())
    assert params == {
        "q": ["piano"],
        "license": ["cc0,pdm,by,by-sa"],
        "source": ["wikimedia_audio"],
        "page": ["2"],
        "page_size": ["10"],
    }
    assert request.headers["user-agent"] == USER_AGENT
    assert request.headers["authorization"] == "Bearer secret-token"
    assert request.headers["accept"] == "application/json"

    assert page.page == 1  # echoed from the fixture payload
    assert page.page_size == 20
    assert page.page_count == 1
    assert page.result_count == 3
    assert [item.provider_record_id for item in page.items] == [
        "aaaaaaaa-1111-4222-8333-444444444444",
        "bbbbbbbb-2222-4333-8444-555555555555",
        "cccccccc-3333-4444-8555-666666666666",
    ]
    assert page.items[0].upstream_licence == "cc0"
    assert page.items[2].upstream_licence == "by-sa"


@pytest.mark.anyio
async def test_search_omits_authorization_when_anonymous() -> None:
    captured: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured.append(request)
        return httpx2.Response(200, json={"result_count": 0, "page_count": 0, "results": []})

    adapter = OpenverseAdapter(adapter_settings(), transport=httpx2.MockTransport(handler))
    try:
        page = await adapter.search(query="piano", page=1, page_size=5)
    finally:
        await adapter.aclose()

    assert "authorization" not in captured[0].headers
    assert page.items == []
    assert page.result_count == 0
    assert page.page == 1
    assert page.page_size == 5


@pytest.mark.anyio
async def test_search_skips_malformed_results_and_rejects_bad_envelope() -> None:
    payload = {
        "result_count": 3,
        "page_count": 1,
        "results": [
            {"id": "ok-1", "title": "Fine"},
            "not-an-object",
            {"title": "Missing id"},
        ],
    }

    def handler(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json=payload)

    adapter = OpenverseAdapter(adapter_settings(), transport=httpx2.MockTransport(handler))
    try:
        page = await adapter.search(query="x", page=1, page_size=5)
    finally:
        await adapter.aclose()
    assert [item.provider_record_id for item in page.items] == ["ok-1"]

    bad_adapter = OpenverseAdapter(
        adapter_settings(),
        transport=httpx2.MockTransport(
            lambda _: httpx2.Response(200, json={"results": "not-a-list"})
        ),
    )
    try:
        with pytest.raises(ProviderProtocolError):
            await bad_adapter.search(query="x", page=1, page_size=5)
    finally:
        await bad_adapter.aclose()


@pytest.mark.anyio
async def test_search_and_fetch_validate_arguments_without_network() -> None:
    def handler(_: httpx2.Request) -> httpx2.Response:
        raise AssertionError("No HTTP request should have been made")

    adapter = OpenverseAdapter(adapter_settings(), transport=httpx2.MockTransport(handler))
    try:
        with pytest.raises(ProviderProtocolError):
            await adapter.search(query="   ", page=1, page_size=5)
        with pytest.raises(ProviderProtocolError):
            await adapter.search(query="x", page=0, page_size=5)
        with pytest.raises(ProviderProtocolError):
            await adapter.search(query="x", page=1, page_size=MAX_PAGE_SIZE + 1)
        for bad_id in ("", "  ", "../audio/x", "id?x=1", "id#frag", "x" * 201):
            with pytest.raises(ProviderProtocolError):
                await adapter.fetch_record(bad_id)
    finally:
        await adapter.aclose()


@pytest.mark.anyio
async def test_fetch_record_reads_exact_record() -> None:
    payload = load_fixture("openverse_record_cc0.json")
    captured: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured.append(request)
        return httpx2.Response(200, json=payload)

    adapter = OpenverseAdapter(adapter_settings(), transport=httpx2.MockTransport(handler))
    try:
        audio = await adapter.fetch_record(f"  {payload['id']}  ")
    finally:
        await adapter.aclose()

    assert captured[0].url.path == f"/v1/audio/{payload['id']}/"
    assert audio.provider_record_id == payload["id"]
    assert audio.fetched_at.tzinfo is not None


@pytest.mark.anyio
async def test_fetch_record_rejects_mismatched_record_id() -> None:
    payload = load_fixture("openverse_record_cc0.json")

    def handler(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json=payload)

    adapter = OpenverseAdapter(adapter_settings(), transport=httpx2.MockTransport(handler))
    try:
        with pytest.raises(ProviderProtocolError):
            await adapter.fetch_record("some-other-id")
    finally:
        await adapter.aclose()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status_code", "headers", "error_type", "retry_after"),
    [
        (404, {}, ProviderRecordNotFound, None),
        (429, {"Retry-After": "30"}, ProviderRateLimited, "30"),
        (429, {}, ProviderRateLimited, None),
        (500, {}, ProviderUnavailable, None),
        (503, {}, ProviderUnavailable, None),
        (403, {}, ProviderProtocolError, None),
        (301, {}, ProviderProtocolError, None),
    ],
)
async def test_fetch_record_maps_http_errors(
    status_code: int,
    headers: dict[str, str],
    error_type: type[Exception],
    retry_after: str | None,
) -> None:
    def handler(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(status_code, headers=headers, json={"detail": "nope"})

    adapter = OpenverseAdapter(adapter_settings(), transport=httpx2.MockTransport(handler))
    try:
        with pytest.raises(error_type) as excinfo:
            await adapter.fetch_record("record-1")
    finally:
        await adapter.aclose()
    if isinstance(excinfo.value, ProviderRateLimited):
        assert excinfo.value.retry_after == retry_after
        assert excinfo.value.code == "provider_rate_limited"
    if isinstance(excinfo.value, ProviderRecordNotFound):
        assert "record-1" in excinfo.value.message


@pytest.mark.anyio
async def test_invalid_json_and_timeouts_map_to_provider_errors() -> None:
    bad_json = OpenverseAdapter(
        adapter_settings(),
        transport=httpx2.MockTransport(lambda _: httpx2.Response(200, text="<html>oops</html>")),
    )
    try:
        with pytest.raises(ProviderProtocolError):
            await bad_json.search(query="x", page=1, page_size=5)
    finally:
        await bad_json.aclose()

    def raise_timeout(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("timed out", request=request)

    timing_out = OpenverseAdapter(adapter_settings(), transport=httpx2.MockTransport(raise_timeout))
    try:
        with pytest.raises(ProviderUnavailable):
            await timing_out.fetch_record("record-1")
    finally:
        await timing_out.aclose()


@pytest.mark.anyio
async def test_connection_errors_map_to_provider_unavailable() -> None:
    def raise_connect(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    adapter = OpenverseAdapter(adapter_settings(), transport=httpx2.MockTransport(raise_connect))
    try:
        with pytest.raises(ProviderUnavailable) as excinfo:
            await adapter.search(query="x", page=1, page_size=5)
    finally:
        await adapter.aclose()
    assert excinfo.value.code == "provider_unavailable"
