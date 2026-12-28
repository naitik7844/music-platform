"""Public media delivery for published tracks: HLS playlists/segments, waveform, attribution,
and the licence-gated download manifest.

The bucket stays private. Playlists and the small text/JSON derivatives are served by the API
(same origin as the rest of the catalogue); audio segments and download files are served
through short-lived presigned object-storage URLs. Every request re-checks that the track is
published, and downloads additionally re-run the licence permission check.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbSession, RuntimeDep
from app.api.v1.catalogue import approved_evidence, load_published_track, snapshot_for
from app.catalogue.evidence import CHANGES_NOTICE, download_is_permitted
from app.catalogue.licences import get_licence
from app.catalogue.slugs import slugify
from app.catalogue.sources import APPROVED_SOURCES
from app.core.errors import AppError
from app.core.runtime import Runtime
from app.core.storage import ObjectNotFound, StorageError
from app.models.catalogue import MediaAsset, MediaAssetKind, MediaAssetStatus, Track
from app.schemas.catalogue import (
    DownloadFile,
    DownloadManifest,
    LicenceDetail,
)

router = APIRouter(tags=["media"])

HLS_MEDIA_TYPE = "application/vnd.apple.mpegurl"


def _track_not_found() -> AppError:
    return AppError(
        status_code=404,
        code="track_not_found",
        title="Track not found",
        detail="No published track exists with that id.",
    )


def _media_not_found(detail: str = "The requested media file is not available.") -> AppError:
    return AppError(status_code=404, code="media_not_found", title="Media not found", detail=detail)


def _ready_asset(track: Track, kind: MediaAssetKind) -> MediaAsset | None:
    return next(
        (
            asset
            for asset in track.media_assets
            if asset.kind == kind.value and asset.status == MediaAssetStatus.READY.value
        ),
        None,
    )


async def _published_track_or_404(session: AsyncSession, track_id: UUID) -> Track:
    track = await load_published_track(session, track_id)
    if track is None:
        raise _track_not_found()
    return track


async def read_object(runtime: Runtime, key: str) -> bytes:
    try:
        return await runtime.storage.get_object(key=key)
    except ObjectNotFound as exc:
        raise _media_not_found() from exc
    except StorageError as exc:
        raise AppError(
            status_code=503,
            code="storage_unavailable",
            title="Object storage unavailable",
            detail="Media storage is unavailable right now. Try again shortly.",
        ) from exc


async def presign(runtime: Runtime, key: str) -> str:
    try:
        return await runtime.storage.presigned_get_url(
            key=key, expires_in=runtime.settings.media_presign_ttl_seconds
        )
    except StorageError as exc:
        raise AppError(
            status_code=503,
            code="storage_unavailable",
            title="Object storage unavailable",
            detail="Media storage is unavailable right now. Try again shortly.",
        ) from exc


@router.get(
    "/media/tracks/{track_id}/hls/{file_path:path}",
    summary="Fetch an HLS playlist or redirect to a signed segment",
    description=(
        "Only published tracks are served. `.m3u8` playlists are returned directly with relative "
        "URIs so rendition and segment paths resolve back through this API; `.ts` segments "
        "redirect (302) to a short-lived presigned object-storage URL."
    ),
    responses={
        200: {"content": {"application/vnd.apple.mpegurl": {}}, "description": "HLS playlist"},
        302: {"description": "Redirect to a short-lived presigned segment URL"},
        404: {"description": "Track or media file not found"},
    },
)
async def get_hls_file(
    track_id: UUID, file_path: str, session: DbSession, runtime: RuntimeDep
) -> Response:
    track = await _published_track_or_404(session, track_id)
    asset = _ready_asset(track, MediaAssetKind.HLS_MASTER)
    if asset is None:
        raise _media_not_found("This track has no processed streaming renditions.")
    files = asset.asset_metadata.get("files", [])
    allowed_paths = {
        str(entry.get("path")) for entry in files if isinstance(entry, dict) and entry.get("path")
    }
    if file_path not in allowed_paths:
        raise _media_not_found()
    storage_key = f"tracks/{track_id}/hls/{file_path}"
    if file_path.endswith(".m3u8"):
        content = await read_object(runtime, storage_key)
        return Response(
            content=content,
            media_type=HLS_MEDIA_TYPE,
            headers={"Cache-Control": "private, max-age=30"},
        )
    url = await presign(runtime, storage_key)
    return RedirectResponse(
        url=url,
        status_code=302,
        headers={"Cache-Control": "private, max-age=30"},
    )


@router.get(
    "/media/tracks/{track_id}/waveform.json",
    summary="Get the waveform peaks JSON for a published track",
    responses={200: {"content": {"application/json": {}}}, 404: {"description": "Not found"}},
)
async def get_waveform(track_id: UUID, session: DbSession, runtime: RuntimeDep) -> Response:
    track = await _published_track_or_404(session, track_id)
    asset = _ready_asset(track, MediaAssetKind.WAVEFORM)
    if asset is None:
        raise _media_not_found("This track has no waveform.")
    content = await read_object(runtime, asset.storage_key)
    return Response(
        content=content,
        media_type="application/json",
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.get(
    "/media/tracks/{track_id}/attribution.txt",
    summary="Get the plain-text attribution and licence sidecar for a published track",
    responses={200: {"content": {"text/plain": {}}}, 404: {"description": "Not found"}},
)
async def get_attribution(track_id: UUID, session: DbSession, runtime: RuntimeDep) -> Response:
    track = await _published_track_or_404(session, track_id)
    asset = _ready_asset(track, MediaAssetKind.ATTRIBUTION_SIDECAR)
    if asset is None:
        raise _media_not_found("This track has no attribution sidecar.")
    content = await read_object(runtime, asset.storage_key)
    return Response(
        content=content,
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.get(
    "/tracks/{track_id}/download",
    response_model=DownloadManifest,
    summary="Get the licence-gated download manifest for a published track",
    description=(
        "Returns short-lived signed URLs for the AAC download copy and its attribution sidecar, "
        "plus the licence and attribution record. Permission is re-checked on every request: "
        "tracks whose licence or evidence does not allow downloads return 403."
    ),
    responses={
        403: {"description": "The recorded licence or evidence does not permit downloads"},
        404: {"description": "Track not found or not published"},
    },
)
async def get_download_manifest(
    track_id: UUID, session: DbSession, runtime: RuntimeDep, response: Response
) -> DownloadManifest:
    track = await _published_track_or_404(session, track_id)
    evidence = approved_evidence(track)
    snapshot = snapshot_for(evidence) if evidence is not None else None
    licence_definition = get_licence(track.licence_id)
    permitted = (
        evidence is not None
        and snapshot is not None
        and download_is_permitted(
            licence=licence_definition,
            snapshot=snapshot,
            snapshot_sha256=evidence.snapshot_sha256,
        )
    )
    if not permitted or evidence is None or snapshot is None:
        raise AppError(
            status_code=403,
            code="download_not_permitted",
            title="Download not permitted",
            detail=(
                "The recorded licence or licence evidence does not permit downloads for this track."
            ),
        )
    download_asset = _ready_asset(track, MediaAssetKind.DOWNLOAD)
    sidecar_asset = _ready_asset(track, MediaAssetKind.ATTRIBUTION_SIDECAR)
    if download_asset is None or sidecar_asset is None:
        raise _media_not_found("No download copy is available for this track.")

    settings = runtime.settings
    ttl = settings.media_presign_ttl_seconds
    audio_url = await presign(runtime, download_asset.storage_key)
    sidecar_url = await presign(runtime, sidecar_asset.storage_key)
    policy = APPROVED_SOURCES.get(evidence.source_slug)
    filename = (
        slugify(f"{track.artist.name} - {track.title}", max_length=100, fallback="track") + ".m4a"
    )
    response.headers["Cache-Control"] = "no-store"
    return DownloadManifest(
        track_id=track.id,
        title=track.title,
        artist=track.artist.name,
        licence=LicenceDetail(
            id=track.licence.id,
            name=track.licence.name,
            url=track.licence.url,
            attribution_required=track.licence.attribution_required,
            share_alike=track.licence.share_alike,
            allows_streaming=track.licence.allows_streaming,
            allows_download=track.licence.allows_download,
            spdx_id=track.licence.spdx_id,
            version=track.licence.version,
            summary=track.licence.summary,
        ),
        attribution_text=evidence.attribution_text,
        changes_notice=CHANGES_NOTICE,
        source_url=evidence.source_url,
        source_name=policy.name if policy is not None else evidence.source_slug,
        attribution_notice=policy.attribution_notice if policy is not None else "",
        audio=DownloadFile(
            url=audio_url,
            filename=filename,
            content_type=download_asset.content_type,
            byte_size=download_asset.byte_size,
            sha256=download_asset.checksum_sha256,
            expires_in_seconds=ttl,
        ),
        attribution_file=DownloadFile(
            url=sidecar_url,
            filename="ATTRIBUTION.txt",
            content_type=sidecar_asset.content_type,
            byte_size=sidecar_asset.byte_size,
            sha256=sidecar_asset.checksum_sha256,
            expires_in_seconds=ttl,
        ),
    )
