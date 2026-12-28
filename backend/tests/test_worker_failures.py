"""Worker failure handling against real Postgres/Redis/FFmpeg: permanent failures, retries,
stale-job recovery, attempt budgets, skip-after-reject, and the worker-side licence gate.
"""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any

import pytest
from sqlalchemy import text

from app.core.storage import StorageError
from tests.factories import RECORD_ID
from tests.support import QUEUE_KEY, Harness, fixture_bytes, flush_redis, redis_list, redis_lpush


def _original_key(track_id: str) -> str:
    return f"tracks/{track_id}/original/source.wav"


def _job_id(harness: Harness, track_id: str) -> str:
    return str(harness.curator_track(track_id)["jobs"][0]["id"])


def _set_job_state(
    harness: Harness,
    job_id: str,
    *,
    status: str,
    attempts: int,
    started_seconds_ago: int | None,
) -> None:
    async def _op(session: Any) -> None:
        if started_seconds_ago is None:
            await session.execute(
                text(
                    "UPDATE processing_jobs SET status = :status, attempts = :attempts, "
                    "started_at = NULL, finished_at = NULL, error_code = NULL, "
                    "error_message = NULL WHERE id = CAST(:job_id AS uuid)"
                ),
                {"status": status, "attempts": attempts, "job_id": job_id},
            )
        else:
            await session.execute(
                text(
                    "UPDATE processing_jobs SET status = :status, attempts = :attempts, "
                    "started_at = now() - make_interval(secs => :age), finished_at = NULL, "
                    "error_code = NULL, error_message = NULL WHERE id = CAST(:job_id AS uuid)"
                ),
                {
                    "status": status,
                    "attempts": attempts,
                    "age": started_seconds_ago,
                    "job_id": job_id,
                },
            )
        await session.commit()

    harness.run_db(_op)


