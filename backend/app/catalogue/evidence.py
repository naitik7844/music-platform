"""Licence evidence snapshots and the licence gate.

The gate is pure: it takes an evidence snapshot and its recorded digest and decides whether the
track may be streamed. Services call it on import and again before publishing; the database
trigger from migration 0001 enforces the same rule for direct SQL writes.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict

from app.catalogue.licences import LICENCE_ALLOWLIST, LicenceDefinition, get_licence
from app.catalogue.sources import (
    APPROVED_SOURCES,
    APPROVED_UPSTREAMS,
    is_https_url,
    url_uses_allowed_host,
)

GATE_VERSION = "licence-gate/1"

CHANGES_NOTICE = (
    "Audio was reformatted for streaming and download: transcoded to AAC-LC HLS renditions and "
    "an AAC download copy. Tags that identify the creator were preserved in the download, and "
    "the licence and attribution travel with the files."
)

DOWNLOADS_NOTICE = (
    "Downloads are offered only when the recorded licence and source terms allow them; the API "
    "re-checks permission at request time."
)

# Openverse licence codes and versions mapped to the allowlist in app.catalogue.licences.
UPSTREAM_LICENCE_MAP: dict[tuple[str, str], str] = {
    ("cc0", "1.0"): "cc0-1.0",
    ("pdm", "1.0"): "pdm-1.0",
    ("by", "4.0"): "cc-by-4.0",
    ("by", "3.0"): "cc-by-3.0",
    ("by-sa", "4.0"): "cc-by-sa-4.0",
}


def normalise_upstream_licence(code: str) -> str:
    return code.strip().lower()


def normalise_version(version: str) -> str:
    cleaned = version.strip().lower()
    if cleaned.startswith("v"):
        cleaned = cleaned[1:]
    return cleaned


def map_upstream_licence(code: str, version: str) -> str | None:
    return UPSTREAM_LICENCE_MAP.get((normalise_upstream_licence(code), normalise_version(version)))


# Creative Commons deed URLs add a localisation suffix, e.g. `/deed.en/` or `/deed.pt-br/`.
_CC_DEED_SUFFIX = re.compile(r"/deed(?:\.[A-Za-z]{2,3}(?:-[A-Za-z0-9]+)?)?$")


def normalise_url(url: str) -> str | None:
    """Normalise an http(s) URL for comparison: https, lower-case host, no trailing slash.

    Localised Creative Commons deed suffixes are removed so that
    `https://creativecommons.org/publicdomain/zero/1.0/deed.en/` compares equal to the
    allowlisted `https://creativecommons.org/publicdomain/zero/1.0/`.
    """
    try:
        parsed = urlsplit(url.strip())
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return None
    port = f":{parsed.port}" if parsed.port not in (None, 80, 443) else ""
    hostname = parsed.hostname.lower()
    path = parsed.path.rstrip("/") or "/"
    if hostname == "creativecommons.org" or hostname.endswith(".creativecommons.org"):
        path = _CC_DEED_SUFFIX.sub("", path) or "/"
    return urlunsplit(("https", f"{hostname}{port}", path, "", ""))


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(payload: bytes | str) -> str:
    data = payload.encode("utf-8") if isinstance(payload, str) else payload
    return hashlib.sha256(data).hexdigest()


class EvidenceSnapshot(BaseModel):
    """The rights statement captured at retrieval time. Stored verbatim in JSONB."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    gate_version: str
    source: str
    upstream_provider: str
    provider_record_id: str
    title: str
    creator: str
    creator_url: str | None
    landing_url: str
    download_url: str
    upstream_licence: str
    upstream_licence_version: str
    upstream_licence_url: str
    mapped_licence_id: str | None
    attribution_text: str
    download_allowed: bool
    retrieved_at: datetime
    raw_sha256: str


def snapshot_digest(snapshot: EvidenceSnapshot) -> str:
    return sha256_hex(canonical_json(snapshot.model_dump(mode="json")))


def snapshot_payload(snapshot: EvidenceSnapshot) -> dict[str, Any]:
    return snapshot.model_dump(mode="json")


def default_attribution(
    *,
    title: str,
    creator: str,
    upstream_licence: str,
    upstream_licence_version: str,
    upstream_licence_url: str,
    licence: LicenceDefinition | None,
) -> str:
    if licence is not None:
        return f'"{title}" by {creator} is licensed under {licence.name} ({licence.url}).'
    return (
        f'"{title}" by {creator}. Licence: {upstream_licence} {upstream_licence_version} '
        f"({upstream_licence_url})."
    )


@dataclass(frozen=True, slots=True)
class EvidenceDraft:
    snapshot: EvidenceSnapshot
    snapshot_sha256: str
    attribution_text: str
    download_allowed: bool
    mapped_licence_id: str | None
    licence: LicenceDefinition | None


