"""Curator import rules: gate refusals, provider/media errors, duplicates, search, listing."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from app.catalogue.media_fetch import MediaFetchError
from app.catalogue.provider import (
    ProviderProtocolError,
    ProviderRateLimited,
    ProviderRecordNotFound,
    ProviderUnavailable,
    SearchPage,
)
from tests.factories import (
    RECORD_ID,
    SECOND_RECORD_ID,
    THIRD_RECORD_ID,
    cc0_payload,
    fetch_result,
    openverse_payload,
    provider_audio_from_payload,
)
from tests.support import Harness, fixture_bytes

ALLOWLIST_REASONS = "is not on the allowlist"


def unallowlisted_payload(**overrides: Any) -> dict[str, Any]:
    """A real-world-common Wikimedia licence (CC BY-SA 3.0) that is deliberately not allowlisted."""
    payload = openverse_payload(
        id=THIRD_RECORD_ID,
        title="Old Licence Waltz",
        license="by-sa",
        license_version="3.0",
        license_url="https://creativecommons.org/licenses/by-sa/3.0/",
        attribution=(
            '"Old Licence Waltz" by Test Composer is licensed under CC BY-SA 3.0 '
            "(https://creativecommons.org/licenses/by-sa/3.0/)."
        ),
        url="https://upload.wikimedia.org/wikipedia/commons/d/dd/Old_Licence_Waltz.ogg",
        foreign_landing_url="https://commons.wikimedia.org/wiki/File:Old_Licence_Waltz.ogg",
    )
    payload.update(overrides)
    return payload


def test_import_refuses_unallowlisted_licence_and_stores_nothing(harness: Harness) -> None:
    _, record_id = harness.register_media(unallowlisted_payload())

    response = harness.post_import(record_id)

    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["code"] == "licence_gate_failed"
    assert body["title"] == "Licence gate failed"
    assert isinstance(body["reasons"], list)
    assert any(ALLOWLIST_REASONS in reason for reason in body["reasons"]), body["reasons"]

    # No track, evidence, source record, job, or stored object was created.
    assert harness.client.get("/api/v1/curator/tracks", headers=harness.auth).json()["total"] == 0
    assert harness.client.get("/api/v1/curator/jobs", headers=harness.auth).json()["total"] == 0
    assert harness.client.get("/api/v1/tracks").json()["total"] == 0
    assert harness.storage.keys() == []
    # The licence gate runs before any media download.
    assert harness.fetcher.calls == []


@pytest.mark.parametrize(
    ("overrides", "expected_reason"),
    [
        (
            {
                "source": "jamendo",
                "provider": "jamendo",
                "foreign_landing_url": "https://www.jamendo.com/track/1",
                "url": "https://prod-1.storage.jamendo.com/?trackid=1",
            },
            "Upstream provider 'jamendo' is not approved for import.",
        ),
        (
            {
                "foreign_landing_url": "https://example.com/audio/test-tone",
            },
            "Source landing URL is not on the approved upstream host.",
        ),
        (
            {
                "url": "https://upload.wikimedia.org.evil.example/Test_Tone.ogg",
            },
            "Audio URL is not on an approved media host for this upstream provider.",
        ),
        (
            {
                "attribution": "A recording with no creator or licence link.",
            },
            "Attribution text must name the creator for cc-by-4.0.",
        ),
        (
            {
                "license_version": "2.0",
                "license_url": "https://creativecommons.org/licenses/by/2.0/",
            },
            "is not on the allowlist",
        ),
    ],
)
def test_import_refusals_explain_every_gate_reason(
    harness: Harness, overrides: dict[str, Any], expected_reason: str
) -> None:
    _, record_id = harness.register_media(openverse_payload(**overrides))

    response = harness.post_import(record_id)

    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == "licence_gate_failed"
    assert any(expected_reason in reason for reason in body["reasons"]), body["reasons"]
    assert harness.storage.keys() == []
    assert harness.fetcher.calls == []
    assert harness.client.get("/api/v1/curator/tracks", headers=harness.auth).json()["total"] == 0


def test_duplicate_import_is_a_conflict_pointing_at_the_track(harness: Harness) -> None:
    first = harness.import_track()

    second = harness.post_import(RECORD_ID)

    assert second.status_code == 409, second.text
    body = second.json()
    assert body["code"] == "already_imported"
    assert body["track_id"] == first["id"]
    assert body["provider_record_id"] == RECORD_ID
    assert len(harness.adapter.fetch_calls) == 1
    assert harness.client.get("/api/v1/curator/tracks", headers=harness.auth).json()["total"] == 1


def test_import_validates_input_and_rejects_unknown_sources(harness: Harness) -> None:
    for body in ({}, {"provider_record_id": ""}, {"provider_record_id": RECORD_ID, "source": ""}):
        invalid = harness.client.post("/api/v1/curator/imports", json=body, headers=harness.auth)
        assert invalid.status_code == 422, body
        assert invalid.json()["code"] == "validation_error"

    for source in ("jamendo", "freesound", "openverse-staging"):
        unknown = harness.post_import(RECORD_ID, source=source)
        assert unknown.status_code == 404, source
        assert unknown.json()["code"] == "source_not_found"

    missing = harness.post_import("no-such-record")
    assert missing.status_code == 404
    assert missing.json()["code"] == "provider_record_not_found"
    assert harness.storage.keys() == []


@pytest.mark.parametrize(
    ("error", "status_code", "code", "retry_after"),
    [
        (ProviderRateLimited(retry_after="30"), 429, "provider_rate_limited", "30"),
        (ProviderRateLimited(retry_after=None), 429, "provider_rate_limited", None),
        (ProviderUnavailable(), 503, "provider_unavailable", None),
        (
            ProviderProtocolError("Openverse returned invalid JSON."),
            502,
            "provider_protocol_error",
            None,
        ),
        (ProviderRecordNotFound(RECORD_ID), 404, "provider_record_not_found", None),
    ],
)
def test_provider_failures_map_to_problem_responses(
    harness: Harness,
    error: Exception,
    status_code: int,
    code: str,
    retry_after: str | None,
) -> None:
    harness.adapter.add(openverse_payload())
    harness.adapter.fetch_error = error  # type: ignore[assignment]

    response = harness.post_import(RECORD_ID)

    assert response.status_code == status_code, response.text
    assert response.json()["code"] == code
    if retry_after is not None:
        assert response.headers["retry-after"] == retry_after
    else:
        assert "retry-after" not in response.headers
    assert harness.storage.keys() == []


@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (MediaFetchError("media_host_not_allowed", "Host is not approved."), 422),
        (MediaFetchError("media_host_private_address", "Host resolves to a private address."), 422),
        (MediaFetchError("media_too_large", "The file exceeds the size limit."), 422),
        (MediaFetchError("unsupported_media_type", "The response is not audio."), 422),
        (MediaFetchError("media_fetch_timeout", "Timed out downloading the original."), 502),
        (MediaFetchError("media_fetch_failed", "Upstream returned HTTP 503."), 502),
    ],
)
def test_media_fetch_failures_are_reported_without_storing_anything(
    harness: Harness, error: MediaFetchError, status_code: int
) -> None:
    payload, record_id = harness.register_media(openverse_payload())
    harness.fetcher.responses[payload["url"]] = error

    response = harness.post_import(record_id)

    assert response.status_code == status_code, response.text
    body = response.json()
    assert body["code"] == error.code
    assert body["reasons"] == [error.message]
    assert harness.client.get("/api/v1/curator/tracks", headers=harness.auth).json()["total"] == 0
    assert harness.storage.keys() == []


def test_storage_failure_during_import_rolls_back_and_returns_503(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.storage import StorageError

    _, record_id = harness.register_media(openverse_payload())

    async def failing_put(*, key: str, body: bytes, content_type: str) -> None:
        raise StorageError("bucket unavailable")

    monkeypatch.setattr(harness.storage, "put_object", failing_put)

    response = harness.post_import(record_id)

    assert response.status_code == 503, response.text
    assert response.json()["code"] == "storage_unavailable"
    assert harness.client.get("/api/v1/curator/tracks", headers=harness.auth).json()["total"] == 0
    assert harness.client.get("/api/v1/curator/jobs", headers=harness.auth).json()["total"] == 0

    # Once storage recovers the same record can be imported cleanly.
    monkeypatch.undo()
    retried = harness.post_import(record_id)
    assert retried.status_code == 201, retried.text


def test_search_marks_importable_rejected_and_already_imported_records(harness: Harness) -> None:
    importable_cc0 = cc0_payload()
    importable_by = openverse_payload(
        id=RECORD_ID,
        title="Attribution Etude",
        attribution=(
            '"Attribution Etude" by Test Composer is licensed under CC BY 4.0 '
            "(https://creativecommons.org/licenses/by/4.0/)."
        ),
    )
    unallowlisted = unallowlisted_payload()
    unapproved = openverse_payload(
        id="44444444-5555-4666-8777-888888888888",
        title="Closed Catalogue Tune",
        source="jamendo",
        provider="jamendo",
        foreign_landing_url="https://www.jamendo.com/track/42",
        url="https://prod-1.storage.jamendo.com/?trackid=42",
    )
    records = [importable_cc0, importable_by, unallowlisted, unapproved]
    audio_items = [provider_audio_from_payload(record) for record in records]
    harness.adapter.search_result = SearchPage(
        items=audio_items, page=2, page_size=5, page_count=4, result_count=17
    )

    response = harness.client.get(
        "/api/v1/curator/search",
        params={"q": "piano", "page": 2, "page_size": 5},
        headers=harness.auth,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert harness.adapter.search_calls == [{"query": "piano", "page": 2, "page_size": 5}]
    assert body["source"] == "openverse" and body["query"] == "piano"
    assert (body["page"], body["page_size"], body["page_count"], body["result_count"]) == (
        2,
        5,
        4,
        17,
    )
    items = {item["title"]: item for item in body["items"]}
    assert len(items) == 4

    cc0 = items["Second Tone"]
    assert cc0["provider_record_id"] == SECOND_RECORD_ID
    assert cc0["mapped_licence_id"] == "cc0-1.0"
    assert cc0["licence_name"] == "CC0 1.0 Universal"
    assert cc0["importable"] is True and cc0["reasons"] == []
    assert cc0["already_imported"] is False and cc0["imported_track_id"] is None
    assert cc0["upstream_provider_name"] == "Wikimedia Commons"
    assert len(cc0["raw_sha256"]) == 64

    by = items["Attribution Etude"]
    assert by["mapped_licence_id"] == "cc-by-4.0" and by["importable"] is True

    old = items["Old Licence Waltz"]
    assert old["mapped_licence_id"] is None and old["licence_name"] is None
    assert old["importable"] is False
    assert any(ALLOWLIST_REASONS in reason for reason in old["reasons"])

    closed = items["Closed Catalogue Tune"]
    assert closed["importable"] is False
    assert any(
        "Upstream provider 'jamendo' is not approved" in reason for reason in closed["reasons"]
    )

    # Import one of the search hits: it must now be flagged instead of offered again.
    harness.adapter.add(importable_cc0)
    harness.fetcher.responses[importable_cc0["url"]] = fetch_result(fixture_bytes("tone-4s.wav"))
    imported = harness.post_import(SECOND_RECORD_ID)
    assert imported.status_code == 201, imported.text
    imported_id = imported.json()["id"]

    second_search = harness.client.get(
        "/api/v1/curator/search", params={"q": "piano"}, headers=harness.auth
    ).json()
    again = {item["title"]: item for item in second_search["items"]}["Second Tone"]
    assert again["already_imported"] is True
    assert again["importable"] is False
    assert again["imported_track_id"] == imported_id
    assert "This provider record has already been imported." in again["reasons"]


def test_search_validates_parameters_and_maps_provider_errors(harness: Harness) -> None:
    for params in ({}, {"q": ""}, {"q": "piano", "page": 0}, {"q": "piano", "page_size": 21}):
        invalid = harness.client.get("/api/v1/curator/search", params=params, headers=harness.auth)
        assert invalid.status_code == 422, params
        assert invalid.json()["code"] == "validation_error"

    unknown = harness.client.get(
        "/api/v1/curator/search", params={"q": "piano", "source": "jamendo"}, headers=harness.auth
    )
    assert unknown.status_code == 404 and unknown.json()["code"] == "source_not_found"

    harness.adapter.search_error = ProviderRateLimited(retry_after="120")
    limited = harness.client.get(
        "/api/v1/curator/search", params={"q": "piano"}, headers=harness.auth
    )
    assert limited.status_code == 429
    assert limited.json()["code"] == "provider_rate_limited"
    assert limited.headers["retry-after"] == "120"

    harness.adapter.search_error = ProviderUnavailable()
    unavailable = harness.client.get(
        "/api/v1/curator/search", params={"q": "piano"}, headers=harness.auth
    )
    assert unavailable.status_code == 503
    assert unavailable.json()["code"] == "provider_unavailable"


def test_curator_track_and_job_listings(harness: Harness) -> None:
    first = harness.import_track(openverse_payload())
    second = harness.import_track(cc0_payload())

    listing = harness.client.get("/api/v1/curator/tracks", headers=harness.auth)
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 2 and body["pages"] == 1 and body["page_size"] == 20
    assert {item["id"] for item in body["items"]} == {first["id"], second["id"]}
    summary = next(item for item in body["items"] if item["id"] == first["id"])
    assert summary["status"] == "processing"
    assert summary["latest_job"]["status"] == "queued"
    assert summary["artist_name"] == "Test Composer"
    assert summary["release_title"] == "Test Tone"

    in_review = harness.client.get(
        "/api/v1/curator/tracks", params={"status": "in_review"}, headers=harness.auth
    ).json()
    assert in_review["total"] == 0 and in_review["items"] == []

    filtered = harness.client.get(
        "/api/v1/curator/tracks", params={"status": "processing"}, headers=harness.auth
    ).json()
    assert filtered["total"] == 2

    paged = harness.client.get(
        "/api/v1/curator/tracks", params={"page": 2, "page_size": 1}, headers=harness.auth
    ).json()
    assert paged["total"] == 2 and paged["pages"] == 2 and len(paged["items"]) == 1

    bad_status = harness.client.get(
        "/api/v1/curator/tracks", params={"status": "deleted"}, headers=harness.auth
    )
    assert bad_status.status_code == 422 and bad_status.json()["code"] == "invalid_status"

    jobs = harness.client.get("/api/v1/curator/jobs", headers=harness.auth).json()
    assert jobs["total"] == 2
    job = jobs["items"][0]
    assert (
        job["status"] == "queued"
        and job["attempts"] == 0
        and job["track_id"]
        in {
            first["id"],
            second["id"],
        }
    )
    job_detail = harness.client.get(f"/api/v1/curator/jobs/{job['id']}", headers=harness.auth)
    assert job_detail.status_code == 200 and job_detail.json() == job
    queued = harness.client.get(
        "/api/v1/curator/jobs", params={"status": "queued"}, headers=harness.auth
    ).json()
    assert queued["total"] == 2
    bad_job_status = harness.client.get(
        "/api/v1/curator/jobs", params={"status": "paused"}, headers=harness.auth
    )
    assert bad_job_status.status_code == 422 and bad_job_status.json()["code"] == "invalid_status"

    unknown = uuid4()
    missing_job = harness.client.get(f"/api/v1/curator/jobs/{unknown}", headers=harness.auth)
    assert missing_job.status_code == 404 and missing_job.json()["code"] == "job_not_found"
    missing_track = harness.client.get(f"/api/v1/curator/tracks/{unknown}", headers=harness.auth)
    assert missing_track.status_code == 404 and missing_track.json()["code"] == "track_not_found"
    for action in ("approve", "retry"):
        missing_action = harness.client.post(
            f"/api/v1/curator/tracks/{unknown}/{action}", headers=harness.auth
        )
        assert missing_action.status_code == 404
        assert missing_action.json()["code"] == "track_not_found"