def test_corrupt_media_fails_permanently_and_retry_creates_a_new_job(harness: Harness) -> None:
    corrupt = fixture_bytes("corrupt-audio.bin")
    imported = harness.import_track(content=corrupt, content_type="audio/wav")
    track_id = imported["id"]
    first_job = _job_id(harness, track_id)

    outcomes = harness.process()
    assert [outcome.status for outcome in outcomes] == ["failed"]

    failed = harness.curator_track(track_id)
    assert failed["status"] == "processing_failed"
    assert failed["status_reason"].startswith("unsupported_media: ")
    assert failed["duration_seconds"] is None
    assert [asset["kind"] for asset in failed["media_assets"]] == ["original"]
    assert harness.storage.keys() == [_original_key(track_id)]

    job = failed["jobs"][0]
    assert job["id"] == first_job
    assert job["status"] == "failed"
    assert job["attempts"] == 1
    assert job["error_code"] == "unsupported_media"
    assert job["error_message"]
    assert job["finished_at"] is not None
    assert [event["action"] for event in failed["audit_events"]] == [
        "imported",
        "processing_failed",
    ]
    failure_event = failed["audit_events"][-1]
    assert failure_event["actor"] == "media-worker"
    assert failure_event["detail"]["error_code"] == "unsupported_media"
    assert failure_event["detail"]["attempts"] == 1
    assert failure_event["detail"]["job_id"] == first_job

    # A failed track is not publishable and media endpoints stay closed.
    assert harness.approve(track_id).status_code == 409
    assert harness.public_track(track_id).status_code == 404
    assert harness.client.get(f"/api/v1/tracks/{track_id}/download").status_code == 404
    assert harness.client.get("/api/v1/tracks").json()["total"] == 0

    # Curator asks for another attempt: a brand-new queued job, track back to processing.
    asyncio.run(flush_redis(harness.settings.redis_url))
    retried = harness.client.post(f"/api/v1/curator/tracks/{track_id}/retry", headers=harness.auth)
    assert retried.status_code == 200, retried.text
    body = retried.json()
    assert body["status"] == "processing"
    assert body["status_reason"] is None
    assert len(body["jobs"]) == 2
    new_job = body["latest_job"]
    assert new_job["id"] != first_job
    assert new_job["status"] == "queued" and new_job["attempts"] == 0
    assert body["jobs"][0]["id"] == first_job and body["jobs"][0]["status"] == "failed"
    assert body["audit_events"][-1]["action"] == "retry_requested"
    assert body["audit_events"][-1]["detail"]["job_id"] == new_job["id"]
    assert asyncio.run(redis_list(harness.settings.redis_url, QUEUE_KEY)) == [new_job["id"]]

    # The same corrupt original fails again on the new job.
    outcomes = harness.process()
    assert [outcome.status for outcome in outcomes] == ["failed"]
    again = harness.curator_track(track_id)
    assert again["status"] == "processing_failed"
    assert again["latest_job"]["id"] == new_job["id"]
    assert again["latest_job"]["status"] == "failed"
    assert again["latest_job"]["attempts"] == 1
    assert again["latest_job"]["error_code"] == "unsupported_media"
    assert again["jobs"][0]["status"] == "failed"

    # Rejecting a track whose processing failed is allowed and final.
    rejected = harness.client.post(
        f"/api/v1/curator/tracks/{track_id}/reject",
        json={"reason": "Unreadable source file; not worth another retry."},
        headers=harness.auth,
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    retry_after_reject = harness.client.post(
        f"/api/v1/curator/tracks/{track_id}/retry", headers=harness.auth
    )
    assert retry_after_reject.status_code == 409
    assert retry_after_reject.json()["code"] == "invalid_transition"


def test_original_checksum_mismatch_fails_permanently(harness: Harness) -> None:
    wav = fixture_bytes("tone-4s.wav")
    imported = harness.import_track(content=wav)
    track_id = imported["id"]
    key = _original_key(track_id)
    assert imported["media_assets"][0]["checksum_sha256"] == hashlib.sha256(wav).hexdigest()

    # Something replaced the stored original after import.
    asyncio.run(
        harness.storage.put_object(key=key, body=b"RIFF" + b"\x00" * 128, content_type="audio/wav")
    )

    outcomes = harness.process()
    assert [outcome.status for outcome in outcomes] == ["failed"]
    failed = harness.curator_track(track_id)
    assert failed["status"] == "processing_failed"
    assert failed["status_reason"].startswith("original_checksum_mismatch: ")
    job = failed["jobs"][0]
    assert job["status"] == "failed" and job["attempts"] == 1
    assert job["error_code"] == "original_checksum_mismatch"
    assert [asset["kind"] for asset in failed["media_assets"]] == ["original"]
    # No derivatives were uploaded for the tampered file.
    assert harness.storage.keys() == [key]
    assert failed["audit_events"][-1]["action"] == "processing_failed"
    assert failed["audit_events"][-1]["detail"]["error_code"] == "original_checksum_mismatch"


def test_transient_storage_failure_requeues_and_db_sweeper_recovers_without_redis(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    imported = harness.import_track()
    track_id = imported["id"]
    job_id = imported["jobs"][0]["id"]
    # Start from an empty notification queue so the re-enqueue below is unambiguous.
    asyncio.run(flush_redis(harness.settings.redis_url))

    async def failing_get(*, key: str) -> bytes:
        raise StorageError(f"simulated outage reading {key}")

    monkeypatch.setattr(harness.storage, "get_object", failing_get)
    outcomes = harness.process(max_jobs=1)
    assert [outcome.status for outcome in outcomes] == ["retry_scheduled"]

    retry = harness.curator_track(track_id)
    assert retry["status"] == "processing"
    assert retry["status_reason"] is None
    job = retry["jobs"][0]
    assert job["id"] == job_id and job["status"] == "queued"
    assert job["attempts"] == 1 and job["max_attempts"] == harness.settings.worker_max_attempts
    assert job["error_code"] == "storage_unavailable"
    assert job["finished_at"] is None
    assert [asset["kind"] for asset in retry["media_assets"]] == ["original"]
    assert retry["audit_events"][-1]["action"] == "processing_retry_scheduled"
    detail = retry["audit_events"][-1]["detail"]
    assert detail["error_code"] == "storage_unavailable"
    assert detail["attempt"] == 1 and detail["job_id"] == job_id
    # The retry was re-enqueued for a waiting worker.
    assert asyncio.run(redis_list(harness.settings.redis_url, QUEUE_KEY)) == [job_id]

    # Storage recovers, but Redis loses every queued notification: the database sweep must
    # still pick the queued job up and finish it on the second attempt.
    monkeypatch.undo()
    asyncio.run(flush_redis(harness.settings.redis_url))
    outcomes = harness.process()
    assert [outcome.status for outcome in outcomes] == ["succeeded"]

    done = harness.curator_track(track_id)
    assert done["status"] == "in_review"
    assert done["status_reason"] is None
    job = done["jobs"][0]
    assert job["status"] == "succeeded" and job["attempts"] == 2
    assert job["error_code"] is None and job["error_message"] is None
    assert [event["action"] for event in done["audit_events"]] == [
        "imported",
        "processing_retry_scheduled",
        "processing_succeeded",
    ]
    assert "hls_master" in {asset["kind"] for asset in done["media_assets"]}


def test_retry_budget_exhaustion_marks_the_track_failed(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    max_attempts = harness.settings.worker_max_attempts
    assert max_attempts >= 2
    imported = harness.import_track()
    track_id = imported["id"]
    job_id = imported["jobs"][0]["id"]

    async def failing_get(*, key: str) -> bytes:
        raise StorageError(f"simulated outage reading {key}")

    monkeypatch.setattr(harness.storage, "get_object", failing_get)
    outcomes = harness.process()
    assert [outcome.status for outcome in outcomes] == ["retry_scheduled"] * (max_attempts - 1) + [
        "failed"
    ]

    failed = harness.curator_track(track_id)
    assert failed["status"] == "processing_failed"
    assert failed["status_reason"].startswith("storage_unavailable: ")
    job = failed["jobs"][0]
    assert job["id"] == job_id and job["status"] == "failed"
    assert job["attempts"] == max_attempts and job["max_attempts"] == max_attempts
    assert job["error_code"] == "storage_unavailable"
    assert job["finished_at"] is not None
    actions = [event["action"] for event in failed["audit_events"]]
    assert actions == ["imported"] + ["processing_retry_scheduled"] * (max_attempts - 1) + [
        "processing_failed"
    ]
    final_detail = failed["audit_events"][-1]["detail"]
    assert final_detail["error_code"] == "storage_unavailable"
    assert final_detail["attempts"] == max_attempts
    assert harness.storage.keys() == [_original_key(track_id)]
    assert harness.approve(track_id).status_code == 409


def test_stale_running_job_is_reclaimed_but_a_fresh_running_job_is_left_alone(
    harness: Harness,
) -> None:
    imported = harness.import_track()
    track_id = imported["id"]
    job_id = imported["jobs"][0]["id"]
    stale_age = harness.settings.worker_stale_job_seconds + 120

    # A worker claimed the job seconds ago and is still alive: do not steal it.
    _set_job_state(harness, job_id, status="running", attempts=1, started_seconds_ago=5)
    assert harness.process() == []
    still_running = harness.curator_track(track_id)
    assert still_running["status"] == "processing"
    assert still_running["jobs"][0]["status"] == "running"
    assert still_running["jobs"][0]["attempts"] == 1

    # The worker died (simulated by moving started_at beyond the stale window): reclaim it and
    # finish the work on the next attempt.
    _set_job_state(harness, job_id, status="running", attempts=1, started_seconds_ago=stale_age)
    outcomes = harness.process()
    assert [outcome.status for outcome in outcomes] == ["succeeded"]

    done = harness.curator_track(track_id)
    assert done["status"] == "in_review"
    job = done["jobs"][0]
    assert job["status"] == "succeeded" and job["attempts"] == 2
    assert [event["action"] for event in done["audit_events"]] == [
        "imported",
        "processing_succeeded",
    ]


def test_stale_job_beyond_attempt_budget_fails_with_worker_interrupted(harness: Harness) -> None:
    imported = harness.import_track()
    track_id = imported["id"]
    job_id = imported["jobs"][0]["id"]
    max_attempts = harness.settings.worker_max_attempts
    stale_age = harness.settings.worker_stale_job_seconds + 120

    # Every allowed attempt was already consumed by workers that stopped mid-job.
    _set_job_state(
        harness,
        job_id,
        status="running",
        attempts=max_attempts,
        started_seconds_ago=stale_age,
    )
    outcomes = harness.process()
    assert [outcome.status for outcome in outcomes] == ["failed"]

    failed = harness.curator_track(track_id)
    assert failed["status"] == "processing_failed"
    assert failed["status_reason"].startswith("worker_interrupted: ")
    job = failed["jobs"][0]
    assert job["status"] == "failed"
    assert job["attempts"] == max_attempts + 1
    assert job["error_code"] == "worker_interrupted"
    assert job["finished_at"] is not None
    assert failed["audit_events"][-1]["action"] == "processing_failed"
    assert failed["audit_events"][-1]["detail"]["error_code"] == "worker_interrupted"
    assert harness.storage.keys() == [_original_key(track_id)]


def test_rejecting_a_track_while_its_job_is_queued_skips_processing(harness: Harness) -> None:
    imported = harness.import_track()
    track_id = imported["id"]
    job_id = imported["jobs"][0]["id"]

    rejected = harness.client.post(
        f"/api/v1/curator/tracks/{track_id}/reject",
        json={"reason": "Duplicate of another recording."},
        headers=harness.auth,
    )
    assert rejected.status_code == 200, rejected.text

    outcomes = harness.process()
    assert [outcome.status for outcome in outcomes] == ["failed"]

    track = harness.curator_track(track_id)
    assert track["status"] == "rejected"
    assert track["status_reason"] == "Duplicate of another recording."
    job = track["jobs"][0]
    assert job["id"] == job_id and job["status"] == "failed"
    assert job["attempts"] == 1
    assert job["error_code"] == "track_not_processing"
    assert "rejected" in job["error_message"]
    assert job["finished_at"] is not None
    # Nothing was transcoded or uploaded; no derivatives exist.
    assert [asset["kind"] for asset in track["media_assets"]] == ["original"]
    assert harness.storage.keys() == [_original_key(track_id)]
    assert [event["action"] for event in track["audit_events"]] == [
        "imported",
        "rejected",
        "processing_skipped",
    ]
    skipped = track["audit_events"][-1]
    assert skipped["actor"] == "media-worker"
    assert skipped["detail"] == {"job_id": job_id, "track_status": "rejected"}
    assert harness.approve(track_id).status_code == 409
    # The rejected track is not retryable either.
    assert (
        harness.client.post(
            f"/api/v1/curator/tracks/{track_id}/retry", headers=harness.auth
        ).status_code
        == 409
    )


def test_worker_rechecks_licence_evidence_before_transcoding(harness: Harness) -> None:
    imported = harness.import_track()
    track_id = imported["id"]

    async def tamper(session: Any) -> None:
        await session.execute(
            text(
                "UPDATE licence_evidence SET snapshot_sha256 = repeat('0', 64) "
                "WHERE track_id = CAST(:track_id AS uuid)"
            ),
            {"track_id": track_id},
        )
        await session.commit()

    harness.run_db(tamper)

    outcomes = harness.process()
    assert [outcome.status for outcome in outcomes] == ["failed"]

    failed = harness.curator_track(track_id)
    assert failed["status"] == "processing_failed"
    assert failed["status_reason"].startswith("licence_gate_failed: ")
    job = failed["jobs"][0]
    assert job["status"] == "failed" and job["attempts"] == 1
    assert job["error_code"] == "licence_gate_failed"
    # The worker recorded a rejected evidence decision explaining the block.
    decisions = [
        (item["decision"], item["reviewer"], item["reasons"]) for item in failed["evidence"]
    ]
    assert any(decision == "passed" for decision, _reviewer, _reasons in decisions)
    rejected = [item for item in decisions if item[0] == "rejected"]
    assert len(rejected) == 1
    assert rejected[0][1] == "media-worker"
    assert rejected[0][2], "A rejected decision must explain why the gate blocked the track"
    assert [asset["kind"] for asset in failed["media_assets"]] == ["original"]
    assert harness.storage.keys() == [_original_key(track_id)]
    assert failed["audit_events"][-1]["action"] == "processing_failed"
    assert failed["audit_events"][-1]["detail"]["error_code"] == "licence_gate_failed"
    # Still nothing public, and approval is impossible from processing_failed.
    assert harness.public_track(track_id).status_code == 404
    assert harness.approve(track_id).status_code == 409


def test_run_forever_drains_enqueued_jobs_when_redis_notifies(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The long-running loop consumes a queue notification once, then exits cleanly."""
    imported = harness.import_track()
    track_id = imported["id"]
    job_id = imported["jobs"][0]["id"]
    asyncio.run(flush_redis(harness.settings.redis_url))
    asyncio.run(redis_lpush(harness.settings.redis_url, QUEUE_KEY, job_id))

    class _Stop(BaseException):
        pass

    async def _run() -> None:
        from app.worker.runner import Worker

        runtime = harness.worker_runtime()
        try:
            worker = Worker(runtime)

            async def stop_after_first_notification() -> list[Any]:
                raise _Stop

            monkeypatch.setattr(worker, "sweep_once", stop_after_first_notification)
            try:
                await worker.run_forever()
            except _Stop:
                pass
        finally:
            await runtime.aclose()

    asyncio.run(_run())

    # The job was picked up from the Redis notification (before any database sweep ran).
    track = harness.curator_track(track_id)
    assert track["status"] == "in_review"
    job = track["jobs"][0]
    assert job["status"] == "succeeded" and job["attempts"] == 1
    assert harness.fetcher.calls[0][0].endswith("Test_Tone.ogg")
    assert RECORD_ID in harness.adapter.fetch_calls