def build_evidence(
    *,
    source: str,
    upstream_provider: str,
    provider_record_id: str,
    title: str,
    creator: str,
    creator_url: str | None,
    landing_url: str,
    download_url: str,
    upstream_licence: str,
    upstream_licence_version: str,
    upstream_licence_url: str,
    upstream_attribution: str | None,
    retrieved_at: datetime,
    raw_sha256: str,
) -> EvidenceDraft:
    mapped = map_upstream_licence(upstream_licence, upstream_licence_version)
    licence = get_licence(mapped)
    attribution = (upstream_attribution or "").strip() or default_attribution(
        title=title,
        creator=creator,
        upstream_licence=upstream_licence,
        upstream_licence_version=upstream_licence_version,
        upstream_licence_url=upstream_licence_url,
        licence=licence,
    )
    upstream = APPROVED_UPSTREAMS.get(upstream_provider)
    download_allowed = bool(
        licence is not None
        and licence.allows_download
        and upstream is not None
        and upstream.download_allowed
    )
    snapshot = EvidenceSnapshot(
        gate_version=GATE_VERSION,
        source=source,
        upstream_provider=upstream_provider,
        provider_record_id=provider_record_id,
        title=title,
        creator=creator,
        creator_url=creator_url,
        landing_url=landing_url,
        download_url=download_url,
        upstream_licence=upstream_licence,
        upstream_licence_version=upstream_licence_version,
        upstream_licence_url=upstream_licence_url,
        mapped_licence_id=mapped,
        attribution_text=attribution,
        download_allowed=download_allowed,
        retrieved_at=retrieved_at,
        raw_sha256=raw_sha256,
    )
    return EvidenceDraft(
        snapshot=snapshot,
        snapshot_sha256=snapshot_digest(snapshot),
        attribution_text=attribution,
        download_allowed=download_allowed,
        mapped_licence_id=mapped,
        licence=licence,
    )


@dataclass(frozen=True, slots=True)
class LicenceDecision:
    passed: bool
    licence_id: str | None
    reasons: tuple[str, ...]
    gate_version: str
    checked_at: datetime


def evaluate_gate(
    snapshot: EvidenceSnapshot,
    snapshot_sha256: str,
    *,
    checked_at: datetime | None = None,
) -> LicenceDecision:
    reasons: list[str] = []
    when = checked_at or datetime.now(UTC)

    upstream = APPROVED_UPSTREAMS.get(snapshot.upstream_provider)
    if upstream is None:
        reasons.append(
            f"Upstream provider '{snapshot.upstream_provider}' is not approved for import."
        )
    if snapshot.source not in APPROVED_SOURCES:
        reasons.append(f"Source '{snapshot.source}' is not an approved curation source.")

    mapped = map_upstream_licence(snapshot.upstream_licence, snapshot.upstream_licence_version)
    licence = get_licence(mapped)
    if snapshot.mapped_licence_id != mapped:
        reasons.append("The recorded licence mapping does not match the upstream licence.")
    if licence is None:
        reasons.append(
            f"Licence '{snapshot.upstream_licence} {snapshot.upstream_licence_version}' is not "
            "on the allowlist."
        )
    else:
        if not licence.allows_streaming:
            reasons.append(f"Licence {licence.id} does not allow streaming.")
        if normalise_version(snapshot.upstream_licence_version) != licence.version:
            reasons.append(f"Licence version does not match the allowlisted {licence.id} entry.")
        recorded_url = normalise_url(snapshot.upstream_licence_url)
        if recorded_url is None or recorded_url != normalise_url(licence.url):
            reasons.append(
                f"Licence URL '{snapshot.upstream_licence_url}' does not match the allowlisted "
                f"URL for {licence.id}."
            )

    for field_name in ("source", "upstream_provider", "provider_record_id", "title", "creator"):
        if not str(getattr(snapshot, field_name)).strip():
            reasons.append(f"Evidence is missing the required field '{field_name}'.")

    if not snapshot.raw_sha256.strip():
        reasons.append("Evidence is missing the provider payload digest.")

    if not is_https_url(snapshot.landing_url):
        reasons.append("Source landing URL must be an https URL.")
    elif upstream is not None and not url_uses_allowed_host(
        snapshot.landing_url, upstream.landing_hosts
    ):
        reasons.append("Source landing URL is not on the approved upstream host.")

    if not url_uses_allowed_host(snapshot.download_url, upstream.media_hosts if upstream else ()):
        reasons.append("Audio URL is not on an approved media host for this upstream provider.")

    attribution = snapshot.attribution_text.strip()
    if not attribution:
        reasons.append("Attribution text is required.")
    elif licence is not None and licence.attribution_required:
        if snapshot.creator.casefold() not in attribution.casefold():
            reasons.append(f"Attribution text must name the creator for {licence.id}.")
        allowed_urls = {
            licence.url.rstrip("/").lower(),
            licence.url.replace("https://", "http://", 1).rstrip("/").lower(),
        }
        if not any(candidate in attribution.lower() for candidate in allowed_urls):
            reasons.append(f"Attribution text must include the licence URL for {licence.id}.")

    if snapshot_digest(snapshot) != snapshot_sha256:
        reasons.append("Evidence snapshot hash does not match its contents.")

    if snapshot.download_allowed:
        if licence is None or not licence.allows_download:
            reasons.append("Download permission is recorded for a licence that does not allow it.")
        if upstream is None or not upstream.download_allowed:
            reasons.append(
                "Download permission is recorded for a source whose terms do not allow it."
            )

    return LicenceDecision(
        passed=not reasons,
        licence_id=licence.id if licence is not None else None,
        reasons=tuple(reasons),
        gate_version=GATE_VERSION,
        checked_at=when,
    )


def download_is_permitted(
    *,
    licence: LicenceDefinition | None,
    snapshot: EvidenceSnapshot,
    snapshot_sha256: str,
) -> bool:
    """Runtime check used by download manifests: licence and evidence must both allow it."""
    if licence is None or not licence.allows_download or not snapshot.download_allowed:
        return False
    if licence.id not in {entry.id for entry in LICENCE_ALLOWLIST}:
        return False
    decision = evaluate_gate(snapshot, snapshot_sha256)
    return decision.passed and decision.licence_id == licence.id
