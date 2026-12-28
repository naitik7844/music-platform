"""Curation use cases: search, import, review, approve, reject, unpublish, retry.

Every path that can make a track public re-runs the pure licence gate against the stored
evidence snapshot and writes a licence decision, so the same rules protect the API, the worker
and the database trigger.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from math import ceil
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.catalogue import queue
from app.catalogue.evidence import (
    GATE_VERSION,
    EvidenceDraft,
    EvidenceSnapshot,
    LicenceDecision,
    build_evidence,
    evaluate_gate,
    snapshot_payload,
)
from app.catalogue.licences import get_licence
from app.catalogue.media_fetch import FetchResult, MediaFetcher, MediaFetchError
from app.catalogue.provider import (
    CuratorSourceAdapter,
    ProviderAudio,
    ProviderError,
    ProviderProtocolError,
    ProviderRateLimited,
    ProviderRecordNotFound,
    ProviderUnavailable,
)
from app.catalogue.slugs import slugify, unique_slug
from app.catalogue.sources import (
    APPROVED_SOURCES,
    APPROVED_UPSTREAMS,
    SourcePolicy,
    get_source,
    get_upstream,
)
from app.core.errors import AppError
from app.core.runtime import Runtime
from app.core.storage import StorageError
from app.models.base import utcnow
from app.models.catalogue import (
    TRACK_STATUSES,
    Artist,
    CuratorAuditEvent,
    EvidenceDecision,
    JobStatus,
    Licence,
    LicenceEvidence,
    MediaAsset,
    MediaAssetKind,
    MediaAssetStatus,
    ProcessingJob,
    Release,
    Source,
    SourceRecord,
    Track,
    TrackStatus,
)
from app.schemas.curator import CuratorSearchItem, CuratorSearchResponse

logger = logging.getLogger(__name__)

IMPORTABLE_MEDIA_FAILURE_CODES = frozenset(
    {"media_fetch_failed", "media_fetch_timeout", "too_many_redirects"}
)
REQUIRED_PUBLISH_ASSETS = (
    MediaAssetKind.HLS_MASTER,
    MediaAssetKind.WAVEFORM,
    MediaAssetKind.DOWNLOAD,
    MediaAssetKind.ATTRIBUTION_SIDECAR,
)

_EXTENSION_BY_CONTENT_TYPE = {
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/ogg": "ogg",
    "application/ogg": "ogg",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/flac": "flac",
    "audio/x-flac": "flac",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/aac": "aac",
    "audio/webm": "webm",
    "audio/opus": "opus",
}


def page_count(total: int, page_size: int) -> int:
    return ceil(total / page_size) if total > 0 else 0


def extension_for_content_type(content_type: str) -> str:
    return _EXTENSION_BY_CONTENT_TYPE.get(content_type.lower(), "bin")


@dataclass(frozen=True, slots=True)
class Assessment:
    audio: ProviderAudio
    draft: EvidenceDraft
    decision: LicenceDecision

    @property
    def importable(self) -> bool:
        return self.decision.passed

    @property
    def reasons(self) -> list[str]:
        return list(self.decision.reasons)


def assess_audio(audio: ProviderAudio) -> Assessment:
    """Build the evidence snapshot for a provider record and run the licence gate on it."""
    draft = build_evidence(
        source=audio.source,
        upstream_provider=audio.upstream_provider,
        provider_record_id=audio.provider_record_id,
        title=audio.title,
        creator=audio.creator,
        creator_url=audio.creator_url,
        landing_url=audio.landing_url,
        download_url=audio.download_url,
        upstream_licence=audio.upstream_licence,
        upstream_licence_version=audio.upstream_licence_version,
        upstream_licence_url=audio.upstream_licence_url,
        upstream_attribution=audio.upstream_attribution,
        retrieved_at=audio.fetched_at,
        raw_sha256=audio.raw_sha256,
    )
    decision = evaluate_gate(draft.snapshot, draft.snapshot_sha256)
    return Assessment(audio=audio, draft=draft, decision=decision)


def _provider_error(exc: ProviderError) -> AppError:
    if isinstance(exc, ProviderRecordNotFound):
        return AppError(
            status_code=404, code=exc.code, title="Record not found", detail=exc.message
        )
    if isinstance(exc, ProviderRateLimited):
        headers = (
            {"Retry-After": exc.retry_after}
            if exc.retry_after and exc.retry_after.strip().isdigit()
            else None
        )
        return AppError(
            status_code=429,
            code=exc.code,
            title="Provider rate limit reached",
            detail=exc.message,
            headers=headers,
        )
    if isinstance(exc, ProviderUnavailable):
        return AppError(
            status_code=503, code=exc.code, title="Provider unavailable", detail=exc.message
        )
    if isinstance(exc, ProviderProtocolError):
        return AppError(
            status_code=502, code=exc.code, title="Provider response error", detail=exc.message
        )
    return AppError(status_code=502, code=exc.code, title="Provider error", detail=exc.message)


def _media_fetch_error(exc: MediaFetchError) -> AppError:
    if exc.code in IMPORTABLE_MEDIA_FAILURE_CODES:
        return AppError(
            status_code=502,
            code=exc.code,
            title="Media download failed",
            detail=exc.message,
            extra={"reasons": [exc.message]},
        )
    return AppError(
        status_code=422,
        code=exc.code,
        title="Media rejected",
        detail=exc.message,
        extra={"reasons": [exc.message]},
    )


def _licence_gate_error(reasons: list[str], *, status_code: int = 422) -> AppError:
    title = "Licence gate failed" if status_code == 422 else "Licence gate blocked publishing"
    return AppError(
        status_code=status_code,
        code="licence_gate_failed",
        title=title,
        detail=" ".join(reasons) or "The licence gate rejected this track.",
        extra={"reasons": reasons},
    )


async def _ensure_source(session: AsyncSession, policy: SourcePolicy) -> Source:
    source = await session.scalar(select(Source).where(Source.slug == policy.slug))
    if source is not None:
        return source
    source = Source(
        slug=policy.slug,
        name=policy.name,
        api_base_url=policy.api_base_url,
        terms_url=policy.terms_url,
        terms_reviewed_by=policy.terms_reviewed_by,
        terms_reviewed_at=policy.terms_reviewed_at,
        attribution_notice=policy.attribution_notice,
        is_active=True,
    )
    session.add(source)
    await session.flush()
    return source


async def find_existing_import(
    session: AsyncSession, *, source_slug: str, provider_record_id: str
) -> SourceRecord | None:
    stmt = (
        select(SourceRecord)
        .join(Source, SourceRecord.source_id == Source.id)
        .where(Source.slug == source_slug, SourceRecord.provider_record_id == provider_record_id)
    )
    return await session.scalar(stmt)


async def _already_imported_error(existing: SourceRecord, provider_record_id: str) -> AppError:
    extra: dict[str, object] = {"provider_record_id": provider_record_id}
    if existing.track_id is not None:
        extra["track_id"] = str(existing.track_id)
    return AppError(
        status_code=409,
        code="already_imported",
        title="Record already imported",
        detail=f"Provider record '{provider_record_id}' has already been imported.",
        extra=extra,
    )


@dataclass(frozen=True, slots=True)
class ImportOutcome:
    track_id: UUID
    job_id: UUID
    enqueued: bool


def _evidence_fields(snapshot: EvidenceSnapshot) -> dict[str, object]:
    return {
        "gate_version": snapshot.gate_version,
        "creator_name": snapshot.creator,
        "creator_url": snapshot.creator_url,
        "source_slug": snapshot.source,
        "upstream_provider": snapshot.upstream_provider,
        "provider_record_id": snapshot.provider_record_id,
        "source_url": snapshot.landing_url,
        "download_url": snapshot.download_url,
        "retrieved_at": snapshot.retrieved_at,
        "licence_url": snapshot.upstream_licence_url,
        "licence_version": snapshot.upstream_licence_version,
        "upstream_licence": snapshot.upstream_licence,
        "attribution_text": snapshot.attribution_text,
        "download_allowed": snapshot.download_allowed,
        "evidence_snapshot": snapshot_payload(snapshot),
    }


def build_rejected_evidence(
    *,
    track_id: UUID,
    licence_id: str,
    snapshot: EvidenceSnapshot,
    snapshot_sha256: str,
    reasons: list[str],
    actor: str,
    decided_at: datetime,
    notes: str | None = None,
) -> LicenceEvidence:
    return LicenceEvidence(
        track_id=track_id,
        licence_id=licence_id,
        decision=EvidenceDecision.REJECTED.value,
        reasons=list(reasons),
        decided_by=GATE_VERSION,
        decided_at=decided_at,
        reviewer=actor,
        review_notes=notes,
        snapshot_sha256=snapshot_sha256,
        **_evidence_fields(snapshot),
    )


async def import_from_provider(
    session: AsyncSession,
    runtime: Runtime,
    *,
    source_slug: str,
    provider_record_id: str,
    actor: str,
) -> ImportOutcome:
    """Fetch a provider record, run the licence gate, download the original, persist and queue."""
    settings = runtime.settings
    policy = get_source(source_slug)
    if policy is None:
        raise AppError(
            status_code=404,
            code="source_not_found",
            title="Source not found",
            detail=f"Source '{source_slug}' is not an approved curation source.",
        )

    existing = await find_existing_import(
        session, source_slug=source_slug, provider_record_id=provider_record_id
    )
    if existing is not None:
        raise await _already_imported_error(existing, provider_record_id)

    adapter: CuratorSourceAdapter = runtime.adapter_factory(settings, source_slug)
    try:
        audio = await adapter.fetch_record(provider_record_id)
    except ProviderError as exc:
        raise _provider_error(exc) from exc
    finally:
        await adapter.aclose()

    assessment = assess_audio(audio)
    if not assessment.importable:
        raise _licence_gate_error(assessment.reasons)

    upstream = get_upstream(audio.upstream_provider)
    if upstream is None:  # pragma: no cover - the gate rejects unapproved upstreams first
        raise _licence_gate_error(
            [f"Upstream provider '{audio.upstream_provider}' is not approved for import."]
        )
    fetcher: MediaFetcher | None = runtime.media_fetcher
    if fetcher is None:
        raise AppError(
            status_code=503,
            code="media_fetcher_unavailable",
            title="Media fetching unavailable",
            detail="No media fetcher is configured for this API instance.",
        )
    try:
        fetched = await fetcher.fetch(audio.download_url, upstream.media_hosts)
    except MediaFetchError as exc:
        raise _media_fetch_error(exc) from exc

    return await persist_import(
        session,
        runtime,
        audio=audio,
        assessment=assessment,
        fetched=fetched,
        actor=actor,
    )


async def persist_import(
    session: AsyncSession,
    runtime: Runtime,
    *,
    audio: ProviderAudio,
    assessment: Assessment,
    fetched: FetchResult,
    actor: str,
) -> ImportOutcome:
    settings = runtime.settings
    draft = assessment.draft
    licence_id = draft.mapped_licence_id
    if licence_id is None or get_licence(licence_id) is None:
        raise _licence_gate_error(assessment.reasons or ["The licence is not allowlisted."])
    policy = APPROVED_SOURCES.get(audio.source)
    if policy is None:
        raise _licence_gate_error([f"Source '{audio.source}' is not approved."])

    try:
        source = await _ensure_source(session, policy)

        artist_slug = slugify(audio.creator, max_length=140, fallback="artist")
        artist = await session.scalar(select(Artist).where(Artist.slug == artist_slug))
        if artist is None:
            artist = Artist(
                slug=await unique_slug(session, Artist, artist_slug, max_length=140),
                name=audio.creator,
            )
            session.add(artist)
            await session.flush()

        release_title = (audio.album_title or audio.title).strip()
        release: Release | None = None
        if audio.album_title:
            release = await session.scalar(
                select(Release).where(
                    Release.artist_id == artist.id,
                    func.lower(Release.title) == release_title.lower(),
                )
            )
        if release is None:
            release_slug = slugify(release_title, max_length=160, fallback="release")
            release = Release(
                slug=await unique_slug(session, Release, release_slug, max_length=180),
                title=release_title,
                artist_id=artist.id,
            )
            session.add(release)
            await session.flush()

        track_id = uuid4()
        track_slug = slugify(audio.title, max_length=160, fallback="track")
        track = Track(
            id=track_id,
            slug=await unique_slug(session, Track, track_slug, max_length=180),
            title=audio.title,
            artist_id=artist.id,
            release_id=release.id,
            licence_id=licence_id,
            attribution_text=draft.attribution_text,
            status=TrackStatus.PROCESSING.value,
        )
        session.add(track)
        await session.flush()

        record = SourceRecord(
            track_id=track_id,
            source_id=source.id,
            provider_record_id=audio.provider_record_id,
            source_url=audio.landing_url,
            raw_payload=audio.raw_payload,
            payload_sha256=audio.raw_sha256,
            fetched_at=audio.fetched_at,
        )
        evidence = LicenceEvidence(
            track_id=track_id,
            licence_id=licence_id,
            decision=EvidenceDecision.PASSED.value,
            reasons=[],
            decided_by=GATE_VERSION,
            decided_at=assessment.decision.checked_at,
            reviewer=actor,
            snapshot_sha256=draft.snapshot_sha256,
            **_evidence_fields(draft.snapshot),
        )
        session.add_all([record, evidence])
        await session.flush()

        extension = extension_for_content_type(fetched.content_type)
        original_key = f"tracks/{track_id}/original/source.{extension}"
        try:
            await runtime.storage.put_object(
                key=original_key,
                body=fetched.content,
                content_type=fetched.content_type,
            )
        except StorageError as exc:
            await session.rollback()
            raise AppError(
                status_code=503,
                code="storage_unavailable",
                title="Object storage unavailable",
                detail="The original audio file could not be stored. Try again shortly.",
            ) from exc

        original_asset = MediaAsset(
            track_id=track_id,
            kind=MediaAssetKind.ORIGINAL.value,
            status=MediaAssetStatus.READY.value,
            storage_key=original_key,
            content_type=fetched.content_type,
            byte_size=fetched.byte_size,
            checksum_sha256=fetched.sha256,
            asset_metadata={
                "source_url": audio.download_url,
                "final_url": fetched.final_url,
                "provider_filetype": audio.filetype,
                "provider_filesize": audio.filesize,
            },
        )
        job = ProcessingJob(
            track_id=track_id,
            kind="media_pipeline",
            status=JobStatus.QUEUED.value,
            attempts=0,
            max_attempts=settings.worker_max_attempts,
        )
        session.add_all([original_asset, job])
        await session.flush()

        session.add(
            CuratorAuditEvent(
                track_id=track_id,
                action="imported",
                actor=actor,
                detail={
                    "source": audio.source,
                    "provider_record_id": audio.provider_record_id,
                    "licence_id": licence_id,
                    "evidence_id": str(evidence.id),
                    "job_id": str(job.id),
                    "original_sha256": fetched.sha256,
                    "byte_size": fetched.byte_size,
                    "snapshot_sha256": draft.snapshot_sha256,
                },
            )
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise AppError(
            status_code=409,
            code="already_imported",
            title="Record already imported",
            detail=f"Provider record '{audio.provider_record_id}' has already been imported.",
        ) from exc

    enqueued = await queue.enqueue_job(runtime.redis, settings.worker_queue_name, job.id)
    return ImportOutcome(track_id=track_id, job_id=job.id, enqueued=enqueued)


async def search_candidates(
    session: AsyncSession,
    runtime: Runtime,
    *,
    source_slug: str,
    query: str,
    page: int,
    page_size: int,
) -> CuratorSearchResponse:
    policy = get_source(source_slug)
    if policy is None:
        raise AppError(
            status_code=404,
            code="source_not_found",
            title="Source not found",
            detail=f"Source '{source_slug}' is not an approved curation source.",
        )
    adapter = runtime.adapter_factory(runtime.settings, source_slug)
    try:
        result = await adapter.search(query=query, page=page, page_size=page_size)
    except ProviderError as exc:
        raise _provider_error(exc) from exc
    finally:
        await adapter.aclose()

    record_ids = [item.provider_record_id for item in result.items]
    existing: dict[str, UUID | None] = {}
    if record_ids:
        rows = await session.execute(
            select(SourceRecord.provider_record_id, SourceRecord.track_id)
            .join(Source, SourceRecord.source_id == Source.id)
            .where(Source.slug == source_slug, SourceRecord.provider_record_id.in_(record_ids))
        )
        existing = {record_id: track_id for record_id, track_id in rows.all()}

    items: list[CuratorSearchItem] = []
    for audio in result.items:
        assessment = assess_audio(audio)
        already_imported = audio.provider_record_id in existing
        reasons = assessment.reasons
        if already_imported:
            reasons.append("This provider record has already been imported.")
        licence = get_licence(assessment.draft.mapped_licence_id)
        upstream = get_upstream(audio.upstream_provider)
        items.append(
            CuratorSearchItem(
                provider_record_id=audio.provider_record_id,
                title=audio.title,
                creator=audio.creator,
                creator_url=audio.creator_url,
                duration_ms=audio.duration_ms,
                upstream_provider=audio.upstream_provider,
                upstream_provider_name=(
                    upstream.display_name if upstream is not None else audio.upstream_provider_name
                ),
                upstream_licence=audio.upstream_licence,
                upstream_licence_version=audio.upstream_licence_version,
                upstream_licence_url=audio.upstream_licence_url,
                mapped_licence_id=assessment.draft.mapped_licence_id,
                licence_name=licence.name if licence is not None else None,
                landing_url=audio.landing_url,
                download_url=audio.download_url,
                filetype=audio.filetype,
                filesize=audio.filesize,
                album_title=audio.album_title,
                thumbnail_url=audio.thumbnail_url,
                raw_sha256=audio.raw_sha256,
                importable=assessment.importable and not already_imported,
                reasons=reasons,
                already_imported=already_imported,
                imported_track_id=existing.get(audio.provider_record_id),
            )
        )

    return CuratorSearchResponse(
        source=source_slug,
        query=query,
        page=result.page,
        page_size=result.page_size,
        page_count=result.page_count,
        result_count=result.result_count,
        items=items,
    )


def _track_load_options() -> tuple[object, ...]:
    return (
        selectinload(Track.artist),
        selectinload(Track.release),
        selectinload(Track.licence),
        selectinload(Track.evidence),
        selectinload(Track.media_assets),
        selectinload(Track.processing_jobs),
        selectinload(Track.audit_events),
        selectinload(Track.source_record).selectinload(SourceRecord.source),
    )


async def load_curator_track(session: AsyncSession, track_id: UUID) -> Track | None:
    stmt = (
        select(Track)
        .where(Track.id == track_id)
        .options(*_track_load_options())  # type: ignore[arg-type]
        .execution_options(populate_existing=True)
    )
    return await session.scalar(stmt)


def require_curator_track(track: Track | None) -> Track:
    if track is None:
        raise AppError(
            status_code=404,
            code="track_not_found",
            title="Track not found",
            detail="No track exists with that id.",
        )
    return track


def latest_passed_evidence(track: Track) -> LicenceEvidence | None:
    candidates = [
        evidence
        for evidence in track.evidence
        if evidence.decision == EvidenceDecision.PASSED.value
        and evidence.licence_id == track.licence_id
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda evidence: (evidence.created_at, str(evidence.id)))


def evidence_decision(
    evidence: LicenceEvidence, *, checked_at: datetime | None = None
) -> tuple[EvidenceSnapshot | None, LicenceDecision | None, list[str]]:
    """Re-evaluate stored evidence. Returns (snapshot, decision, blocking reasons)."""
    try:
        snapshot = EvidenceSnapshot.model_validate(evidence.evidence_snapshot)
    except ValidationError:
        return None, None, ["The stored licence evidence snapshot is malformed."]
    decision = evaluate_gate(snapshot, evidence.snapshot_sha256, checked_at=checked_at)
    reasons = list(decision.reasons)
    if evidence.licence_id != snapshot.mapped_licence_id:
        reasons.append("The evidence licence does not match the mapped licence in the snapshot.")
    return snapshot, decision, reasons


async def approve_track(
    session: AsyncSession, *, track_id: UUID, actor: str, notes: str | None = None
) -> Track:
    track = require_curator_track(await load_curator_track(session, track_id))
    if track.status != TrackStatus.IN_REVIEW.value:
        raise AppError(
            status_code=409,
            code="invalid_transition",
            title="Invalid track status",
            detail=(
                f"Track is '{track.status}'; only tracks in review can be published. "
                "A track must finish media processing first."
            ),
        )

    now = utcnow()
    evidence = latest_passed_evidence(track)
    reasons: list[str] = []
    snapshot: EvidenceSnapshot | None = None
    if evidence is None:
        reasons.append("No passing licence evidence decision is recorded for this track.")
    else:
        snapshot, _decision, reasons = evidence_decision(evidence, checked_at=now)

    ready_kinds = {
        asset.kind for asset in track.media_assets if asset.status == MediaAssetStatus.READY.value
    }
    missing = [kind.value for kind in REQUIRED_PUBLISH_ASSETS if kind.value not in ready_kinds]
    if missing:
        reasons.append(
            "Media processing is incomplete; missing ready assets: " + ", ".join(missing) + "."
        )

    if reasons:
        if evidence is not None and snapshot is not None:
            session.add(
                build_rejected_evidence(
                    track_id=track.id,
                    licence_id=track.licence_id,
                    snapshot=snapshot,
                    snapshot_sha256=evidence.snapshot_sha256,
                    reasons=reasons,
                    actor=actor,
                    decided_at=now,
                    notes=notes,
                )
            )
        track.status = TrackStatus.REJECTED.value
        track.status_reason = "Licence gate blocked publishing: " + " ".join(reasons)
        session.add(
            CuratorAuditEvent(
                track_id=track.id,
                action="publish_blocked",
                actor=actor,
                detail={"reasons": reasons, "evidence_id": str(evidence.id) if evidence else None},
            )
        )
        await session.commit()
        raise _licence_gate_error(reasons, status_code=409)

    assert evidence is not None
    evidence.approved_by = actor
    evidence.approved_at = now
    evidence.reviewer = actor
    if notes is not None:
        evidence.review_notes = notes
    # The publish-gate trigger checks licence_evidence on tracks UPDATE, so persist the
    # approval in a separate statement first.
    await session.flush()

    track.status = TrackStatus.PUBLISHED.value
    track.published_at = now
    track.status_reason = None
    session.add(
        CuratorAuditEvent(
            track_id=track.id,
            action="published",
            actor=actor,
            detail={
                "licence_id": track.licence_id,
                "evidence_id": str(evidence.id),
                "snapshot_sha256": evidence.snapshot_sha256,
            },
        )
    )
    await session.commit()
    return require_curator_track(await load_curator_track(session, track_id))


async def reject_track(session: AsyncSession, *, track_id: UUID, actor: str, reason: str) -> Track:
    track = require_curator_track(await load_curator_track(session, track_id))
    allowed = {
        TrackStatus.IN_REVIEW.value,
        TrackStatus.PROCESSING.value,
        TrackStatus.PROCESSING_FAILED.value,
    }
    if track.status not in allowed:
        detail = (
            "Published tracks must be unpublished before they can be rejected."
            if track.status == TrackStatus.PUBLISHED.value
            else f"Track is '{track.status}' and cannot be rejected."
        )
        raise AppError(
            status_code=409, code="invalid_transition", title="Invalid track status", detail=detail
        )
    cleaned = reason.strip()
    if not cleaned:
        raise AppError(
            status_code=422,
            code="validation_error",
            title="Reason required",
            detail="A reason is required.",
        )
    track.status = TrackStatus.REJECTED.value
    track.status_reason = cleaned
    session.add(
        CuratorAuditEvent(
            track_id=track.id, action="rejected", actor=actor, detail={"reason": cleaned}
        )
    )
    await session.commit()
    return require_curator_track(await load_curator_track(session, track_id))


async def unpublish_track(
    session: AsyncSession, *, track_id: UUID, actor: str, reason: str
) -> Track:
    track = require_curator_track(await load_curator_track(session, track_id))
    if track.status != TrackStatus.PUBLISHED.value:
        raise AppError(
            status_code=409,
            code="invalid_transition",
            title="Invalid track status",
            detail=f"Track is '{track.status}'; only published tracks can be unpublished.",
        )
    cleaned = reason.strip()
    if not cleaned:
        raise AppError(
            status_code=422,
            code="validation_error",
            title="Reason required",
            detail="A reason is required.",
        )
    track.status = TrackStatus.UNPUBLISHED.value
    track.status_reason = cleaned
    session.add(
        CuratorAuditEvent(
            track_id=track.id, action="unpublished", actor=actor, detail={"reason": cleaned}
        )
    )
    await session.commit()
    return require_curator_track(await load_curator_track(session, track_id))


async def retry_track(
    session: AsyncSession, runtime: Runtime, *, track_id: UUID, actor: str
) -> Track:
    track = require_curator_track(await load_curator_track(session, track_id))
    if track.status != TrackStatus.PROCESSING_FAILED.value:
        raise AppError(
            status_code=409,
            code="invalid_transition",
            title="Invalid track status",
            detail=f"Track is '{track.status}'; only processing_failed tracks can be retried.",
        )
    job = ProcessingJob(
        track_id=track.id,
        kind="media_pipeline",
        status=JobStatus.QUEUED.value,
        attempts=0,
        max_attempts=runtime.settings.worker_max_attempts,
    )
    track.status = TrackStatus.PROCESSING.value
    track.status_reason = None
    session.add(job)
    await session.flush()
    session.add(
        CuratorAuditEvent(
            track_id=track.id,
            action="retry_requested",
            actor=actor,
            detail={"job_id": str(job.id)},
        )
    )
    await session.commit()
    await queue.enqueue_job(runtime.redis, runtime.settings.worker_queue_name, job.id)
    return require_curator_track(await load_curator_track(session, track_id))


async def list_curator_tracks(
    session: AsyncSession, *, status: str | None, page: int, page_size: int
) -> tuple[list[Track], int]:
    if status is not None and status not in TRACK_STATUSES:
        raise AppError(
            status_code=422,
            code="invalid_status",
            title="Invalid status filter",
            detail=f"Status must be one of: {', '.join(TRACK_STATUSES)}.",
        )
    base = select(Track)
    count_stmt = select(func.count()).select_from(Track)
    if status is not None:
        base = base.where(Track.status == status)
        count_stmt = count_stmt.where(Track.status == status)
    total = int(await session.scalar(count_stmt) or 0)
    stmt = (
        base.options(
            selectinload(Track.artist),
            selectinload(Track.release),
            selectinload(Track.processing_jobs),
        )
        .order_by(Track.created_at.desc(), Track.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    tracks = list((await session.scalars(stmt)).all())
    return tracks, total


async def list_jobs(
    session: AsyncSession, *, status: str | None, page: int, page_size: int
) -> tuple[list[ProcessingJob], int]:
    valid = {status.value for status in JobStatus}
    if status is not None and status not in valid:
        raise AppError(
            status_code=422,
            code="invalid_status",
            title="Invalid status filter",
            detail=f"Status must be one of: {', '.join(sorted(valid))}.",
        )
    count_stmt = select(func.count()).select_from(ProcessingJob)
    stmt = select(ProcessingJob)
    if status is not None:
        count_stmt = count_stmt.where(ProcessingJob.status == status)
        stmt = stmt.where(ProcessingJob.status == status)
    total = int(await session.scalar(count_stmt) or 0)
    stmt = (
        stmt.order_by(ProcessingJob.created_at.desc(), ProcessingJob.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    jobs = list((await session.scalars(stmt)).all())
    return jobs, total


async def load_job(session: AsyncSession, job_id: UUID) -> ProcessingJob | None:
    return await session.scalar(
        select(ProcessingJob)
        .where(ProcessingJob.id == job_id)
        .execution_options(populate_existing=True)
    )


def source_catalogue() -> list[SourcePolicy]:
    return list(APPROVED_SOURCES.values())


def upstream_catalogue() -> list[object]:
    return list(APPROVED_UPSTREAMS.values())


async def load_licence(session: AsyncSession, licence_id: str) -> Licence | None:
    return await session.get(Licence, licence_id)
