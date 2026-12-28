"""Public catalogue read API: published tracks, artists, releases, licences, and search."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import DbSession, RuntimeDep
from app.catalogue.evidence import (
    CHANGES_NOTICE,
    DOWNLOADS_NOTICE,
    EvidenceSnapshot,
    download_is_permitted,
)
from app.catalogue.licences import get_licence
from app.catalogue.service import page_count
from app.catalogue.sources import APPROVED_SOURCES, APPROVED_UPSTREAMS
from app.core.config import Settings
from app.core.errors import AppError
from app.models.catalogue import Artist, Licence, LicenceEvidence, Release, Track, TrackStatus
from app.schemas.catalogue import (
    ArtistDetail,
    ArtistPage,
    ArtistRef,
    ArtistSummary,
    LicenceDetail,
    LicenceList,
    LicenceSummary,
    ReleaseDetail,
    ReleasePage,
    ReleaseRef,
    ReleaseSummary,
    TrackDetail,
    TrackEvidence,
    TrackPage,
    TrackProvenance,
    TrackSummary,
)

router = APIRouter(tags=["catalogue"])

PUBLISHED = TrackStatus.PUBLISHED.value


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def licence_detail(row: Licence) -> LicenceDetail:
    return LicenceDetail(
        id=row.id,
        name=row.name,
        url=row.url,
        attribution_required=row.attribution_required,
        share_alike=row.share_alike,
        allows_streaming=row.allows_streaming,
        allows_download=row.allows_download,
        spdx_id=row.spdx_id,
        version=row.version,
        summary=row.summary,
    )


def licence_summary(row: Licence) -> LicenceSummary:
    return LicenceSummary(
        id=row.id,
        name=row.name,
        url=row.url,
        attribution_required=row.attribution_required,
        share_alike=row.share_alike,
        allows_streaming=row.allows_streaming,
        allows_download=row.allows_download,
    )


def approved_evidence(track: Track) -> LicenceEvidence | None:
    """The curator-approved, gate-passing evidence row that authorises publication."""
    candidates = [
        evidence
        for evidence in track.evidence
        if evidence.decision == "passed"
        and evidence.approved_at is not None
        and evidence.licence_id == track.licence_id
    ]
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda evidence: (evidence.approved_at or evidence.decided_at, str(evidence.id)),
    )


def snapshot_for(evidence: LicenceEvidence) -> EvidenceSnapshot | None:
    try:
        return EvidenceSnapshot.model_validate(evidence.evidence_snapshot)
    except ValidationError:
        return None


def download_allowed_for(track: Track) -> bool:
    evidence = approved_evidence(track)
    snapshot = snapshot_for(evidence) if evidence is not None else None
    if evidence is None or snapshot is None:
        return False
    return download_is_permitted(
        licence=get_licence(track.licence_id),
        snapshot=snapshot,
        snapshot_sha256=evidence.snapshot_sha256,
    )


def media_paths(settings: Settings, track_id: UUID) -> dict[str, str]:
    prefix = settings.api_v1_prefix
    return {
        "stream_url": f"{prefix}/media/tracks/{track_id}/hls/master.m3u8",
        "waveform_url": f"{prefix}/media/tracks/{track_id}/waveform.json",
        "download_url": f"{prefix}/tracks/{track_id}/download",
    }


def track_summary(track: Track, settings: Settings) -> TrackSummary:
    published_at = track.published_at
    if published_at is None:
        raise AppError(
            status_code=404,
            code="track_not_found",
            title="Track not found",
            detail="No published track exists with that id.",
        )
    return TrackSummary(
        id=track.id,
        slug=track.slug,
        title=track.title,
        artist=ArtistRef(id=track.artist.id, slug=track.artist.slug, name=track.artist.name),
        release=ReleaseRef(id=track.release.id, slug=track.release.slug, title=track.release.title),
        licence=licence_summary(track.licence),
        attribution_text=track.attribution_text,
        duration_seconds=track.duration_seconds,
        published_at=published_at,
        **media_paths(settings, track.id),
        download_allowed=download_allowed_for(track),
    )


def track_detail(track: Track, settings: Settings) -> TrackDetail:
    evidence = approved_evidence(track)
    if evidence is None or track.published_at is None:
        raise AppError(
            status_code=404,
            code="track_not_found",
            title="Track not found",
            detail="No published track exists with that id.",
        )
    snapshot = snapshot_for(evidence)
    if snapshot is None:
        raise AppError(
            status_code=409,
            code="evidence_malformed",
            title="Evidence unavailable",
            detail="The stored licence evidence could not be read.",
        )
    source_policy = APPROVED_SOURCES.get(evidence.source_slug)
    upstream = APPROVED_UPSTREAMS.get(evidence.upstream_provider)
    summary = track_summary(track, settings)
    return TrackDetail(
        **summary.model_dump(),
        provenance=TrackProvenance(
            source=evidence.source_slug,
            source_name=source_policy.name if source_policy is not None else evidence.source_slug,
            upstream_provider=evidence.upstream_provider,
            upstream_provider_name=(
                upstream.display_name if upstream is not None else evidence.upstream_provider
            ),
            provider_record_id=evidence.provider_record_id,
            landing_url=evidence.source_url,
            retrieved_at=evidence.retrieved_at,
        ),
        evidence=TrackEvidence(
            licence_id=evidence.licence_id,
            decision=evidence.decision,
            gate_version=evidence.gate_version,
            creator_name=evidence.creator_name,
            creator_url=evidence.creator_url,
            source_slug=evidence.source_slug,
            source_url=evidence.source_url,
            upstream_provider=evidence.upstream_provider,
            provider_record_id=evidence.provider_record_id,
            licence_url=evidence.licence_url,
            upstream_licence=evidence.upstream_licence,
            licence_version=evidence.licence_version,
            attribution_text=evidence.attribution_text,
            download_allowed=evidence.download_allowed,
            retrieved_at=evidence.retrieved_at,
            snapshot_sha256=evidence.snapshot_sha256,
            evidence_snapshot=snapshot,
            decided_by=evidence.decided_by,
            decided_at=evidence.decided_at,
            reviewer=evidence.reviewer,
            approved_by=evidence.approved_by,
            approved_at=evidence.approved_at,
            review_notes=evidence.review_notes,
        ),
        changes_notice=CHANGES_NOTICE,
        download_notice=DOWNLOADS_NOTICE,
    )


def _published_track_options() -> tuple[object, ...]:
    return (
        selectinload(Track.artist),
        selectinload(Track.release),
        selectinload(Track.licence),
        selectinload(Track.evidence),
        selectinload(Track.media_assets),
        selectinload(Track.source_record),
    )


async def load_published_track(session: AsyncSession, track_id: UUID) -> Track | None:
    stmt = (
        select(Track)
        .where(Track.id == track_id, Track.status == PUBLISHED)
        .options(*_published_track_options())  # type: ignore[arg-type]
        .execution_options(populate_existing=True)
    )
    return await session.scalar(stmt)


@router.get(
    "/tracks",
    response_model=TrackPage,
    summary="List published tracks",
    description=(
        "Published tracks only. Search (`q`) matches track titles and artist names. Licence "
        "and attribution fields are always included."
    ),
)
async def list_tracks(
    session: DbSession,
    runtime: RuntimeDep,
    q: str | None = Query(default=None, max_length=120, description="Title or artist search."),
    licence: str | None = Query(default=None, max_length=32, description="Licence id filter."),
    artist_id: UUID | None = Query(default=None, description="Artist id filter."),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
) -> TrackPage:
    base = select(Track).join(Artist, Track.artist_id == Artist.id).where(Track.status == PUBLISHED)
    count_stmt = (
        select(func.count())
        .select_from(Track)
        .join(Artist, Track.artist_id == Artist.id)
        .where(Track.status == PUBLISHED)
    )
    if q is not None and q.strip():
        pattern = f"%{escape_like(q.strip())}%"
        condition = or_(
            Track.title.ilike(pattern, escape="\\"), Artist.name.ilike(pattern, escape="\\")
        )
        base = base.where(condition)
        count_stmt = count_stmt.where(condition)
    if licence is not None:
        base = base.where(Track.licence_id == licence)
        count_stmt = count_stmt.where(Track.licence_id == licence)
    if artist_id is not None:
        base = base.where(Track.artist_id == artist_id)
        count_stmt = count_stmt.where(Track.artist_id == artist_id)

    total = int(await session.scalar(count_stmt) or 0)
    stmt = (
        base.options(*_published_track_options())  # type: ignore[arg-type]
        .order_by(Track.published_at.desc(), Track.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    tracks = list((await session.scalars(stmt)).unique().all())
    settings = runtime.settings
    return TrackPage(
        items=[track_summary(track, settings) for track in tracks],
        page=page,
        page_size=page_size,
        total=total,
        pages=page_count(total, page_size),
    )


@router.get(
    "/tracks/{track_id}",
    response_model=TrackDetail,
    summary="Get a published track with licence evidence",
    responses={404: {"description": "Track not found or not published"}},
)
async def get_track(track_id: UUID, session: DbSession, runtime: RuntimeDep) -> TrackDetail:
    track = await load_published_track(session, track_id)
    if track is None:
        raise AppError(
            status_code=404,
            code="track_not_found",
            title="Track not found",
            detail="No published track exists with that id.",
        )
    return track_detail(track, runtime.settings)


@router.get(
    "/artists",
    response_model=ArtistPage,
    summary="List artists with published tracks",
)
async def list_artists(
    session: DbSession,
    q: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
) -> ArtistPage:
    base = (
        select(
            Artist,
            func.count(func.distinct(Track.id)).label("track_count"),
            func.count(func.distinct(Track.release_id)).label("release_count"),
        )
        .join(Track, Track.artist_id == Artist.id)
        .where(Track.status == PUBLISHED)
    )
    count_stmt = (
        select(func.count(func.distinct(Artist.id)))
        .select_from(Artist)
        .join(Track, Track.artist_id == Artist.id)
        .where(Track.status == PUBLISHED)
    )
    if q is not None and q.strip():
        pattern = f"%{escape_like(q.strip())}%"
        base = base.where(Artist.name.ilike(pattern, escape="\\"))
        count_stmt = count_stmt.where(Artist.name.ilike(pattern, escape="\\"))
    total = int(await session.scalar(count_stmt) or 0)
    stmt = (
        base.group_by(Artist.id)
        .order_by(Artist.name, Artist.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await session.execute(stmt)).all()
    return ArtistPage(
        items=[
            ArtistSummary(
                id=artist.id,
                slug=artist.slug,
                name=artist.name,
                track_count=int(track_count),
                release_count=int(release_count),
            )
            for artist, track_count, release_count in rows
        ],
        page=page,
        page_size=page_size,
        total=total,
        pages=page_count(total, page_size),
    )


@router.get(
    "/artists/{artist_id}",
    response_model=ArtistDetail,
    summary="Get an artist with releases and published tracks",
    responses={404: {"description": "Artist not found or has no published tracks"}},
)
async def get_artist(artist_id: UUID, session: DbSession, runtime: RuntimeDep) -> ArtistDetail:
    artist = await session.get(Artist, artist_id)
    if artist is None:
        raise AppError(
            status_code=404,
            code="artist_not_found",
            title="Artist not found",
            detail="No artist exists with that id.",
        )
    settings = runtime.settings
    stmt = (
        select(Track)
        .where(Track.artist_id == artist.id, Track.status == PUBLISHED)
        .options(*_published_track_options())  # type: ignore[arg-type]
        .order_by(Track.published_at.desc(), Track.id)
    )
    tracks = list((await session.scalars(stmt)).unique().all())
    if not tracks:
        raise AppError(
            status_code=404,
            code="artist_not_found",
            title="Artist not found",
            detail="No artist exists with that id.",
        )
    releases_by_id: dict[UUID, Release] = {}
    release_counts: dict[UUID, int] = {}
    for track in tracks:
        releases_by_id.setdefault(track.release.id, track.release)
        release_counts[track.release.id] = release_counts.get(track.release.id, 0) + 1
    release_summaries = [
        _release_summary(release, artist, release_counts.get(release.id, 0))
        for release in sorted(
            releases_by_id.values(), key=lambda item: (item.title.lower(), str(item.id))
        )
    ]
    return ArtistDetail(
        id=artist.id,
        slug=artist.slug,
        name=artist.name,
        track_count=len(tracks),
        release_count=len(release_summaries),
        releases=release_summaries,
        tracks=[track_summary(track, settings) for track in tracks],
    )


def _release_summary(release: Release, artist: Artist, track_count: int) -> ReleaseSummary:
    return ReleaseSummary(
        id=release.id,
        slug=release.slug,
        title=release.title,
        artist=ArtistRef(id=artist.id, slug=artist.slug, name=artist.name),
        artwork_url=release.artwork_url,
        track_count=track_count,
    )


@router.get(
    "/releases",
    response_model=ReleasePage,
    summary="List releases with published tracks",
)
async def list_releases(
    session: DbSession,
    q: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
) -> ReleasePage:
    base = (
        select(Release, Artist, func.count(func.distinct(Track.id)).label("track_count"))
        .join(Artist, Release.artist_id == Artist.id)
        .join(Track, Track.release_id == Release.id)
        .where(Track.status == PUBLISHED)
    )
    count_stmt = (
        select(func.count(func.distinct(Release.id)))
        .select_from(Release)
        .join(Track, Track.release_id == Release.id)
        .where(Track.status == PUBLISHED)
    )
    if q is not None and q.strip():
        pattern = f"%{escape_like(q.strip())}%"
        base = base.where(Release.title.ilike(pattern, escape="\\"))
        count_stmt = count_stmt.where(Release.title.ilike(pattern, escape="\\"))
    total = int(await session.scalar(count_stmt) or 0)
    stmt = (
        base.group_by(Release.id, Artist.id)
        .order_by(Release.title, Release.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await session.execute(stmt)).all()
    return ReleasePage(
        items=[
            _release_summary(release, artist, int(track_count))
            for release, artist, track_count in rows
        ],
        page=page,
        page_size=page_size,
        total=total,
        pages=page_count(total, page_size),
    )


@router.get(
    "/releases/{release_id}",
    response_model=ReleaseDetail,
    summary="Get a release with its published tracks",
    responses={404: {"description": "Release not found or has no published tracks"}},
)
async def get_release(release_id: UUID, session: DbSession, runtime: RuntimeDep) -> ReleaseDetail:
    release = await session.scalar(
        select(Release)
        .where(Release.id == release_id)
        .options(selectinload(Release.artist))
        .execution_options(populate_existing=True)
    )
    if release is None:
        raise AppError(
            status_code=404,
            code="release_not_found",
            title="Release not found",
            detail="No release exists with that id.",
        )
    stmt = (
        select(Track)
        .where(Track.release_id == release.id, Track.status == PUBLISHED)
        .options(*_published_track_options())  # type: ignore[arg-type]
        .order_by(Track.published_at, Track.id)
    )
    tracks = list((await session.scalars(stmt)).unique().all())
    if not tracks:
        raise AppError(
            status_code=404,
            code="release_not_found",
            title="Release not found",
            detail="No release exists with that id.",
        )
    settings = runtime.settings
    base = _release_summary(release, release.artist, len(tracks))
    return ReleaseDetail(
        **base.model_dump(),
        tracks=[track_summary(track, settings) for track in tracks],
    )


@router.get(
    "/licences",
    response_model=LicenceList,
    summary="List allowlisted licences",
    description=(
        "The licences currently on the catalogue allowlist, with streaming, download, and "
        "attribution rules."
    ),
)
async def list_licences(session: DbSession) -> LicenceList:
    rows = list((await session.scalars(select(Licence).order_by(Licence.id))).all())
    return LicenceList(items=[licence_detail(row) for row in rows])


@router.get(
    "/licences/{licence_id}",
    response_model=LicenceDetail,
    summary="Get one allowlisted licence",
    responses={404: {"description": "Licence not found"}},
)
async def get_licence_detail(licence_id: str, session: DbSession) -> LicenceDetail:
    row = await session.get(Licence, licence_id)
    if row is None:
        raise AppError(
            status_code=404,
            code="licence_not_found",
            title="Licence not found",
            detail=f"No licence exists with id '{licence_id}'.",
        )
    return licence_detail(row)
