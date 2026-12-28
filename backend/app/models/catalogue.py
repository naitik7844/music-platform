from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, utcnow


class TrackStatus(StrEnum):
    PROCESSING = "processing"
    IN_REVIEW = "in_review"
    PUBLISHED = "published"
    REJECTED = "rejected"
    PROCESSING_FAILED = "processing_failed"
    UNPUBLISHED = "unpublished"


TRACK_STATUSES = tuple(status.value for status in TrackStatus)


class EvidenceDecision(StrEnum):
    PASSED = "passed"
    REJECTED = "rejected"


class MediaAssetKind(StrEnum):
    ORIGINAL = "original"
    HLS_MASTER = "hls_master"
    WAVEFORM = "waveform"
    DOWNLOAD = "download"
    ATTRIBUTION_SIDECAR = "attribution_sidecar"


MEDIA_ASSET_KINDS = tuple(kind.value for kind in MediaAssetKind)


class MediaAssetStatus(StrEnum):
    PENDING = "pending"
    READY = "ready"
    FAILED = "failed"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Source(TimestampMixin, Base):
    __tablename__ = "sources"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    api_base_url: Mapped[str] = mapped_column(Text, nullable=False)
    terms_url: Mapped[str] = mapped_column(Text, nullable=False)
    terms_reviewed_by: Mapped[str] = mapped_column(String(120), nullable=False)
    terms_reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attribution_notice: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    records: Mapped[list[SourceRecord]] = relationship(back_populates="source")


class Licence(TimestampMixin, Base):
    __tablename__ = "licences"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    spdx_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    version: Mapped[str] = mapped_column(String(16), nullable=False)
    allows_streaming: Mapped[bool] = mapped_column(Boolean, nullable=False)
    allows_download: Mapped[bool] = mapped_column(Boolean, nullable=False)
    attribution_required: Mapped[bool] = mapped_column(Boolean, nullable=False)
    share_alike: Mapped[bool] = mapped_column(Boolean, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)


class Artist(TimestampMixin, Base):
    __tablename__ = "artists"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    slug: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(300), nullable=False)

    releases: Mapped[list[Release]] = relationship(back_populates="artist")
    tracks: Mapped[list[Track]] = relationship(back_populates="artist")


class Release(TimestampMixin, Base):
    __tablename__ = "releases"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    slug: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    artist_id: Mapped[UUID] = mapped_column(
        ForeignKey("artists.id", ondelete="RESTRICT"), nullable=False
    )
    artwork_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    artist: Mapped[Artist] = relationship(back_populates="releases")
    tracks: Mapped[list[Track]] = relationship(back_populates="release")


class Track(TimestampMixin, Base):
    __tablename__ = "tracks"
    __table_args__ = (
        CheckConstraint(
            "status IN ('processing','in_review','published','rejected',"
            "'processing_failed','unpublished')",
            name="status_valid",
        ),
        Index("ix_tracks_status", "status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    slug: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    artist_id: Mapped[UUID] = mapped_column(
        ForeignKey("artists.id", ondelete="RESTRICT"), nullable=False
    )
    release_id: Mapped[UUID] = mapped_column(
        ForeignKey("releases.id", ondelete="RESTRICT"), nullable=False
    )
    licence_id: Mapped[str] = mapped_column(
        ForeignKey("licences.id", ondelete="RESTRICT"), nullable=False
    )
    attribution_text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default=TrackStatus.PROCESSING)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    artist: Mapped[Artist] = relationship(back_populates="tracks")
    release: Mapped[Release] = relationship(back_populates="tracks")
    licence: Mapped[Licence] = relationship()
    source_record: Mapped[SourceRecord | None] = relationship(
        back_populates="track", uselist=False, cascade="all, delete-orphan"
    )
    evidence: Mapped[list[LicenceEvidence]] = relationship(
        back_populates="track",
        cascade="all, delete-orphan",
        order_by="LicenceEvidence.created_at",
    )
    media_assets: Mapped[list[MediaAsset]] = relationship(
        back_populates="track", cascade="all, delete-orphan", order_by="MediaAsset.kind"
    )
    processing_jobs: Mapped[list[ProcessingJob]] = relationship(
        back_populates="track",
        cascade="all, delete-orphan",
        order_by="ProcessingJob.created_at",
    )
    audit_events: Mapped[list[CuratorAuditEvent]] = relationship(
        back_populates="track", order_by="CuratorAuditEvent.id"
    )


