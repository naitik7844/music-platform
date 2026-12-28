"""End-to-end catalogue flow: import → real FFmpeg worker → approve → public catalogue & media."""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select

from app.catalogue.evidence import (
    CHANGES_NOTICE,
    DOWNLOADS_NOTICE,
    EvidenceSnapshot,
    snapshot_digest,
)
from app.catalogue.service import assess_audio
from app.models.catalogue import LicenceEvidence
from tests.factories import cc0_payload, openverse_payload, provider_audio_from_payload
from tests.support import QUEUE_KEY, Harness, fixture_bytes, redis_list

OPENVERSE_NOTICE = "Made using Openverse. Not endorsed or certified by Openverse."


def test_import_worker_approve_publish_end_to_end(harness: Harness) -> None:
    wav = fixture_bytes("tone-4s.wav")
    payload, record_id = harness.register_media(openverse_payload())

    # --- import: licence gate passes, original stored, evidence + job recorded -----------------
    response = harness.post_import(record_id)
    assert response.status_code == 201, response.text
    imported = response.json()
    track_id = imported["id"]

    assert harness.fetcher.calls == [(payload["url"], ("upload.wikimedia.org",))]
    assert imported["status"] == "processing"
    assert imported["licence_id"] == "cc-by-4.0"
    assert imported["duration_seconds"] is None
    assert imported["published_at"] is None
    assert imported["artist_name"] == "Test Composer"
    assert imported["release_title"] == "Test Tone"
    assert imported["source_record"]["provider_record_id"] == record_id
    assert imported["source_record"]["source_slug"] == "openverse"
    assert imported["source_record"]["source_url"] == payload["foreign_landing_url"]
    assert len(imported["source_record"]["payload_sha256"]) == 64

    assert len(imported["evidence"]) == 1
    evidence = imported["evidence"][0]
    assert evidence["decision"] == "passed"
    assert evidence["reasons"] == []
    assert evidence["licence_id"] == "cc-by-4.0"
    assert evidence["approved_by"] is None and evidence["approved_at"] is None
    assert evidence["decided_by"] == "licence-gate/1"
    assert evidence["reviewer"] == "test-curator"
    expected_digest = assess_audio(provider_audio_from_payload(payload)).draft.snapshot_sha256
    assert evidence["snapshot_sha256"] == expected_digest
    assert evidence["evidence_snapshot"]["mapped_licence_id"] == "cc-by-4.0"
    assert evidence["evidence_snapshot"]["download_allowed"] is True

    assets = {asset["kind"]: asset for asset in imported["media_assets"]}
    assert set(assets) == {"original"}
    assert assets["original"]["status"] == "ready"
    assert assets["original"]["storage_key"] == f"tracks/{track_id}/original/source.wav"
    assert assets["original"]["checksum_sha256"] == hashlib.sha256(wav).hexdigest()
    assert assets["original"]["metadata"]["source_url"] == payload["url"]
    assert harness.storage.get_stored(f"tracks/{track_id}/original/source.wav") == (
        wav,
        "audio/wav",
    )

    assert [job["status"] for job in imported["jobs"]] == ["queued"]
    assert imported["jobs"][0]["attempts"] == 0
    assert imported["latest_job"]["status"] == "queued"
    assert [event["action"] for event in imported["audit_events"]] == ["imported"]
    assert asyncio.run(redis_list(harness.settings.redis_url, QUEUE_KEY)) == [
        imported["jobs"][0]["id"]
    ]

    # --- nothing is public before processing and curator approval -----------------------------
    assert harness.client.get("/api/v1/tracks").json()["total"] == 0
    assert harness.public_track(track_id).status_code == 404
    early_approve = harness.approve(track_id)
    assert early_approve.status_code == 409
    assert early_approve.json()["code"] == "invalid_transition"
    for path in (
        f"/api/v1/media/tracks/{track_id}/hls/master.m3u8",
        f"/api/v1/media/tracks/{track_id}/waveform.json",
        f"/api/v1/media/tracks/{track_id}/attribution.txt",
        f"/api/v1/tracks/{track_id}/download",
    ):
        assert harness.client.get(path).status_code == 404, path

    # --- worker: real FFmpeg HLS ladder, waveform, download copy and sidecar ------------------
    outcomes = harness.process()
    assert [(outcome.status) for outcome in outcomes] == ["succeeded"]

    processed = harness.curator_track(track_id)
    assert processed["status"] == "in_review"
    assert processed["status_reason"] is None
    assert processed["duration_seconds"] == 4.0
    assets = {asset["kind"]: asset for asset in processed["media_assets"]}
    assert set(assets) == {"original", "hls_master", "waveform", "download", "attribution_sidecar"}
    assert all(asset["status"] == "ready" for asset in assets.values())

    hls_meta = assets["hls_master"]["metadata"]
    assert [entry["name"] for entry in hls_meta["renditions"]] == ["64k", "128k", "256k"]
    assert hls_meta["codec"] == "aac-lc" and hls_meta["independent_segments"] is True
    assert hls_meta["segment_seconds"] == 4
    paths = [entry["path"] for entry in hls_meta["files"]]
    assert paths[0] == "master.m3u8"
    for rendition in ("64k", "128k", "256k"):
        assert f"{rendition}/playlist.m3u8" in paths
        assert any(path.startswith(f"{rendition}/segment_") for path in paths)
    for entry in hls_meta["files"]:
        stored, _content_type = harness.storage.get_stored(f"tracks/{track_id}/hls/{entry['path']}")
        assert len(stored) == entry["byte_size"], entry["path"]
        assert hashlib.sha256(stored).hexdigest() == entry["sha256"], entry["path"]

    assert 230 <= assets["waveform"]["metadata"]["buckets"] <= 240
    assert assets["download"]["metadata"]["container"] == "m4a"
    assert assets["attribution_sidecar"]["metadata"]["includes"] == [
        "attribution",
        "licence",
        "source",
        "changes",
    ]

    job = processed["jobs"][0]
    assert job["status"] == "succeeded"
    assert job["attempts"] == 1
    assert job["error_code"] is None
    assert job["started_at"] is not None and job["finished_at"] is not None
    assert [event["action"] for event in processed["audit_events"]] == [
        "imported",
        "processing_succeeded",
    ]

    # Processed but still not approved → still invisible to the public.
    assert harness.client.get("/api/v1/tracks").json()["total"] == 0
    assert harness.public_track(track_id).status_code == 404
    assert harness.client.get(f"/api/v1/tracks/{track_id}/download").status_code == 404
    for name in ("waveform.json", "ATTRIBUTION.txt", "download.m4a"):
        assert f"tracks/{track_id}/{name}" in harness.storage.keys()

    # --- approve: re-runs the licence gate and publishes --------------------------------------
    approved = harness.approve(track_id, notes="Checked the source file page.")
    assert approved.status_code == 200, approved.text
    published = approved.json()
    assert published["status"] == "published"
    assert published["published_at"] is not None
    approved_evidence = published["evidence"][0]
    assert approved_evidence["approved_by"] == "test-curator"
    assert approved_evidence["approved_at"] is not None
    assert approved_evidence["review_notes"] == "Checked the source file page."
    assert [event["action"] for event in published["audit_events"]] == [
        "imported",
        "processing_succeeded",
        "published",
    ]

    # --- public catalogue ---------------------------------------------------------------------
    listing = harness.client.get("/api/v1/tracks")
    assert listing.status_code == 200
    page = listing.json()
    assert page["total"] == 1 and page["pages"] == 1 and page["page"] == 1
    summary = page["items"][0]
    assert summary["id"] == track_id
    assert summary["slug"] == "test-tone"
    assert summary["title"] == "Test Tone"
    assert summary["artist"] == {
        "id": imported["artist"]["id"],
        "slug": "test-composer",
        "name": "Test Composer",
    }
    assert summary["release"]["title"] == "Test Tone"
    assert summary["licence"]["id"] == "cc-by-4.0"
    assert summary["licence"]["name"] == "Creative Commons Attribution 4.0"
    assert summary["licence"]["url"] == "https://creativecommons.org/licenses/by/4.0/"
    assert summary["licence"]["attribution_required"] is True
    assert summary["licence"]["share_alike"] is False
    assert summary["attribution_text"] == payload["attribution"]
    assert summary["duration_seconds"] == 4.0
    assert summary["stream_url"] == f"/api/v1/media/tracks/{track_id}/hls/master.m3u8"
    assert summary["waveform_url"] == f"/api/v1/media/tracks/{track_id}/waveform.json"
    assert summary["download_url"] == f"/api/v1/tracks/{track_id}/download"
    assert summary["download_allowed"] is True

    detail_response = harness.public_track(track_id)
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    provenance = detail["provenance"]
    assert provenance["source"] == "openverse"
    assert provenance["source_name"] == "Openverse"
    assert provenance["upstream_provider"] == "wikimedia_audio"
    assert provenance["upstream_provider_name"] == "Wikimedia Commons"
    assert provenance["provider_record_id"] == record_id
    assert provenance["landing_url"] == payload["foreign_landing_url"]

    public_evidence = detail["evidence"]
    assert public_evidence["decision"] == "passed"
    assert public_evidence["gate_version"] == "licence-gate/1"
    assert public_evidence["creator_name"] == "Test Composer"
    assert public_evidence["creator_url"] == payload["creator_url"]
    assert public_evidence["licence_url"] == payload["license_url"]
    assert public_evidence["upstream_licence"] == "by"
    assert public_evidence["licence_version"] == "4.0"
    assert public_evidence["attribution_text"] == payload["attribution"]
    assert public_evidence["download_allowed"] is True
    assert public_evidence["snapshot_sha256"] == expected_digest
    assert public_evidence["approved_by"] == "test-curator"
    assert public_evidence["reviewer"] == "test-curator"
    snapshot = EvidenceSnapshot.model_validate(public_evidence["evidence_snapshot"])
    assert snapshot_digest(snapshot) == expected_digest
    assert snapshot.raw_sha256 == imported["source_record"]["payload_sha256"]
    assert snapshot.download_url == payload["url"]
    assert detail["changes_notice"] == CHANGES_NOTICE
    assert detail["download_notice"] == DOWNLOADS_NOTICE

    # --- artists, releases, licences ----------------------------------------------------------
    artists = harness.client.get("/api/v1/artists").json()
    assert artists["total"] == 1
    assert artists["items"][0] == {
        "id": imported["artist"]["id"],
        "slug": "test-composer",
        "name": "Test Composer",
        "track_count": 1,
        "release_count": 1,
    }
    artist_detail = harness.client.get(f"/api/v1/artists/{imported['artist']['id']}").json()
    assert artist_detail["track_count"] == 1 and artist_detail["release_count"] == 1
    assert [track["id"] for track in artist_detail["tracks"]] == [track_id]
    assert artist_detail["releases"][0]["title"] == "Test Tone"
    assert artist_detail["releases"][0]["track_count"] == 1

    releases = harness.client.get("/api/v1/releases").json()
    assert releases["total"] == 1
    assert releases["items"][0]["id"] == imported["release"]["id"]
    assert releases["items"][0]["artist"]["name"] == "Test Composer"
    release_detail = harness.client.get(f"/api/v1/releases/{imported['release']['id']}").json()
    assert [track["id"] for track in release_detail["tracks"]] == [track_id]
    assert release_detail["track_count"] == 1

    licences = harness.client.get("/api/v1/licences").json()
    assert [item["id"] for item in licences["items"]] == [
        "cc-by-3.0",
        "cc-by-4.0",
        "cc-by-sa-4.0",
        "cc0-1.0",
        "pdm-1.0",
    ]
    licence = harness.client.get("/api/v1/licences/cc-by-4.0").json()
    assert licence["spdx_id"] == "CC-BY-4.0" and licence["allows_download"] is True

    # --- HLS playlists are served by the API; segments redirect to signed storage URLs --------
    master_response = harness.client.get(f"/api/v1/media/tracks/{track_id}/hls/master.m3u8")
    assert master_response.status_code == 200
    assert master_response.headers["content-type"].startswith("application/vnd.apple.mpegurl")
    master = master_response.text
    assert master.startswith("#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-INDEPENDENT-SEGMENTS\n")
    playlists = [line for line in master.splitlines() if line.endswith(".m3u8")]
    assert playlists == ["64k/playlist.m3u8", "128k/playlist.m3u8", "256k/playlist.m3u8"]

    for playlist in playlists:
        playlist_response = harness.client.get(f"/api/v1/media/tracks/{track_id}/hls/{playlist}")
        assert playlist_response.status_code == 200, playlist
        lines = playlist_response.text.splitlines()
        assert lines[0] == "#EXTM3U"
        assert "#EXT-X-PLAYLIST-TYPE:VOD" in lines
        segments = [line for line in lines if line.endswith(".ts")]
        assert segments, playlist
        segment_path = str(PurePosixPath(playlist).parent / segments[0])
        segment_response = harness.client.get(
            f"/api/v1/media/tracks/{track_id}/hls/{segment_path}", follow_redirects=False
        )
        assert segment_response.status_code == 302
        location = segment_response.headers["location"]
        assert location.startswith(f"https://storage.invalid/tracks/{track_id}/hls/{segment_path}?")
        assert "expires_in=300" in location

    not_listed = harness.client.get(f"/api/v1/media/tracks/{track_id}/hls/segment_99999.ts")
    assert not_listed.status_code == 404 and not_listed.json()["code"] == "media_not_found"
    traversal = harness.client.get(
        f"/api/v1/media/tracks/{track_id}/hls/..%2Foriginal%2Fsource.wav"
    )
    assert traversal.status_code == 404

    # --- waveform, attribution sidecar, download manifest ------------------------------------
    waveform_response = harness.client.get(f"/api/v1/media/tracks/{track_id}/waveform.json")
    assert waveform_response.status_code == 200
    assert waveform_response.headers["content-type"].startswith("application/json")
    waveform = waveform_response.json()
    assert waveform["version"] == 1 and waveform["channels"] == 1
    assert waveform["sample_rate"] == 8000
    assert waveform["buckets"] == len(waveform["peaks"])
    assert 230 <= waveform["buckets"] <= 240
    assert abs(waveform["duration_seconds"] - 4.0) < 0.05
    assert all(0.0 <= peak <= 1.0 for peak in waveform["peaks"])
    assert max(waveform["peaks"]) > 0.5
    # The fixture is silent between 1.5s and 2.0s (buckets 90..120).
    assert max(waveform["peaks"][93:117]) < 0.05

    attribution_response = harness.client.get(f"/api/v1/media/tracks/{track_id}/attribution.txt")
    assert attribution_response.status_code == 200
    assert attribution_response.headers["content-type"].startswith("text/plain")
    for expected in (
        "Title: Test Tone",
        "Creator: Test Composer (https://commons.wikimedia.org/wiki/User:Test)",
        "Licence: Creative Commons Attribution 4.0",
        "Licence URL: https://creativecommons.org/licenses/by/4.0/",
        "Source: Openverse via Wikimedia Commons",
        "Source URL: https://commons.wikimedia.org/wiki/File:Test_Tone.ogg",
        f"Evidence snapshot SHA-256: {expected_digest}",
        payload["attribution"],
        CHANGES_NOTICE,
        OPENVERSE_NOTICE,
    ):
        assert expected in attribution_response.text, expected

    download_response = harness.client.get(f"/api/v1/tracks/{track_id}/download")
    assert download_response.status_code == 200, download_response.text
    assert download_response.headers["cache-control"] == "no-store"
    manifest = download_response.json()
    assert manifest["track_id"] == track_id
    assert manifest["title"] == "Test Tone" and manifest["artist"] == "Test Composer"
    assert manifest["licence"]["id"] == "cc-by-4.0"
    assert manifest["licence"]["allows_download"] is True
    assert manifest["attribution_text"] == payload["attribution"]
    assert manifest["changes_notice"] == CHANGES_NOTICE
    assert manifest["source_url"] == payload["foreign_landing_url"]
    assert manifest["source_name"] == "Openverse"
    assert manifest["attribution_notice"] == OPENVERSE_NOTICE

    audio_file = manifest["audio"]
    assert audio_file["filename"] == "test-composer-test-tone.m4a"
    assert audio_file["content_type"] == "audio/mp4"
    assert audio_file["expires_in_seconds"] == 300
    assert audio_file["url"].startswith(f"https://storage.invalid/tracks/{track_id}/download.m4a?")
    m4a, m4a_content_type = harness.storage.get_stored(f"tracks/{track_id}/download.m4a")
    assert m4a_content_type == "audio/mp4"
    assert m4a[4:8] == b"ftyp", "Expected an MP4/M4A container"
    assert hashlib.sha256(m4a).hexdigest() == audio_file["sha256"]
    assert len(m4a) == audio_file["byte_size"]

    sidecar_file = manifest["attribution_file"]
    assert sidecar_file["filename"] == "ATTRIBUTION.txt"
    assert sidecar_file["content_type"].startswith("text/plain")
    assert sidecar_file["url"].startswith(
        f"https://storage.invalid/tracks/{track_id}/ATTRIBUTION.txt?"
    )
    sidecar_bytes = harness.storage.get_stored(f"tracks/{track_id}/ATTRIBUTION.txt")[0]
    assert hashlib.sha256(sidecar_bytes).hexdigest() == sidecar_file["sha256"]
    assert sidecar_bytes.decode("utf-8") == attribution_response.text


