"""Curator Desk API: search an approved provider, import, review evidence, publish, reject,
unpublish, retry, and inspect processing status. Every route requires the curator bearer token.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Query, status
from pydantic import ValidationError

from app.api.deps import CurrentCurator, DbSession, RuntimeDep
from app.api.v1.catalogue import licence_detail
from app.catalogue import service
from app.catalogue.evidence import EvidenceSnapshot
from app.catalogue.provider import ProviderAudio
from app.catalogue.sources import APPROVED_SOURCES, APPROVED_UPSTREAMS
from app.core.errors import AppError
from app.models.catalogue import (
    CuratorAuditEvent,
    LicenceEvidence,
    MediaAsset,
    ProcessingJob,
    Track,
)
from app.schemas.catalogue import ArtistRef, ReleaseRef
from app.schemas.curator import (
    CuratorApproveRequest,
    CuratorAuditInfo,
    CuratorEvidenceInfo,
    CuratorImportRequest,
    CuratorJobInfo,
    CuratorJobPage,
    CuratorMediaAssetInfo,
    CuratorRejectRequest,
    CuratorSearchResponse,
    CuratorSourceInfo,
    CuratorSourceList,
    CuratorSourceRecordInfo,
    CuratorTrackDetail,
    CuratorTrackPage,
    CuratorTrackSummary,
    CuratorUnpublishRequest,
    CuratorUpstreamInfo,
)

router = APIRouter(prefix="/curator", tags=["curator"])


def _track_not_found() -> AppError:
    return AppError(
        status_code=404,
        code="track_not_found",
        title="Track not found",
        detail="No track exists with that id.",
    )


def _job_info(job: ProcessingJob) -> CuratorJobInfo:
    return CuratorJobInfo(
        id=job.id,
        track_id=job.track_id,
        kind=job.kind,
        status=job.status,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        error_code=job.error_code,
        error_message=job.error_message,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


def _latest_job(track: Track) -> ProcessingJob | None:
    if not track.processing_jobs:
        return None
    return max(track.processing_jobs, key=lambda job: (job.created_at, str(job.id)))


def _track_summary(track: Track) -> CuratorTrackSummary:
    latest = _latest_job(track)
    return CuratorTrackSummary(
        id=track.id,
        slug=track.slug,
        title=track.title,
        status=track.status,
        status_reason=track.status_reason,
        artist_name=track.artist.name,
        release_title=track.release.title,
        licence_id=track.licence_id,
        duration_seconds=track.duration_seconds,
        attribution_text=track.attribution_text,
        created_at=track.created_at,
        updated_at=track.updated_at,
        published_at=track.published_at,
        latest_job=_job_info(latest) if latest is not None else None,
    )


def _evidence_snapshot(row: LicenceEvidence) -> EvidenceSnapshot | dict[str, Any]:
    try:
        return EvidenceSnapshot.model_validate(row.evidence_snapshot)
    except ValidationError:
        return row.evidence_snapshot


def _evidence_info(row: LicenceEvidence) -> CuratorEvidenceInfo:
    return CuratorEvidenceInfo(
        id=row.id,
        licence_id=row.licence_id,
        decision=row.decision,
        reasons=list(row.reasons or []),
        gate_version=row.gate_version,
        creator_name=row.creator_name,
        creator_url=row.creator_url,
        source_slug=row.source_slug,
        upstream_provider=row.upstream_provider,
        provider_record_id=row.provider_record_id,
        source_url=row.source_url,
        download_url=row.download_url,
        retrieved_at=row.retrieved_at,
        licence_url=row.licence_url,
        licence_version=row.licence_version,
        upstream_licence=row.upstream_licence,
        attribution_text=row.attribution_text,
        download_allowed=row.download_allowed,
        evidence_snapshot=_evidence_snapshot(row),
        snapshot_sha256=row.snapshot_sha256,
        decided_by=row.decided_by,
        decided_at=row.decided_at,
        reviewer=row.reviewer,
        approved_by=row.approved_by,
        approved_at=row.approved_at,
        review_notes=row.review_notes,
        created_at=row.created_at,
    )


def _asset_info(asset: MediaAsset) -> CuratorMediaAssetInfo:
    return CuratorMediaAssetInfo(
        kind=asset.kind,
        status=asset.status,
        storage_key=asset.storage_key,
        content_type=asset.content_type,
        byte_size=asset.byte_size,
        checksum_sha256=asset.checksum_sha256,
        metadata=asset.asset_metadata or {},
    )


def _audit_info(event: CuratorAuditEvent) -> CuratorAuditInfo:
    return CuratorAuditInfo(
        id=event.id,
        track_id=event.track_id,
        action=event.action,
        actor=event.actor,
        detail=event.detail or {},
        created_at=event.created_at,
    )


def _track_detail(track: Track) -> CuratorTrackDetail:
    summary = _track_summary(track)
    evidence = sorted(track.evidence, key=lambda row: (row.created_at, str(row.id)))
    jobs = sorted(track.processing_jobs, key=lambda job: (job.created_at, str(job.id)))
    audits = sorted(track.audit_events, key=lambda event: event.id)
    assets = sorted(track.media_assets, key=lambda asset: asset.kind)
    source_record: CuratorSourceRecordInfo | None = None
    if track.source_record is not None:
        source_record = CuratorSourceRecordInfo(
            provider_record_id=track.source_record.provider_record_id,
            source_slug=track.source_record.source.slug,
            source_url=track.source_record.source_url,
            payload_sha256=track.source_record.payload_sha256,
            fetched_at=track.source_record.fetched_at,
        )
    return CuratorTrackDetail(
        **summary.model_dump(),
        artist=ArtistRef(id=track.artist.id, slug=track.artist.slug, name=track.artist.name),
        release=ReleaseRef(id=track.release.id, slug=track.release.slug, title=track.release.title),
        licence=licence_detail(track.licence),
        source_record=source_record,
        evidence=[_evidence_info(row) for row in evidence],
        media_assets=[_asset_info(asset) for asset in assets],
        jobs=[_job_info(job) for job in jobs],
        audit_events=[_audit_info(event) for event in audits],
    )


async def _detail_after_action(session: DbSession, track: Track) -> CuratorTrackDetail:
    refreshed = await service.load_curator_track(session, track.id)
    if refreshed is None:  # pragma: no cover - the track was just loaded or committed
        raise _track_not_found()
    return _track_detail(refreshed)


@router.get(
    "/sources",
    response_model=CuratorSourceList,
    summary="List approved curation sources and upstream providers",
)
async def list_sources(actor: CurrentCurator) -> CuratorSourceList:
    del actor
    sources = [
        CuratorSourceInfo(
            slug=policy.slug,
            name=policy.name,
            api_base_url=policy.api_base_url,
            terms_url=policy.terms_url,
            terms_reviewed_by=policy.terms_reviewed_by,
            terms_reviewed_at=policy.terms_reviewed_at,
            attribution_notice=policy.attribution_notice,
            licence_search_codes=list(policy.licence_search_codes),
            approved_upstreams=list(policy.approved_upstreams),
            requires_landing_review=policy.requires_landing_review,
        )
        for policy in APPROVED_SOURCES.values()
    ]
    upstreams = [
        CuratorUpstreamInfo(
            provider=policy.provider,
            display_name=policy.display_name,
            landing_hosts=list(policy.landing_hosts),
            media_hosts=list(policy.media_hosts),
            download_allowed=policy.download_allowed,
            terms_url=policy.terms_url,
            review_note=policy.review_note,
        )
        for policy in APPROVED_UPSTREAMS.values()
    ]
    return CuratorSourceList(items=sources, upstreams=upstreams)


@router.get(
    "/search",
    response_model=CuratorSearchResponse,
    summary="Search an approved provider for importable recordings",
    description=(
        "Searches only allowlisted licence families from the approved upstream(s), and runs the "
        "licence gate on every result so the Curator Desk can show exactly what is importable "
        "and why anything is not."
    ),
)
async def search_source(
    actor: CurrentCurator,
    session: DbSession,
    runtime: RuntimeDep,
    q: str = Query(min_length=1, max_length=100, description="Search text, e.g. 'piano'."),
    source: str = Query(default="openverse", max_length=64),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=12, ge=1, le=20),
) -> CuratorSearchResponse:
    del actor
    return await service.search_candidates(
        session, runtime, source_slug=source, query=q, page=page, page_size=page_size
    )


@router.post(
    "/imports",
    response_model=CuratorTrackDetail,
    status_code=status.HTTP_201_CREATED,
    summary="Import a provider record through the licence gate and import pipeline",
    description=(
        "Re-fetches the record from the provider, snapshots licence evidence, runs the licence "
        "gate, downloads the original from an approved upstream host, stores it in object "
        "storage with a checksum, records evidence, and queues media processing. Records whose "
        "licence does not pass the gate are refused with 422 and never stored."
    ),
)
async def create_import(
    payload: CuratorImportRequest,
    actor: CurrentCurator,
    session: DbSession,
    runtime: RuntimeDep,
) -> CuratorTrackDetail:
    outcome = await service.import_from_provider(
        session,
        runtime,
        source_slug=payload.source.strip().lower(),
        provider_record_id=payload.provider_record_id.strip(),
        actor=actor,
    )
    track = await service.load_curator_track(session, outcome.track_id)
    if track is None:  # pragma: no cover - the import just committed this track
        raise _track_not_found()
    return _track_detail(track)


@router.get(
    "/tracks",
    response_model=CuratorTrackPage,
    summary="List tracks in every curation status",
)
async def list_tracks(
    actor: CurrentCurator,
    session: DbSession,
    status_filter: str | None = Query(
        default=None,
        alias="status",
        max_length=32,
        description="Optional track status filter.",
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
) -> CuratorTrackPage:
    del actor
    tracks, total = await service.list_curator_tracks(
        session, status=status_filter, page=page, page_size=page_size
    )
    return CuratorTrackPage(
        items=[_track_summary(track) for track in tracks],
        page=page,
        page_size=page_size,
        total=total,
        pages=service.page_count(total, page_size),
    )


@router.get(
    "/tracks/{track_id}",
    response_model=CuratorTrackDetail,
    summary="Inspect a track, its licence evidence, assets, jobs, and audit trail",
    responses={404: {"description": "Track not found"}},
)
async def get_track(
    track_id: UUID, actor: CurrentCurator, session: DbSession
) -> CuratorTrackDetail:
    del actor
    track = await service.load_curator_track(session, track_id)
    if track is None:
        raise _track_not_found()
    return _track_detail(track)


@router.post(
    "/tracks/{track_id}/approve",
    response_model=CuratorTrackDetail,
    summary="Approve processing output and publish the track",
    description=(
        "Only tracks in review can be published. The licence gate is re-run on the stored "
        "evidence snapshot and the publish-ready media assets are verified. If anything fails, "
        "a rejected evidence decision is recorded, the track is rejected, and 409 is returned."
    ),
    responses={
        404: {"description": "Track not found"},
        409: {"description": "Invalid status or licence gate blocked publishing"},
    },
)
async def approve_track(
    track_id: UUID,
    actor: CurrentCurator,
    session: DbSession,
    payload: CuratorApproveRequest | None = None,
) -> CuratorTrackDetail:
    notes = payload.notes if payload is not None else None
    track = await service.approve_track(session, track_id=track_id, actor=actor, notes=notes)
    return _track_detail(track)


@router.post(
    "/tracks/{track_id}/reject",
    response_model=CuratorTrackDetail,
    status_code=status.HTTP_200_OK,
    summary="Reject a track that is not published",
    responses={404: {"description": "Track not found"}, 409: {"description": "Invalid status"}},
)
async def reject_track(
    track_id: UUID,
    payload: CuratorRejectRequest,
    actor: CurrentCurator,
    session: DbSession,
) -> CuratorTrackDetail:
    track = await service.reject_track(
        session, track_id=track_id, actor=actor, reason=payload.reason
    )
    return _track_detail(track)


@router.post(
    "/tracks/{track_id}/unpublish",
    response_model=CuratorTrackDetail,
    summary="Unpublish a published track (takedown)",
    responses={404: {"description": "Track not found"}, 409: {"description": "Invalid status"}},
)
async def unpublish_track(
    track_id: UUID,
    payload: CuratorUnpublishRequest,
    actor: CurrentCurator,
    session: DbSession,
) -> CuratorTrackDetail:
    track = await service.unpublish_track(
        session, track_id=track_id, actor=actor, reason=payload.reason
    )
    return _track_detail(track)


@router.post(
    "/tracks/{track_id}/retry",
    response_model=CuratorTrackDetail,
    summary="Queue a new processing job for a track whose processing failed",
    responses={404: {"description": "Track not found"}, 409: {"description": "Invalid status"}},
)
async def retry_track(
    track_id: UUID, actor: CurrentCurator, session: DbSession, runtime: RuntimeDep
) -> CuratorTrackDetail:
    track = await service.retry_track(session, runtime, track_id=track_id, actor=actor)
    return _track_detail(track)


@router.get(
    "/jobs",
    response_model=CuratorJobPage,
    summary="List media processing jobs",
)
async def list_jobs(
    actor: CurrentCurator,
    session: DbSession,
    status_filter: str | None = Query(default=None, alias="status", max_length=16),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
) -> CuratorJobPage:
    del actor
    jobs, total = await service.list_jobs(
        session, status=status_filter, page=page, page_size=page_size
    )
    return CuratorJobPage(
        items=[_job_info(job) for job in jobs],
        page=page,
        page_size=page_size,
        total=total,
        pages=service.page_count(total, page_size),
    )


@router.get(
    "/jobs/{job_id}",
    response_model=CuratorJobInfo,
    summary="Inspect one media processing job",
    responses={404: {"description": "Job not found"}},
)
async def get_job(job_id: UUID, actor: CurrentCurator, session: DbSession) -> CuratorJobInfo:
    del actor
    job = await service.load_job(session, job_id)
    if job is None:
        raise AppError(
            status_code=404,
            code="job_not_found",
            title="Job not found",
            detail="No job exists with that id.",
        )
    return _job_info(job)


__all__ = ["ProviderAudio", "router"]
