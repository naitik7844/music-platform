"""Catalogue engine: schema, licence/source seed data, and the database publish gate.

Revision ID: 0001
Revises:
Create Date: 2026-12-28

The publish gate is a BEFORE INSERT OR UPDATE trigger on `tracks`. It is the last line of
defence behind the application licence gate: a row cannot be marked `published` unless a
curator-approved, gate-passing licence evidence row exists for the same licence and the
streaming/download media assets are ready. Application code must still flush the evidence
approval before updating the track status.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OPENVERSE_SOURCE_ID = UUID("3f6c1d5a-2a7e-4b6e-9d2e-1a2b3c4d5e6f")
SEED_TIMESTAMP = datetime(2026, 12, 28, tzinfo=UTC)

LICENCES_SEED: list[dict[str, object]] = [
    {
        "id": "cc0-1.0",
        "name": "CC0 1.0 Universal",
        "url": "https://creativecommons.org/publicdomain/zero/1.0/",
        "spdx_id": "CC0-1.0",
        "version": "1.0",
        "allows_streaming": True,
        "allows_download": True,
        "attribution_required": False,
        "share_alike": False,
        "summary": "Public-domain dedication; attribution encouraged, not required.",
    },
    {
        "id": "pdm-1.0",
        "name": "Public Domain Mark 1.0",
        "url": "https://creativecommons.org/publicdomain/mark/1.0/",
        "spdx_id": None,
        "version": "1.0",
        "allows_streaming": True,
        "allows_download": True,
        "attribution_required": False,
        "share_alike": False,
        "summary": "For works already free of known copyright restrictions worldwide.",
    },
    {
        "id": "cc-by-4.0",
        "name": "Creative Commons Attribution 4.0",
        "url": "https://creativecommons.org/licenses/by/4.0/",
        "spdx_id": "CC-BY-4.0",
        "version": "4.0",
        "allows_streaming": True,
        "allows_download": True,
        "attribution_required": True,
        "share_alike": False,
        "summary": "Attribution required; indicate if changes were made.",
    },
    {
        "id": "cc-by-3.0",
        "name": "Creative Commons Attribution 3.0",
        "url": "https://creativecommons.org/licenses/by/3.0/",
        "spdx_id": "CC-BY-3.0",
        "version": "3.0",
        "allows_streaming": True,
        "allows_download": True,
        "attribution_required": True,
        "share_alike": False,
        "summary": "Same obligations as 4.0; older licence version.",
    },
    {
        "id": "cc-by-sa-4.0",
        "name": "Creative Commons Attribution-ShareAlike 4.0",
        "url": "https://creativecommons.org/licenses/by-sa/4.0/",
        "spdx_id": "CC-BY-SA-4.0",
        "version": "4.0",
        "allows_streaming": True,
        "allows_download": True,
        "attribution_required": True,
        "share_alike": True,
        "summary": (
            "Derivatives must carry the same licence; keep the licence and attribution visible."
        ),
    },
]

PUBLISH_GATE_FUNCTION = """
CREATE OR REPLACE FUNCTION enforce_track_publish_gate() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    reasons text[] := ARRAY[]::text[];
    licence_ok boolean;
    evidence_ok boolean;
    missing_assets text[];