def test_catalogue_search_filters_and_pagination(harness: Harness) -> None:
    first = harness.publish_track()
    second_payload = cc0_payload(
        title="Second Tone",
        creator="Other Artist",
        creator_url="https://commons.wikimedia.org/wiki/User:Other",
        attribution=(
            '"Second Tone" by Other Artist is marked with CC0 1.0. '
            "To view the terms, visit https://creativecommons.org/publicdomain/zero/1.0/deed.en/."
        ),
        url="https://upload.wikimedia.org/wikipedia/commons/c/cd/Second_Tone.ogg",
        foreign_landing_url="https://commons.wikimedia.org/wiki/File:Second_Tone.ogg",
    )
    second = harness.publish_track(second_payload)
    assert first["licence_id"] == "cc-by-4.0" and second["licence_id"] == "cc0-1.0"
    first_id, second_id = first["id"], second["id"]
    first_artist, second_artist = first["artist"]["id"], second["artist"]["id"]

    def titles(query: str) -> list[str]:
        response = harness.client.get(f"/api/v1/tracks{query}")
        assert response.status_code == 200, response.text
        return sorted(item["title"] for item in response.json()["items"])

    assert titles("") == ["Second Tone", "Test Tone"]
    assert titles("?q=second") == ["Second Tone"]
    assert titles("?q=other") == ["Second Tone"]  # matches the artist name
    assert titles("?q=composer") == ["Test Tone"]
    assert titles("?q=tone") == ["Second Tone", "Test Tone"]
    assert titles("?q=missing") == []
    assert titles("?q=%25") == []  # '%' is escaped, not treated as a wildcard
    assert titles("?q=_") == []
    assert titles("?licence=cc0-1.0") == ["Second Tone"]
    assert titles("?licence=cc-by-4.0") == ["Test Tone"]
    assert titles("?licence=cc-by-sa-4.0") == []
    assert titles(f"?artist_id={first_artist}") == ["Test Tone"]
    assert titles(f"?artist_id={second_artist}") == ["Second Tone"]
    assert titles(f"?q=tone&licence=cc0-1.0&artist_id={second_artist}") == ["Second Tone"]

    page_one = harness.client.get("/api/v1/tracks?page=1&page_size=1").json()
    assert page_one["total"] == 2 and page_one["pages"] == 2 and page_one["page_size"] == 1
    assert len(page_one["items"]) == 1
    page_two = harness.client.get("/api/v1/tracks?page=2&page_size=1").json()
    assert len(page_two["items"]) == 1
    assert page_two["items"][0]["id"] != page_one["items"][0]["id"]
    page_three = harness.client.get("/api/v1/tracks?page=3&page_size=1").json()
    assert page_three["items"] == [] and page_three["total"] == 2
    assert {page_one["items"][0]["id"], page_two["items"][0]["id"]} == {first_id, second_id}

    for query in ("?page=0", "?page_size=0", "?page_size=51", "?page=abc"):
        invalid = harness.client.get(f"/api/v1/tracks{query}")
        assert invalid.status_code == 422, query
        assert invalid.json()["code"] == "validation_error"

    # The CC0 track advertises a download; both carry their licence summary.
    second_summary = harness.client.get("/api/v1/tracks?q=second").json()["items"][0]
    assert second_summary["licence"]["id"] == "cc0-1.0"
    assert second_summary["licence"]["attribution_required"] is False
    assert second_summary["download_allowed"] is True
    first_summary = harness.client.get("/api/v1/tracks?q=composer").json()["items"][0]
    assert first_summary["licence"]["id"] == "cc-by-4.0"
    assert first_summary["attribution_text"] == openverse_payload()["attribution"]

    # Artists only include those with published tracks, sorted by name.
    artists = harness.client.get("/api/v1/artists").json()
    assert [item["name"] for item in artists["items"]] == ["Other Artist", "Test Composer"]
    assert [item["track_count"] for item in artists["items"]] == [1, 1]
    assert harness.client.get("/api/v1/artists?q=other").json()["total"] == 1
    other_artist = harness.client.get(f"/api/v1/artists/{second_artist}").json()
    assert other_artist["name"] == "Other Artist"
    assert [track["title"] for track in other_artist["tracks"]] == ["Second Tone"]
    assert [release["title"] for release in other_artist["releases"]] == ["Second Tone"]

    releases = harness.client.get("/api/v1/releases").json()
    assert [item["title"] for item in releases["items"]] == ["Second Tone", "Test Tone"]
    assert harness.client.get("/api/v1/releases?q=test").json()["total"] == 1
    release_detail = harness.client.get("/api/v1/releases?q=second").json()["items"][0]
    assert release_detail["track_count"] == 1
    assert release_detail["artist"]["name"] == "Other Artist"

    # Unknown ids are clean 404s.
    unknown = uuid4()
    for path, code in (
        (f"/api/v1/tracks/{unknown}", "track_not_found"),
        (f"/api/v1/artists/{unknown}", "artist_not_found"),
        (f"/api/v1/releases/{unknown}", "release_not_found"),
        ("/api/v1/licences/not-a-licence", "licence_not_found"),
    ):
        response = harness.client.get(path)
        assert response.status_code == 404, path
        assert response.json()["code"] == code, path