class SourceRecord(Base):
    __tablename__ = "source_records"
    __table_args__ = (
        UniqueConstraint("source_id", "provider_record_id", name="uq_source_records_provider"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    track_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("tracks.id", ondelete="CASCADE"), nullable=True, unique=True
    )
    source_id: Mapped[UUID] = mapped_column(
        ForeignKey("sources.id", ondelete="RESTRICT"), nullable=False
    )
    provider_record_id: Mapped[str] = mapped_column(String(200), nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    source: Mapped[Source] = relationship(back_populates="records")
    track: Mapped[Track | None] = relationship(back_populates="source_record")


class LicenceEvidence(Base):
    __tablename__ = "licence_evidence"
    __table_args__ = (
        CheckConstraint("decision IN ('passed','rejected')", name="decision_valid"),
        Index("ix_licence_evidence_track_id", "track_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    track_id: Mapped[UUID] = mapped_column(
        ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False
    )
    licence_id: Mapped[str] = mapped_column(
        ForeignKey("licences.id", ondelete="RESTRICT"), nullable=False
    )
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    reasons: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    gate_version: Mapped[str] = mapped_column(String(64), nullable=False)
    creator_name: Mapped[str] = mapped_column(String(300), nullable=False)
    creator_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_slug: Mapped[str] = mapped_column(String(64), nullable=False)
    upstream_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_record_id: Mapped[str] = mapped_column(String(200), nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    download_url: Mapped[str] = mapped_column(Text, nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    licence_url: Mapped[str] = mapped_column(Text, nullable=False)
    licence_version: Mapped[str] = mapped_column(String(32), nullable=False)
    upstream_licence: Mapped[str] = mapped_column(String(32), nullable=False)
    attribution_text: Mapped[str] = mapped_column(Text, nullable=False)
    download_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evidence_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    snapshot_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    decided_by: Mapped[str] = mapped_column(String(120), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reviewer: Mapped[str] = mapped_column(String(120), nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    track: Mapped[Track] = relationship(back_populates="evidence")
    licence: Mapped[Licence] = relationship()


class MediaAsset(TimestampMixin, Base):
    __tablename__ = "media_assets"
    __table_args__ = (
        UniqueConstraint("track_id", "kind", name="uq_media_assets_track_kind"),
        CheckConstraint(
            "kind IN ('original','hls_master','waveform','download','attribution_sidecar')",
            name="kind_valid",
        ),
        CheckConstraint("status IN ('pending','ready','failed')", name="status_valid"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    track_id: Mapped[UUID] = mapped_column(
        ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=MediaAssetStatus.PENDING
    )
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False)
    byte_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    asset_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, default=dict
    )

    track: Mapped[Track] = relationship(back_populates="media_assets")


class ProcessingJob(TimestampMixin, Base):
    __tablename__ = "processing_jobs"
    __table_args__ = (
        CheckConstraint("status IN ('queued','running','succeeded','failed')", name="status_valid"),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        CheckConstraint("max_attempts >= 1", name="max_attempts_positive"),
        Index("ix_processing_jobs_track_id", "track_id"),
        Index("ix_processing_jobs_status", "status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    track_id: Mapped[UUID] = mapped_column(
        ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False, default="media_pipeline")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=JobStatus.QUEUED)
    attempts: Mapped[int] = mapped_column(nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(nullable=False, default=2)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    track: Mapped[Track] = relationship(back_populates="processing_jobs")


class CuratorAuditEvent(Base):
    __tablename__ = "curator_audit_events"
    __table_args__ = (Index("ix_curator_audit_events_track_id", "track_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    track_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("tracks.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    actor: Mapped[str] = mapped_column(String(120), nullable=False)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    track: Mapped[Track | None] = relationship(back_populates="audit_events")
