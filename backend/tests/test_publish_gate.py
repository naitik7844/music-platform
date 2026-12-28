"""Database-level publish gate: the trigger must refuse `published` tracks without approved
passing evidence for the same licence and all four ready derivatives, even if application code
is bypassed with raw SQL.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text

from tests.factories import openverse_payload
from tests.support import Harness, attempt_direct_publish, attempt_sql

GATE_PREFIX = "publish gate:"
EVIDENCE_REASON = "curator-approved passing licence evidence decision"
ASSET_REASON = "ready media assets are required"
REQUIRED_KINDS = ("attribution_sidecar", "download", "hls_master", "waveform")


def _track_params(track_id: str) -> dict[str, object]:
    return {"track_id": track_id}


async def _approve_evidence(session: Any, track_id: str) -> None:
    await session.execute(
        text(
            "UPDATE licence_evidence SET approved_at = now(), approved_by = 'gate-test' "
            "WHERE track_id = CAST(:track_id AS uuid)"
        ),
        _track_params(track_id),
    )


async def _add_ready_assets(session: Any, track_id: str, kinds: tuple[str, ...]) -> None:
    for kind in kinds:
        await session.execute(
            text(
                "INSERT INTO media_assets (id, track_id, kind, status, storage_key, "
                "content_type, byte_size, checksum_sha256, metadata, created_at, updated_at) "
                "VALUES (gen_random_uuid(), CAST(:track_id AS uuid), :kind, 'ready', :key, "
                "'application/octet-stream', 1, repeat('a', 64), '{}'::jsonb, now(), now()) "
                "ON CONFLICT (track_id, kind) DO UPDATE SET status = 'ready'"
            ),
            {
                "track_id": track_id,
                "kind": kind,
                "key": f"tracks/{track_id}/{kind}",
            },
        )


async def _install_full_prerequisites(session: Any, track_id: str) -> None:
    await _approve_evidence(session, track_id)
    await _add_ready_assets(session, track_id, REQUIRED_KINDS)


async def _track_status(session: Any, track_id: str) -> tuple[str, Any]:
    row = (
        await session.execute(
            text("SELECT status, published_at FROM tracks WHERE id = CAST(:track_id AS uuid)"),
            _track_params(track_id),
        )
    ).one()
    return str(row[0]), row[1]


def _import_processing_track(harness: Harness) -> str:
    imported = harness.import_track(openverse_payload())
    return str(imported["id"])


def test_trigger_blocks_publish_until_evidence_is_approved_and_assets_are_ready(
    harness: Harness,
) -> None:
    track_id = _import_processing_track(harness)

    async def _run(session: Any) -> None:
        # Non-published statuses are never blocked by the trigger.
        rejected = await attempt_sql(
            session,
            "UPDATE tracks SET status = 'rejected' WHERE id = CAST(:track_id AS uuid)",
            _track_params(track_id),
        )
        assert rejected is None

        # Freshly imported track: passing evidence exists but is not curator-approved, and no
        # derivative assets exist yet.
        before = await attempt_direct_publish(session, track_id)
        assert before is not None and GATE_PREFIX in before
        assert EVIDENCE_REASON in before
        assert ASSET_REASON in before
        assert "attribution_sidecar, download, hls_master, waveform" in before
        status, published_at = await _track_status(session, track_id)
        assert status == "rejected" and published_at is None

        # Approving evidence alone is not enough; approving without assets still fails.
        await _approve_evidence(session, track_id)
        without_assets = await attempt_direct_publish(session, track_id)
        assert without_assets is not None and ASSET_REASON in without_assets
        assert EVIDENCE_REASON not in without_assets

        # Adding the four derivative kinds makes the publish succeed (control path).
        await _add_ready_assets(session, track_id, REQUIRED_KINDS)
        # published_at is still mandatory.
        no_time = await attempt_direct_publish(session, track_id, with_published_at=False)
        assert no_time is not None and "publish gate: published_at is required" in no_time

        assert await attempt_direct_publish(session, track_id) is None
        status, published_at = await _track_status(session, track_id)
        assert status == "published" and published_at is not None

    harness.run_db(_run)

    # Nothing was committed by the test transaction: the API still sees the processing track.
    assert harness.curator_track(track_id)["status"] == "processing"


@pytest.mark.parametrize(
    ("tamper_sql", "expected"),
    [
        (
            "UPDATE licence_evidence SET approved_at = NULL "
            "WHERE track_id = CAST(:track_id AS uuid)",
            EVIDENCE_REASON,
        ),
        (
            "UPDATE licence_evidence SET approved_by = NULL "
            "WHERE track_id = CAST(:track_id AS uuid)",
            EVIDENCE_REASON,
        ),
        (
            "UPDATE licence_evidence SET approved_by = '   ' "
            "WHERE track_id = CAST(:track_id AS uuid)",
            EVIDENCE_REASON,
        ),
        (
            "UPDATE licence_evidence SET decision = 'rejected' "
            "WHERE track_id = CAST(:track_id AS uuid)",
            EVIDENCE_REASON,
        ),
        (
            "UPDATE licence_evidence SET snapshot_sha256 = 'not-a-sha' "
            "WHERE track_id = CAST(:track_id AS uuid)",
            EVIDENCE_REASON,
        ),
        (
            "UPDATE licence_evidence SET licence_id = 'cc0-1.0' "
            "WHERE track_id = CAST(:track_id AS uuid)",
            EVIDENCE_REASON,
        ),
        (
            "UPDATE licence_evidence SET evidence_snapshot = jsonb_set("
            "evidence_snapshot, '{mapped_licence_id}', '\"cc0-1.0\"') "
            "WHERE track_id = CAST(:track_id AS uuid)",
            EVIDENCE_REASON,
        ),
        (
            "UPDATE licence_evidence SET evidence_snapshot = jsonb_set("
            "evidence_snapshot, '{gate_version}', '\"licence-gate/0\"') "
            "WHERE track_id = CAST(:track_id AS uuid)",
            EVIDENCE_REASON,
        ),
        (
            "UPDATE licence_evidence SET evidence_snapshot = jsonb_set("
            "evidence_snapshot, '{attribution_text}', '\"   \"') "
            "WHERE track_id = CAST(:track_id AS uuid)",
            EVIDENCE_REASON,
        ),
        (
            "UPDATE licence_evidence SET evidence_snapshot = evidence_snapshot - 'landing_url' "
            "WHERE track_id = CAST(:track_id AS uuid)",
            EVIDENCE_REASON,
        ),
        (
            "UPDATE licence_evidence SET evidence_snapshot = evidence_snapshot - 'download_url' "
            "WHERE track_id = CAST(:track_id AS uuid)",
            EVIDENCE_REASON,
        ),
        (
            "UPDATE licence_evidence SET evidence_snapshot = evidence_snapshot "
            "- 'upstream_licence_url' WHERE track_id = CAST(:track_id AS uuid)",
            EVIDENCE_REASON,
        ),
    ],
)
def test_trigger_requires_approved_passing_evidence_for_the_same_licence(
    harness: Harness, tamper_sql: str, expected: str
) -> None:
    track_id = _import_processing_track(harness)

    async def _run(session: Any) -> None:
        await _install_full_prerequisites(session, track_id)
        # Control: with untouched evidence, publishing succeeds inside the savepoint.
        assert await attempt_direct_publish(session, track_id) is None

        # Move the row back out of published (allowed without gate checks), tamper, and retry.
        await session.execute(
            text(
                "UPDATE tracks SET status = 'processing', published_at = NULL "
                "WHERE id = CAST(:track_id AS uuid)"
            ),
            _track_params(track_id),
        )
        await session.execute(text(tamper_sql), _track_params(track_id))
        error = await attempt_direct_publish(session, track_id)
        assert error is not None and GATE_PREFIX in error, error
        assert expected in error, error
        status, published_at = await _track_status(session, track_id)
        assert status == "processing" and published_at is None

    harness.run_db(_run)


@pytest.mark.parametrize("missing_kind", REQUIRED_KINDS)
def test_trigger_requires_every_ready_derivative_asset(harness: Harness, missing_kind: str) -> None:
    track_id = _import_processing_track(harness)

    async def _run(session: Any) -> None:
        await _install_full_prerequisites(session, track_id)
        await session.execute(
            text(
                "DELETE FROM media_assets WHERE track_id = CAST(:track_id AS uuid) AND kind = :kind"
            ),
            {"track_id": track_id, "kind": missing_kind},
        )
        missing = await attempt_direct_publish(session, track_id)
        assert missing is not None and ASSET_REASON in missing, missing
        assert missing_kind in missing

        # A pending/failed asset does not count as ready either.
        await _add_ready_assets(session, track_id, (missing_kind,))
        await session.execute(
            text(
                "UPDATE media_assets SET status = 'failed' "
                "WHERE track_id = CAST(:track_id AS uuid) AND kind = :kind"
            ),
            {"track_id": track_id, "kind": missing_kind},
        )
        not_ready = await attempt_direct_publish(session, track_id)
        assert not_ready is not None and ASSET_REASON in not_ready, not_ready
        assert missing_kind in not_ready

        # The original asset is not a substitute for a derivative.
        await _add_ready_assets(session, track_id, ("original",))
        still_missing = await attempt_direct_publish(session, track_id)
        assert still_missing is not None and missing_kind in still_missing

        # Restoring the asset as ready unblocks the publish.
        await _add_ready_assets(session, track_id, (missing_kind,))
        assert await attempt_direct_publish(session, track_id) is None

    harness.run_db(_run)


def test_trigger_refuses_licence_without_streaming_permission(harness: Harness) -> None:
    track_id = _import_processing_track(harness)

    async def _run(session: Any) -> None:
        await session.execute(
            text(
                "INSERT INTO licences (id, name, url, spdx_id, version, allows_streaming, "
                "allows_download, attribution_required, share_alike, summary, created_at, "
                "updated_at) VALUES ('test-no-stream', 'No Streaming Licence', "
                "'https://example.invalid/licence', NULL, '1.0', false, true, false, false, "
                "'Test only', now(), now())"
            )
        )
        await _install_full_prerequisites(session, track_id)
        await session.execute(
            text(
                "UPDATE tracks SET licence_id = 'test-no-stream' WHERE id = CAST(:track_id AS uuid)"
            ),
            _track_params(track_id),
        )
        await session.execute(
            text(
                "UPDATE licence_evidence SET licence_id = 'test-no-stream', evidence_snapshot = "
                "jsonb_set(evidence_snapshot, '{mapped_licence_id}', '\"test-no-stream\"') "
                "WHERE track_id = CAST(:track_id AS uuid)"
            ),
            _track_params(track_id),
        )
        error = await attempt_direct_publish(session, track_id)
        assert error is not None and GATE_PREFIX in error, error
        assert "does not allow streaming" in error
        status, _ = await _track_status(session, track_id)
        assert status == "processing"

    harness.run_db(_run)


def test_trigger_also_blocks_inserting_a_track_directly_as_published(harness: Harness) -> None:
    track_id = _import_processing_track(harness)

    async def _run(session: Any) -> None:
        # Even with every prerequisite in place for the source track, a brand-new track row
        # inserted as `published` has no evidence of its own and must be refused.
        await _install_full_prerequisites(session, track_id)
        error = await attempt_sql(
            session,
            "INSERT INTO tracks (id, slug, title, artist_id, release_id, licence_id, "
            "attribution_text, status, published_at, created_at, updated_at) "
            "SELECT gen_random_uuid(), 'sneaky-published', title, artist_id, release_id, "
            "licence_id, attribution_text, 'published', now(), now(), now() "
            "FROM tracks WHERE id = CAST(:track_id AS uuid)",
            _track_params(track_id),
        )
        assert error is not None and GATE_PREFIX in error, error
        assert EVIDENCE_REASON in error and ASSET_REASON in error

    harness.run_db(_run)