def test_unpublish_and_reject_transitions(harness: Harness) -> None:
    published = harness.publish_track()
    track_id = published["id"]
    artist_id = published["artist"]["id"]
    release_id = published["release"]["id"]

    blocked_reject = harness.client.post(
        f"/api/v1/curator/tracks/{track_id}/reject",
        json={"reason": "Not suitable"},
        headers=harness.auth,
    )
    assert blocked_reject.status_code == 409
    assert "unpublished" in blocked_reject.json()["detail"]

    blocked_approve = harness.approve(track_id)
    assert blocked_approve.status_code == 409
    assert blocked_approve.json()["code"] == "invalid_transition"

    for body in ({}, {"reason": ""}, {"reason": "no"}):
        invalid = harness.client.post(
            f"/api/v1/curator/tracks/{track_id}/unpublish", json=body, headers=harness.auth
        )
        assert invalid.status_code == 422, body

    blank = harness.client.post(
        f"/api/v1/curator/tracks/{track_id}/unpublish",
        json={"reason": "   "},
        headers=harness.auth,
    )
    assert blank.status_code == 422 and blank.json()["code"] == "validation_error"

    unpublished = harness.client.post(
        f"/api/v1/curator/tracks/{track_id}/unpublish",
        json={"reason": "Rights holder asked for a takedown."},
        headers=harness.auth,
    )
    assert unpublished.status_code == 200, unpublished.text
    body = unpublished.json()
    assert body["status"] == "unpublished"
    assert body["status_reason"] == "Rights holder asked for a takedown."
    assert body["audit_events"][-1]["action"] == "unpublished"
    assert body["audit_events"][-1]["actor"] == "test-curator"

    # Everything public and every media endpoint disappears immediately.
    assert harness.client.get("/api/v1/tracks").json()["total"] == 0
    assert harness.client.get("/api/v1/artists").json()["total"] == 0
    assert harness.client.get("/api/v1/releases").json()["total"] == 0
    for path in (
        f"/api/v1/tracks/{track_id}",
        f"/api/v1/artists/{artist_id}",
        f"/api/v1/releases/{release_id}",
        f"/api/v1/media/tracks/{track_id}/hls/master.m3u8",
        f"/api/v1/media/tracks/{track_id}/hls/128k/playlist.m3u8",
        f"/api/v1/media/tracks/{track_id}/waveform.json",
        f"/api/v1/media/tracks/{track_id}/attribution.txt",
        f"/api/v1/tracks/{track_id}/download",
    ):
        response = harness.client.get(path)
        assert response.status_code == 404, path

    # Curators can still inspect the unpublished track and its audit trail.
    curator_view = harness.curator_track(track_id)
    assert curator_view["status"] == "unpublished"
    assert curator_view["artist"]["id"] == artist_id

    again = harness.client.post(
        f"/api/v1/curator/tracks/{track_id}/unpublish",
        json={"reason": "Second takedown"},
        headers=harness.auth,
    )
    assert again.status_code == 409
    assert harness.approve(track_id).status_code == 409
    late_reject = harness.client.post(
        f"/api/v1/curator/tracks/{track_id}/reject",
        json={"reason": "Too late"},
        headers=harness.auth,
    )
    assert late_reject.status_code == 409


