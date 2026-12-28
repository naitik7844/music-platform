"""Approved curation sources and upstream-provider policies.

The narrative version of this register, including the terms review, lives in docs/sources.md.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit


@dataclass(frozen=True, slots=True)
class URLValidation:
    ok: bool
    code: str = ""
    message: str = ""


@dataclass(frozen=True, slots=True)
class UpstreamPolicy:
    provider: str
    display_name: str
    landing_hosts: tuple[str, ...]
    media_hosts: tuple[str, ...]
    download_allowed: bool
    terms_url: str
    review_note: str


WIKIMEDIA_AUDIO = UpstreamPolicy(
    provider="wikimedia_audio",
    display_name="Wikimedia Commons",
    landing_hosts=("commons.wikimedia.org",),
    media_hosts=("upload.wikimedia.org",),
    download_allowed=True,
    terms_url="https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia",
    review_note=(
        "Files on Wikimedia Commons carry a per-file licence and attribution history. Curators "
        "must open the Commons file page and confirm the licence and author before approving."
    ),
)

APPROVED_UPSTREAMS: dict[str, UpstreamPolicy] = {
    WIKIMEDIA_AUDIO.provider: WIKIMEDIA_AUDIO,
}


@dataclass(frozen=True, slots=True)
class SourcePolicy:
    slug: str
    name: str
    api_base_url: str
    terms_url: str
    terms_reviewed_by: str
    terms_reviewed_at: datetime
    attribution_notice: str
    licence_search_codes: tuple[str, ...]
    approved_upstreams: tuple[str, ...]
    requires_landing_review: bool


OPENVERSE = SourcePolicy(
    slug="openverse",
    name="Openverse",
    api_base_url="https://api.openverse.org/v1",
    terms_url="https://docs.openverse.org/terms_of_service.html",
    terms_reviewed_by="Music Platform maintainers",
    terms_reviewed_at=datetime(2026, 12, 28, tzinfo=UTC),
    attribution_notice="Made using Openverse. Not endorsed or certified by Openverse.",
    licence_search_codes=("cc0", "pdm", "by", "by-sa"),
    approved_upstreams=("wikimedia_audio",),
    requires_landing_review=True,
)

APPROVED_SOURCES: dict[str, SourcePolicy] = {OPENVERSE.slug: OPENVERSE}


def host_matches(hostname: str | None, allowed: tuple[str, ...]) -> bool:
    if not hostname:
        return False
    host = hostname.rstrip(".").lower()
    return any(host == candidate or host.endswith(f".{candidate}") for candidate in allowed)


def parsed_host(url: str) -> tuple[str, str | None, int | None] | None:
    """Return (scheme, hostname, port) for an absolute URL, or None when malformed."""
    try:
        parsed = urlsplit(url.strip())
        return parsed.scheme.lower(), parsed.hostname, parsed.port
    except ValueError:
        return None


def is_https_url(url: str) -> bool:
    parsed = parsed_host(url)
    if parsed is None:
        return False
    scheme, hostname, port = parsed
    return scheme == "https" and bool(hostname) and port in (None, 443)


def url_uses_allowed_host(url: str, allowed: tuple[str, ...]) -> bool:
    parsed = parsed_host(url)
    if parsed is None:
        return False
    scheme, hostname, port = parsed
    return scheme == "https" and port in (None, 443) and host_matches(hostname, allowed)


def get_source(source_slug: str) -> SourcePolicy | None:
    return APPROVED_SOURCES.get(source_slug)


def get_upstream(provider: str) -> UpstreamPolicy | None:
    return APPROVED_UPSTREAMS.get(provider)
