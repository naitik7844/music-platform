"""Background media worker.

Claims jobs in PostgreSQL (so Redis at-least-once delivery cannot double-process a job), reads
the original from object storage, runs the sandboxed FFmpeg pipeline, uploads derivatives, and
updates media assets and track status. Unexpected conditions fail with a stable error code;
storage failures are retried up to the job's attempt budget.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import shutil
import tempfile
import time
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalogue import queue
from app.catalogue.service import (
    build_rejected_evidence,
    evidence_decision,
    latest_passed_evidence,
    load_curator_track,
)
from app.catalogue.sources import APPROVED_SOURCES, get_upstream
from app.core.runtime import Runtime
from app.core.storage import StorageError
from app.models.base import utcnow
from app.models.catalogue import (
    CuratorAuditEvent,
    JobStatus,
    MediaAsset,
    MediaAssetKind,
    MediaAssetStatus,
    ProcessingJob,
    Track,
    TrackStatus,
)
from app.worker.pipeline import (
    DOWNLOAD_BITRATE_KBPS,
    HLS_SEGMENT_SECONDS,
    RENDITIONS,
    WAVEFORM_SAMPLE_RATE,
    MediaProcessingError,
    ProcessedMedia,
    TrackMetadata,
    process_media,
)
from app.worker.sandbox import SandboxError, SandboxPolicyError, ensure_sandbox_policy

logger = logging.getLogger(__name__)
WORKER_ACTOR = "media-worker"
SWEEP_BATCH_SIZE = 20
MAX_ERROR_MESSAGE_CHARS = 1000


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    job_id: UUID
    track_id: UUID
    attempts: int
    max_attempts: int


@dataclass(frozen=True, slots=True)
class JobOutcome:
    job_id: UUID
    status: str


async def _upsert_asset(
    session: AsyncSession,
    track_id: UUID,
    kind: MediaAssetKind,
    *,
    storage_key: str,
    content_type: str,
    byte_size: int,
    checksum_sha256: str,
    metadata: dict[str, Any],
) -> None:
    asset = await session.scalar(
        select(MediaAsset).where(MediaAsset.track_id == track_id, MediaAsset.kind == kind.value)
    )
    if asset is None:
        asset = MediaAsset(track_id=track_id, kind=kind.value)
        session.add(asset)
    asset.status = MediaAssetStatus.READY.value
    asset.storage_key = storage_key
    asset.content_type = content_type
    asset.byte_size = byte_size
    asset.checksum_sha256 = checksum_sha256
    asset.asset_metadata = metadata


class Worker:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime
        self.settings = runtime.settings
        # Fail fast at startup when production lacks a network-isolating sandbox prefix.
        ensure_sandbox_policy(self.settings)

    # ------------------------------------------------------------------ queue loops

    async def _sweepable_job_ids(self) -> list[UUID]:
        stale_before = utcnow() - timedelta(seconds=self.settings.worker_stale_job_seconds)
        stmt = (
            select(ProcessingJob.id)
            .where(
                or_(
                    ProcessingJob.status == JobStatus.QUEUED.value,
                    and_(
                        ProcessingJob.status == JobStatus.RUNNING.value,
                        ProcessingJob.started_at.is_not(None),
                        ProcessingJob.started_at < stale_before,
                    ),
                )
            )
            .order_by(ProcessingJob.created_at, ProcessingJob.id)
            .limit(SWEEP_BATCH_SIZE)
        )
        async with self.runtime.db.session_factory() as session:
            return list((await session.scalars(stmt)).all())

    async def sweep_once(self) -> list[JobOutcome]:
        outcomes: list[JobOutcome] = []
        for job_id in await self._sweepable_job_ids():
            outcome = await self.process_job(job_id)
            if outcome is not None:
                outcomes.append(outcome)
        return outcomes

    async def run_until_idle(self, *, max_jobs: int | None = None) -> list[JobOutcome]:
        """Process every queued (or stale) job, including retries, then return."""
        outcomes: list[JobOutcome] = []
        while max_jobs is None or len(outcomes) < max_jobs:
            job_ids = await self._sweepable_job_ids()
            if not job_ids:
                break
            progressed = False
            for job_id in job_ids:
                if max_jobs is not None and len(outcomes) >= max_jobs:
                    break
                outcome = await self.process_job(job_id)
                if outcome is not None:
                    outcomes.append(outcome)
                    progressed = True
            if not progressed:
                break
        return outcomes

    async def run_forever(self) -> None:
        logger.info(
            "Media worker started",
            extra={
                "extra_fields": {
                    "queue": self.settings.worker_queue_name,
                    "max_attempts": self.settings.worker_max_attempts,
                    "ffmpeg": self.settings.ffmpeg_binary,
                    "sandboxed": bool(self.settings.ffmpeg_sandbox_prefix.strip()),
                }
            },
        )
        while True:
            job_id = await queue.dequeue_job(
                self.runtime.redis,
                self.settings.worker_queue_name,
                block_seconds=self.settings.worker_poll_timeout_seconds,
            )
            processed = 0
            if job_id is not None:
                outcome = await self.process_job(job_id)
                if outcome is not None:
                    processed += 1
                    self._log_outcome(outcome)
            swept = await self.sweep_once()
            for outcome in swept:
                processed += 1
                self._log_outcome(outcome)
            if job_id is None and processed == 0:
                # BLPOP waits when Redis is healthy; when Redis is down this avoids a hot loop
                # while the database sweep keeps draining queued work.
                await asyncio.sleep(min(1.0, float(self.settings.worker_poll_timeout_seconds)))

    def _log_outcome(self, outcome: JobOutcome) -> None:
        log = logger.info if outcome.status in {"succeeded", "retry_scheduled"} else logger.warning
        log(
            "Media job finished",
            extra={"extra_fields": {"job_id": str(outcome.job_id), "outcome": outcome.status}},
        )

    # ------------------------------------------------------------------ job execution

    async def _claim_job(self, job_id: UUID) -> ClaimedJob | None:
        now = utcnow()
        stale_before = now - timedelta(seconds=self.settings.worker_stale_job_seconds)
        stmt = (
            update(ProcessingJob)
            .where(
                ProcessingJob.id == job_id,
                or_(
                    ProcessingJob.status == JobStatus.QUEUED.value,
                    and_(
                        ProcessingJob.status == JobStatus.RUNNING.value,
                        ProcessingJob.started_at.is_not(None),
                        ProcessingJob.started_at < stale_before,
                    ),
                ),
            )
            .values(
                status=JobStatus.RUNNING.value,
                attempts=ProcessingJob.attempts + 1,
                started_at=now,
                finished_at=None,
                error_code=None,
                error_message=None,
                updated_at=now,
            )
            .returning(ProcessingJob.track_id, ProcessingJob.attempts, ProcessingJob.max_attempts)
        )
        async with self.runtime.db.session_factory() as session:
            async with session.begin():
                row = (await session.execute(stmt)).first()
        if row is None:
            return None
        return ClaimedJob(
            job_id=job_id,
            track_id=row.track_id,
            attempts=row.attempts,
            max_attempts=row.max_attempts,
        )

    async def process_job(self, job_id: UUID) -> JobOutcome | None:
        claimed = await self._claim_job(job_id)
        if claimed is None:
            return None
        started = time.monotonic()
        try:
            status = await self._execute(claimed)
        except Exception:
            logger.exception(
                "Unexpected worker error",
                extra={"extra_fields": {"job_id": str(job_id), "track_id": str(claimed.track_id)}},
            )
            try:
                async with self.runtime.db.session_factory() as session:
                    status = await self._record_failure(
                        session,
                        claimed,
                        code="worker_error",
                        message="The worker hit an unexpected error while processing this job.",
                        permanent=False,
                    )
            except Exception:
                logger.exception(
                    "Could not record worker failure; the job will be reclaimed when stale",
                    extra={"extra_fields": {"job_id": str(job_id)}},
                )
                return None
        logger.info(
            "Processed media job",
            extra={
                "extra_fields": {
                    "job_id": str(job_id),
                    "track_id": str(claimed.track_id),
                    "outcome": status,
                    "attempt": claimed.attempts,
                    "seconds": round(time.monotonic() - started, 3),
                }
            },
        )
        return JobOutcome(job_id=job_id, status=status)

    async def _execute(self, claimed: ClaimedJob) -> str:
        if claimed.attempts > claimed.max_attempts:
            async with self.runtime.db.session_factory() as session:
                return await self._record_failure(
                    session,
                    claimed,
                    code="worker_interrupted",
                    message=(
                        "A previous worker stopped before finishing this job and the attempt "
                        "budget is exhausted."
                    ),
                    permanent=True,
                )

        # 1. Re-run the licence gate against stored evidence before touching media.
        async with self.runtime.db.session_factory() as session:
            track = await load_curator_track(session, claimed.track_id)
            if track is None:
                return await self._record_failure(
                    session,
                    claimed,
                    code="track_missing",
                    message="The track for this job no longer exists.",
                    permanent=True,
                )
            if track.status not in (TrackStatus.PROCESSING.value, TrackStatus.IN_REVIEW.value):
                # A curator rejected (or otherwise moved) the track while the job was queued:
                # close the job without transcoding anything.
                job = await session.get(ProcessingJob, claimed.job_id)
                if job is None:
                    return "skipped"
                job.status = JobStatus.FAILED.value
                job.error_code = "track_not_processing"
                job.error_message = f"Track is '{track.status}'; media processing was skipped."
                job.finished_at = utcnow()
                session.add(
                    CuratorAuditEvent(
                        track_id=track.id,
                        action="processing_skipped",
                        actor=WORKER_ACTOR,
                        detail={"job_id": str(job.id), "track_status": track.status},
                    )
                )
                await session.commit()
                return "failed"
            evidence = latest_passed_evidence(track)
            if evidence is None:
                return await self._record_failure(
                    session,
                    claimed,
                    code="licence_gate_failed",
                    message="No passing licence evidence decision exists for this track.",
                    permanent=True,
                )
            snapshot, _decision, reasons = evidence_decision(evidence)
            if reasons or snapshot is None:
                if snapshot is not None:
                    session.add(
                        build_rejected_evidence(
                            track_id=track.id,
                            licence_id=track.licence_id,
                            snapshot=snapshot,
                            snapshot_sha256=evidence.snapshot_sha256,
                            reasons=reasons or ["Stored licence evidence could not be verified."],
                            actor=WORKER_ACTOR,
                            decided_at=utcnow(),
                            notes="Blocked by the licence gate in the media worker.",
                        )
                    )
                return await self._record_failure(
                    session,
                    claimed,
                    code="licence_gate_failed",
                    message=" ".join(reasons) if reasons else "Stored evidence is malformed.",
                    permanent=True,
                )
            original = next(
                (
                    asset
                    for asset in track.media_assets
                    if asset.kind == MediaAssetKind.ORIGINAL.value
                    and asset.status == MediaAssetStatus.READY.value
                ),
                None,
            )
            if original is None or not original.checksum_sha256:
                return await self._record_failure(
                    session,
                    claimed,
                    code="original_missing",
                    message="The original media asset is missing or has no checksum.",
                    permanent=True,
                )
            original_key = original.storage_key
            expected_sha256 = original.checksum_sha256
            source_record = track.source_record
            source_slug = (
                source_record.source.slug
                if source_record and source_record.source
                else snapshot.source
            )
            source_name = (
                source_record.source.name if source_record and source_record.source else "Openverse"
            )
            upstream = get_upstream(snapshot.upstream_provider)
            source_policy = APPROVED_SOURCES.get(source_slug)
            meta = TrackMetadata(
                track_id=str(track.id),
                title=track.title,
                artist=track.artist.name,
                album=track.release.title,
                creator=evidence.creator_name,
                creator_url=evidence.creator_url,
                licence_name=track.licence.name,
                licence_url=track.licence.url,
                attribution_text=evidence.attribution_text,
                source_name=source_name,
                source_url=evidence.source_url,
                upstream_provider_name=(
                    upstream.display_name if upstream is not None else snapshot.upstream_provider
                ),
                attribution_notice=(
                    source_policy.attribution_notice if source_policy is not None else ""
                ),
                snapshot_sha256=evidence.snapshot_sha256,
                retrieved_at=evidence.retrieved_at.isoformat(),
            )

        # 2. Read the original from object storage and verify its checksum.
        try:
            original_bytes = await self.runtime.storage.get_object(key=original_key)
        except StorageError:
            async with self.runtime.db.session_factory() as session:
                return await self._record_failure(
                    session,
                    claimed,
                    code="storage_unavailable",
                    message="The original audio could not be read from object storage.",
                    permanent=False,
                )
        if hashlib.sha256(original_bytes).hexdigest() != expected_sha256:
            async with self.runtime.db.session_factory() as session:
                return await self._record_failure(
                    session,
                    claimed,
                    code="original_checksum_mismatch",
                    message="The stored original does not match the checksum reviewed at import.",
                    permanent=True,
                )

        # 3. Run FFmpeg in the per-job sandbox directory and upload the derivatives.
        workdir = Path(tempfile.mkdtemp(prefix="mp-worker-"))
        try:
            (workdir / "input").mkdir(parents=True, exist_ok=True)
            (workdir / "tmp").mkdir(parents=True, exist_ok=True)
            (workdir / "home").mkdir(parents=True, exist_ok=True)
            input_path = workdir / "input" / Path(original_key).name
            input_path.write_bytes(original_bytes)
            try:
                processed = await process_media(self.settings, workdir, input_path, meta)
                await self._upload_derivatives(claimed.track_id, processed)
            except MediaProcessingError as exc:
                async with self.runtime.db.session_factory() as session:
                    return await self._record_failure(
                        session, claimed, code=exc.code, message=exc.message, permanent=True
                    )
            except SandboxError as exc:
                async with self.runtime.db.session_factory() as session:
                    return await self._record_failure(
                        session, claimed, code=exc.code, message=exc.message, permanent=True
                    )
            except StorageError:
                async with self.runtime.db.session_factory() as session:
                    return await self._record_failure(
                        session,
                        claimed,
                        code="storage_unavailable",
                        message="Processed media could not be uploaded to object storage.",
                        permanent=False,
                    )
            except OSError:
                async with self.runtime.db.session_factory() as session:
                    return await self._record_failure(
                        session,
                        claimed,
                        code="worker_io_error",
                        message="The worker could not read or write its temporary files.",
                        permanent=False,
                    )
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

        # 4. Record success: assets, in_review status, job completion, audit event.
        async with self.runtime.db.session_factory() as session:
            track = await load_curator_track(session, claimed.track_id)
            job = await session.get(ProcessingJob, claimed.job_id)
            if track is None or job is None:
                return "skipped"
            now = utcnow()
            await self._store_assets(session, claimed.track_id, processed)
            track.duration_seconds = round(processed.duration_seconds, 3)
            if track.status == TrackStatus.PROCESSING.value:
                track.status = TrackStatus.IN_REVIEW.value
                track.status_reason = None
            job.status = JobStatus.SUCCEEDED.value
            job.error_code = None
            job.error_message = None
            job.finished_at = now
            session.add(
                CuratorAuditEvent(
                    track_id=track.id,
                    action="processing_succeeded",
                    actor=WORKER_ACTOR,
                    detail={
                        "job_id": str(job.id),
                        "attempts": job.attempts,
                        "duration_seconds": round(processed.duration_seconds, 3),
                        "hls_renditions": [rendition.name for rendition in RENDITIONS],
                        "hls_files": len(processed.hls_files),
                    },
                )
            )
            await session.commit()
        return "succeeded"

    async def _upload_derivatives(self, track_id: UUID, processed: ProcessedMedia) -> None:
        files = [
            *processed.hls_files,
            processed.waveform_file,
            processed.download_file,
            processed.sidecar_file,
        ]
        for item in files:
            await self.runtime.storage.put_object(
                key=f"tracks/{track_id}/{item.relpath}",
                body=item.data,
                content_type=item.content_type,
            )

    async def _store_assets(
        self, session: AsyncSession, track_id: UUID, processed: ProcessedMedia
    ) -> None:
        master = next(item for item in processed.hls_files if item.relpath == "hls/master.m3u8")
        hls_metadata: dict[str, Any] = {
            "renditions": [
                {
                    "name": rendition.name,
                    "bitrate_kbps": rendition.bitrate_kbps,
                    "bandwidth_bps": rendition.bandwidth_bps,
                    "playlist": rendition.playlist,
                }
                for rendition in RENDITIONS
            ],
            "files": [
                {
                    "path": item.relpath.removeprefix("hls/"),
                    "byte_size": item.byte_size,
                    "sha256": item.sha256,
                }
                for item in processed.hls_files
            ],
            "segment_seconds": HLS_SEGMENT_SECONDS,
            "codec": "aac-lc",
            "independent_segments": True,
        }
        await _upsert_asset(
            session,
            track_id,
            MediaAssetKind.HLS_MASTER,
            storage_key=f"tracks/{track_id}/hls/master.m3u8",
            content_type=master.content_type,
            byte_size=master.byte_size,
            checksum_sha256=master.sha256,
            metadata=hls_metadata,
        )
        waveform = processed.waveform_file
        await _upsert_asset(
            session,
            track_id,
            MediaAssetKind.WAVEFORM,
            storage_key=f"tracks/{track_id}/waveform.json",
            content_type=waveform.content_type,
            byte_size=waveform.byte_size,
            checksum_sha256=waveform.sha256,
            metadata={
                "buckets": processed.waveform["buckets"],
                "sample_rate": WAVEFORM_SAMPLE_RATE,
                "duration_seconds": processed.waveform["duration_seconds"],
            },
        )
        download = processed.download_file
        await _upsert_asset(
            session,
            track_id,
            MediaAssetKind.DOWNLOAD,
            storage_key=f"tracks/{track_id}/download.m4a",
            content_type=download.content_type,
            byte_size=download.byte_size,
            checksum_sha256=download.sha256,
            metadata={
                "container": "m4a",
                "codec": "aac-lc",
                "bitrate_kbps": DOWNLOAD_BITRATE_KBPS,
                "duration_seconds": round(processed.duration_seconds, 3),
            },
        )
        sidecar = processed.sidecar_file
        await _upsert_asset(
            session,
            track_id,
            MediaAssetKind.ATTRIBUTION_SIDECAR,
            storage_key=f"tracks/{track_id}/ATTRIBUTION.txt",
            content_type=sidecar.content_type,
            byte_size=sidecar.byte_size,
            checksum_sha256=sidecar.sha256,
            metadata={"includes": ["attribution", "licence", "source", "changes"]},
        )

    async def _record_failure(
        self,
        session: AsyncSession,
        claimed: ClaimedJob,
        *,
        code: str,
        message: str,
        permanent: bool,
    ) -> str:
        now = utcnow()
        cleaned = message[:MAX_ERROR_MESSAGE_CHARS] or code
        job = await session.get(ProcessingJob, claimed.job_id)
        track = await session.get(Track, claimed.track_id)
        if job is None:
            return "skipped"
        retryable = (
            not permanent
            and job.attempts < job.max_attempts
            and (track is None or track.status == TrackStatus.PROCESSING.value)
        )
        if retryable:
            job.status = JobStatus.QUEUED.value
            job.error_code = code
            job.error_message = cleaned
            job.finished_at = None
            session.add(
                CuratorAuditEvent(
                    track_id=claimed.track_id,
                    action="processing_retry_scheduled",
                    actor=WORKER_ACTOR,
                    detail={
                        "job_id": str(job.id),
                        "attempt": job.attempts,
                        "max_attempts": job.max_attempts,
                        "error_code": code,
                        "error_message": cleaned,
                    },
                )
            )
            await session.commit()
            await queue.enqueue_job(self.runtime.redis, self.settings.worker_queue_name, job.id)
            return "retry_scheduled"

        job.status = JobStatus.FAILED.value
        job.error_code = code
        job.error_message = cleaned
        job.finished_at = now
        if track is not None and track.status == TrackStatus.PROCESSING.value:
            track.status = TrackStatus.PROCESSING_FAILED.value
            track.status_reason = f"{code}: {cleaned}"[:MAX_ERROR_MESSAGE_CHARS]
        session.add(
            CuratorAuditEvent(
                track_id=claimed.track_id,
                action="processing_failed",
                actor=WORKER_ACTOR,
                detail={
                    "job_id": str(job.id),
                    "attempts": job.attempts,
                    "max_attempts": job.max_attempts,
                    "error_code": code,
                    "error_message": cleaned,
                },
            )
        )
        await session.commit()
        return "failed"


__all__ = ["JobOutcome", "SandboxPolicyError", "Worker"]