def test_reject_track_while_in_review(harness: Harness) -> None:
    imported = harness.import_track()
    track_id = imported["id"]
    assert harness.process()[0].status == "succeeded"

    blank = harness.client.post(
        f"/api/v1/curator/tracks/{track_id}/reject", json={"reason": "   "}, headers=harness.auth
    )
    assert blank.status_code == 422 and blank.json()["code"] == "validation_error"

    rejected = harness.client.post(
        f"/api/v1/curator/tracks/{track_id}/reject",
        json={"reason": "Landing page licence does not match the API metadata."},
        headers=harness.auth,
    )
    assert rejected.status_code == 200, rejected.text
    data = rejected.json()
    assert data["status"] == "rejected"
    assert data["status_reason"] == "Landing page licence does not match the API metadata."
    assert data["audit_events"][-1]["action"] == "rejected"
    assert harness.public_track(track_id).status_code == 404
    assert harness.approve(track_id).status_code == 409
    assert (
        harness.client.post(
            f"/api/v1/curator/tracks/{track_id}/reject",
            json={"reason": "Again"},
            headers=harness.auth,
        ).status_code
        == 409
    )


def test_download_permission_is_rechecked_at_request_time(harness: Harness) -> None:
    published = harness.publish_track()
    track_id = published["id"]

    def tamper(download_allowed: bool, *, forge_digest: bool = False) -> None:
        async def _op(session: Any) -> None:
            evidence = await session.scalar(
                select(LicenceEvidence).where(LicenceEvidence.track_id == UUID(track_id))
            )
            assert evidence is not None
            snapshot = EvidenceSnapshot.model_validate(evidence.evidence_snapshot)
            edited = snapshot.model_copy(update={"download_allowed": download_allowed})
            evidence.evidence_snapshot = edited.model_dump(mode="json")
            evidence.snapshot_sha256 = "0" * 64 if forge_digest else snapshot_digest(edited)
            await session.commit()

        harness.run_db(_op)

    # Evidence that no longer permits downloads → manifest is refused, streaming still works.
    tamper(False)
    detail = harness.public_track(track_id).json()
    assert detail["download_allowed"] is False
    refused = harness.client.get(f"/api/v1/tracks/{track_id}/download")
    assert refused.status_code == 403
    assert refused.json()["code"] == "download_not_permitted"
    assert harness.client.get(f"/api/v1/media/tracks/{track_id}/hls/master.m3u8").status_code == 200
    assert harness.client.get("/api/v1/tracks").json()["items"][0]["download_allowed"] is False

    # Restoring permission re-enables the manifest.
    tamper(True)
    assert harness.public_track(track_id).json()["download_allowed"] is True
    assert harness.client.get(f"/api/v1/tracks/{track_id}/download").status_code == 200

    # A snapshot whose hash no longer matches its contents is treated as unverified.
    tamper(True, forge_digest=True)
    detail = harness.public_track(track_id).json()
    assert detail["download_allowed"] is False
    forged = harness.client.get(f"/api/v1/tracks/{track_id}/download")
    assert forged.status_code == 403
    assert forged.json()["code"] == "download_not_permitted"