BEGIN
    IF NEW.status IS DISTINCT FROM 'published' THEN
        RETURN NEW;
    END IF;

    IF NEW.published_at IS NULL THEN
        reasons := array_append(reasons, 'published_at is required');
    END IF;

    SELECT EXISTS (
        SELECT 1
        FROM licences l
        WHERE l.id = NEW.licence_id
          AND l.allows_streaming
    ) INTO licence_ok;
    IF NOT licence_ok THEN
        reasons := array_append(reasons, 'the track licence does not allow streaming');
    END IF;

    SELECT EXISTS (
        SELECT 1
        FROM licence_evidence e
        WHERE e.track_id = NEW.id
          AND e.licence_id = NEW.licence_id
          AND e.decision = 'passed'
          AND e.approved_at IS NOT NULL
          AND length(btrim(coalesce(e.approved_by, ''))) > 0
          AND e.snapshot_sha256 ~ '^[0-9a-f]{64}$'
          AND e.evidence_snapshot->>'mapped_licence_id' = NEW.licence_id
          AND e.evidence_snapshot->>'gate_version' = 'licence-gate/1'
          AND length(btrim(coalesce(e.evidence_snapshot->>'attribution_text', ''))) > 0
          AND length(btrim(coalesce(e.evidence_snapshot->>'landing_url', ''))) > 0
          AND length(btrim(coalesce(e.evidence_snapshot->>'download_url', ''))) > 0
          AND length(btrim(coalesce(e.evidence_snapshot->>'upstream_licence_url', ''))) > 0
    ) INTO evidence_ok;
    IF NOT evidence_ok THEN
        reasons := array_append(
            reasons,
            'a curator-approved passing licence evidence decision for this licence is required'
        );
    END IF;

    SELECT array_agg(required.kind ORDER BY required.kind)
    INTO missing_assets
    FROM (
        VALUES ('attribution_sidecar'), ('download'), ('hls_master'), ('waveform')
    ) AS required(kind)
    WHERE NOT EXISTS (
        SELECT 1
        FROM media_assets a
        WHERE a.track_id = NEW.id
          AND a.kind = required.kind
          AND a.status = 'ready'
    );
    IF missing_assets IS NOT NULL THEN
        reasons := array_append(
            reasons,
            'ready media assets are required: ' || array_to_string(missing_assets, ', ')
        );
    END IF;

    IF array_length(reasons, 1) > 0 THEN
        RAISE EXCEPTION 'publish gate: %', array_to_string(reasons, '; ')
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;
"""

PUBLISH_GATE_TRIGGER = """
CREATE TRIGGER tracks_publish_gate
BEFORE INSERT OR UPDATE ON tracks
FOR EACH ROW EXECUTE FUNCTION enforce_track_publish_gate();
"""


def upgrade() -> None:
    op.create_table(
        "artists",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=160), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_artists")),
        sa.UniqueConstraint("slug", name=op.f("uq_artists_slug")),
    )
    op.create_table(
        "licences",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("spdx_id", sa.String(length=64), nullable=True),
        sa.Column("version", sa.String(length=16), nullable=False),
        sa.Column("allows_streaming", sa.Boolean(), nullable=False),
        sa.Column("allows_download", sa.Boolean(), nullable=False),
        sa.Column("attribution_required", sa.Boolean(), nullable=False),
        sa.Column("share_alike", sa.Boolean(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_licences")),
    )
    op.create_table(
        "sources",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("api_base_url", sa.Text(), nullable=False),
        sa.Column("terms_url", sa.Text(), nullable=False),
        sa.Column("terms_reviewed_by", sa.String(length=120), nullable=False),
        sa.Column("terms_reviewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attribution_notice", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sources")),
        sa.UniqueConstraint("slug", name=op.f("uq_sources_slug")),
    )
    op.create_table(
        "releases",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("artist_id", sa.Uuid(), nullable=False),
        sa.Column("artwork_url", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["artist_id"],
            ["artists.id"],
            name=op.f("fk_releases_artist_id_artists"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_releases")),
        sa.UniqueConstraint("slug", name=op.f("uq_releases_slug")),
    )
    op.create_table(
        "tracks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("artist_id", sa.Uuid(), nullable=False),
        sa.Column("release_id", sa.Uuid(), nullable=False),
        sa.Column("licence_id", sa.String(length=32), nullable=False),
        sa.Column("attribution_text", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('processing','in_review','published','rejected',"
            "'processing_failed','unpublished')",
            name=op.f("ck_tracks_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["artist_id"],
            ["artists.id"],
            name=op.f("fk_tracks_artist_id_artists"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["licence_id"],
            ["licences.id"],
            name=op.f("fk_tracks_licence_id_licences"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["release_id"],
            ["releases.id"],
            name=op.f("fk_tracks_release_id_releases"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tracks")),
        sa.UniqueConstraint("slug", name=op.f("uq_tracks_slug")),
    )
    op.create_index("ix_tracks_status", "tracks", ["status"], unique=False)
    op.create_table(
        "curator_audit_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("track_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("actor", sa.String(length=120), nullable=False),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["track_id"],
            ["tracks.id"],
            name=op.f("fk_curator_audit_events_track_id_tracks"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_curator_audit_events")),
    )
    op.create_index(
        "ix_curator_audit_events_track_id",
        "curator_audit_events",
        ["track_id"],
        unique=False,
    )
    op.create_table(
        "licence_evidence",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("track_id", sa.Uuid(), nullable=False),
        sa.Column("licence_id", sa.String(length=32), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("gate_version", sa.String(length=64), nullable=False),
        sa.Column("creator_name", sa.String(length=300), nullable=False),
        sa.Column("creator_url", sa.Text(), nullable=True),
        sa.Column("source_slug", sa.String(length=64), nullable=False),
        sa.Column("upstream_provider", sa.String(length=64), nullable=False),
        sa.Column("provider_record_id", sa.String(length=200), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("download_url", sa.Text(), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("licence_url", sa.Text(), nullable=False),
        sa.Column("licence_version", sa.String(length=32), nullable=False),
        sa.Column("upstream_licence", sa.String(length=32), nullable=False),
        sa.Column("attribution_text", sa.Text(), nullable=False),
        sa.Column("download_allowed", sa.Boolean(), nullable=False),
        sa.Column("evidence_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("snapshot_sha256", sa.String(length=64), nullable=False),
        sa.Column("decided_by", sa.String(length=120), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewer", sa.String(length=120), nullable=False),
        sa.Column("approved_by", sa.String(length=120), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "decision IN ('passed','rejected')",
            name=op.f("ck_licence_evidence_decision_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["licence_id"],
            ["licences.id"],
            name=op.f("fk_licence_evidence_licence_id_licences"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["track_id"],
            ["tracks.id"],
            name=op.f("fk_licence_evidence_track_id_tracks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_licence_evidence")),
    )
    op.create_index("ix_licence_evidence_track_id", "licence_evidence", ["track_id"], unique=False)
    op.create_table(
        "media_assets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("track_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("content_type", sa.String(length=120), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=True),
        sa.Column("checksum_sha256", sa.String(length=64), nullable=True),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('original','hls_master','waveform','download','attribution_sidecar')",
            name=op.f("ck_media_assets_kind_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('pending','ready','failed')", name=op.f("ck_media_assets_status_valid")
        ),
        sa.ForeignKeyConstraint(
            ["track_id"],
            ["tracks.id"],
            name=op.f("fk_media_assets_track_id_tracks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_media_assets")),
        sa.UniqueConstraint("track_id", "kind", name="uq_media_assets_track_kind"),
    )
    op.create_table(
        "processing_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("track_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued','running','succeeded','failed')",
            name=op.f("ck_processing_jobs_status_valid"),
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_processing_jobs_attempts_non_negative")),
        sa.CheckConstraint(
            "max_attempts >= 1", name=op.f("ck_processing_jobs_max_attempts_positive")
        ),
        sa.ForeignKeyConstraint(
            ["track_id"],
            ["tracks.id"],
            name=op.f("fk_processing_jobs_track_id_tracks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_processing_jobs")),
    )
    op.create_index("ix_processing_jobs_status", "processing_jobs", ["status"], unique=False)
    op.create_index("ix_processing_jobs_track_id", "processing_jobs", ["track_id"], unique=False)
    op.create_table(
        "source_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("track_id", sa.Uuid(), nullable=True),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("provider_record_id", sa.String(length=200), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("raw_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["sources.id"],
            name=op.f("fk_source_records_source_id_sources"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["track_id"],
            ["tracks.id"],
            name=op.f("fk_source_records_track_id_tracks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_records")),
        sa.UniqueConstraint("source_id", "provider_record_id", name="uq_source_records_provider"),
        sa.UniqueConstraint("track_id", name=op.f("uq_source_records_track_id")),
    )

    licences_table = sa.table(
        "licences",
        sa.column("id", sa.String),
        sa.column("name", sa.String),
        sa.column("url", sa.Text),
        sa.column("spdx_id", sa.String),
        sa.column("version", sa.String),
        sa.column("allows_streaming", sa.Boolean),
        sa.column("allows_download", sa.Boolean),
        sa.column("attribution_required", sa.Boolean),
        sa.column("share_alike", sa.Boolean),
        sa.column("summary", sa.Text),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    op.bulk_insert(
        licences_table,
        [
            {**row, "created_at": SEED_TIMESTAMP, "updated_at": SEED_TIMESTAMP}
            for row in LICENCES_SEED
        ],
    )

    sources_table = sa.table(
        "sources",
        sa.column("id", sa.Uuid),
        sa.column("slug", sa.String),
        sa.column("name", sa.String),
        sa.column("api_base_url", sa.Text),
        sa.column("terms_url", sa.Text),
        sa.column("terms_reviewed_by", sa.String),
        sa.column("terms_reviewed_at", sa.DateTime(timezone=True)),
        sa.column("attribution_notice", sa.Text),
        sa.column("is_active", sa.Boolean),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    op.bulk_insert(
        sources_table,
        [
            {
                "id": OPENVERSE_SOURCE_ID,
                "slug": "openverse",
                "name": "Openverse",
                "api_base_url": "https://api.openverse.org/v1",
                "terms_url": "https://docs.openverse.org/terms_of_service.html",
                "terms_reviewed_by": "Music Platform maintainers",
                "terms_reviewed_at": SEED_TIMESTAMP,
                "attribution_notice": (
                    "Made using Openverse. Not endorsed or certified by Openverse."
                ),
                "is_active": True,
                "created_at": SEED_TIMESTAMP,
                "updated_at": SEED_TIMESTAMP,
            }
        ],
    )

    op.execute(PUBLISH_GATE_FUNCTION)
    op.execute(PUBLISH_GATE_TRIGGER)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS tracks_publish_gate ON tracks")
    op.execute("DROP FUNCTION IF EXISTS enforce_track_publish_gate()")
    op.drop_table("source_records")
    op.drop_index("ix_processing_jobs_track_id", table_name="processing_jobs")
    op.drop_index("ix_processing_jobs_status", table_name="processing_jobs")
    op.drop_table("processing_jobs")
    op.drop_table("media_assets")
    op.drop_index("ix_licence_evidence_track_id", table_name="licence_evidence")
    op.drop_table("licence_evidence")
    op.drop_index("ix_curator_audit_events_track_id", table_name="curator_audit_events")
    op.drop_table("curator_audit_events")
    op.drop_index("ix_tracks_status", table_name="tracks")
    op.drop_table("tracks")
    op.drop_table("releases")
    op.drop_table("sources")
    op.drop_table("licences")
    op.drop_table("artists")
