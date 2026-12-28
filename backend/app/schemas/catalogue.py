from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.catalogue.evidence import EvidenceSnapshot


class ArtistRef(BaseModel):
    id: UUID
    slug: str
    name: str


class ReleaseRef(BaseModel):
    id: UUID
    slug: str
    title: str


class LicenceSummary(BaseModel):
    id: str
    name: str
    url: str
    attribution_required: bool
    share_alike: bool
    allows_streaming: bool
    allows_download: bool


class LicenceDetail(LicenceSummary):
    spdx_id: str | None
    version: str
    summary: str


class LicenceList(BaseModel):
    items: list[LicenceDetail]


class TrackSummary(BaseModel):
    id: UUID
    slug: str
    title: str
    artist: ArtistRef
    release: ReleaseRef
    licence: LicenceSummary
    attribution_text: str
    duration_seconds: float | None
    published_at: datetime
    stream_url: str = Field(description="HLS master playlist path on this API.")
    waveform_url: str = Field(description="Waveform peaks JSON path on this API.")
    download_url: str = Field(description="Licence-gated download manifest path on this API.")
    download_allowed: bool = Field(
        description="True only when both the licence and the stored evidence allow downloads."
    )


class TrackProvenance(BaseModel):
    source: str
    source_name: str
    upstream_provider: str
    upstream_provider_name: str
    provider_record_id: str
    landing_url: str
    retrieved_at: datetime


class TrackEvidence(BaseModel):
    licence_id: str
    decision: str
    gate_version: str
    creator_name: str
    creator_url: str | None
    source_slug: str
    source_url: str
    upstream_provider: str
    provider_record_id: str
    licence_url: str
    upstream_licence: str
    licence_version: str
    attribution_text: str
    download_allowed: bool
    retrieved_at: datetime
    snapshot_sha256: str
    evidence_snapshot: EvidenceSnapshot
    decided_by: str
    decided_at: datetime
    reviewer: str
    approved_by: str | None
    approved_at: datetime | None
    review_notes: str | None


class TrackDetail(TrackSummary):
    provenance: TrackProvenance
    evidence: TrackEvidence
    changes_notice: str
    download_notice: str


class TrackPage(BaseModel):
    items: list[TrackSummary]
    page: int
    page_size: int
    total: int
    pages: int


class ArtistSummary(BaseModel):
    id: UUID
    slug: str
    name: str
    track_count: int
    release_count: int


class ArtistDetail(ArtistSummary):
    releases: list["ReleaseSummary"]
    tracks: list[TrackSummary]


class ArtistPage(BaseModel):
    items: list[ArtistSummary]
    page: int
    page_size: int
    total: int
    pages: int


class ReleaseSummary(BaseModel):
    id: UUID
    slug: str
    title: str
    artist: ArtistRef
    artwork_url: str | None
    track_count: int


class ReleaseDetail(ReleaseSummary):
    tracks: list[TrackSummary]


class ReleasePage(BaseModel):
    items: list[ReleaseSummary]
    page: int
    page_size: int
    total: int
    pages: int


class DownloadFile(BaseModel):
    url: str
    filename: str
    content_type: str
    byte_size: int | None
    sha256: str | None
    expires_in_seconds: int


ArtistDetail.model_rebuild()


class DownloadManifest(BaseModel):
    track_id: UUID
    title: str
    artist: str
    licence: LicenceDetail
    attribution_text: str
    changes_notice: str
    source_url: str
    source_name: str
    attribution_notice: str
    audio: DownloadFile
    attribution_file: DownloadFile
