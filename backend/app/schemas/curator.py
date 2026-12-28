from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from app.catalogue.evidence import EvidenceSnapshot
from app.schemas.catalogue import ArtistRef, LicenceDetail, ReleaseRef


class CuratorSourceInfo(BaseModel):
    slug: str
    name: str
    api_base_url: str
    terms_url: str
    terms_reviewed_by: str
    terms_reviewed_at: datetime
    attribution_notice: str
    licence_search_codes: list[str]
    approved_upstreams: list[str]
    requires_landing_review: bool


class CuratorUpstreamInfo(BaseModel):
    provider: str
    display_name: str
    landing_hosts: list[str]
    media_hosts: list[str]
    download_allowed: bool
    terms_url: str
    review_note: str


class CuratorSourceList(BaseModel):
    items: list[CuratorSourceInfo]
    upstreams: list[CuratorUpstreamInfo]


class CuratorSearchItem(BaseModel):
    provider_record_id: str
    title: str
    creator: str
    creator_url: str | None
    duration_ms: int | None
    upstream_provider: str
    upstream_provider_name: str
    upstream_licence: str
    upstream_licence_version: str
    upstream_licence_url: str
    mapped_licence_id: str | None
    licence_name: str | None
    landing_url: str
    download_url: str
    filetype: str | None
    filesize: int | None
    album_title: str | None
    thumbnail_url: str | None
    raw_sha256: str
    importable: bool
    reasons: list[str]
    already_imported: bool
    imported_track_id: UUID | None


class CuratorSearchResponse(BaseModel):
    source: str
    query: str
    page: int
    page_size: int
    page_count: int
    result_count: int
    items: list[CuratorSearchItem]


class CuratorImportRequest(BaseModel):
    source: str = Field(default="openverse", min_length=1, max_length=64)
    provider_record_id: str = Field(min_length=1, max_length=200)


class CuratorEvidenceInfo(BaseModel):
    id: UUID
    licence_id: str
    decision: str
    reasons: list[str]
    gate_version: str
    creator_name: str
    creator_url: str | None
    source_slug: str
    upstream_provider: str
    provider_record_id: str
    source_url: str
    download_url: str
    retrieved_at: datetime
    licence_url: str
    licence_version: str
    upstream_licence: str
    attribution_text: str
    download_allowed: bool
    evidence_snapshot: EvidenceSnapshot | dict[str, Any]
    snapshot_sha256: str
    decided_by: str
    decided_at: datetime
    reviewer: str
    approved_by: str | None
    approved_at: datetime | None
    review_notes: str | None
    created_at: datetime


class CuratorMediaAssetInfo(BaseModel):
    kind: str
    status: str
    storage_key: str
    content_type: str
    byte_size: int | None
    checksum_sha256: str | None
    metadata: dict[str, Any]


class CuratorJobInfo(BaseModel):
    id: UUID
    track_id: UUID
    kind: str
    status: str
    attempts: int
    max_attempts: int
    error_code: str | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class CuratorAuditInfo(BaseModel):
    id: int
    track_id: UUID | None
    action: str
    actor: str
    detail: dict[str, Any]
    created_at: datetime


class CuratorSourceRecordInfo(BaseModel):
    provider_record_id: str
    source_slug: str
    source_url: str
    payload_sha256: str
    fetched_at: datetime


class CuratorTrackSummary(BaseModel):
    id: UUID
    slug: str
    title: str
    status: str
    status_reason: str | None
    artist_name: str
    release_title: str
    licence_id: str
    duration_seconds: float | None
    attribution_text: str
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None
    latest_job: CuratorJobInfo | None


class CuratorTrackDetail(CuratorTrackSummary):
    artist: ArtistRef
    release: ReleaseRef
    licence: LicenceDetail
    source_record: CuratorSourceRecordInfo | None
    evidence: list[CuratorEvidenceInfo]
    media_assets: list[CuratorMediaAssetInfo]
    jobs: list[CuratorJobInfo]
    audit_events: list[CuratorAuditInfo]


class CuratorTrackPage(BaseModel):
    items: list[CuratorTrackSummary]
    page: int
    page_size: int
    total: int
    pages: int


class CuratorJobPage(BaseModel):
    items: list[CuratorJobInfo]
    page: int
    page_size: int
    total: int
    pages: int


class CuratorApproveRequest(BaseModel):
    notes: str | None = Field(default=None, max_length=2000)


class CuratorRejectRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)


class CuratorUnpublishRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)
