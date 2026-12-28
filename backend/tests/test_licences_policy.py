import re
from pathlib import Path

from app.catalogue.licences import LICENCE_ALLOWLIST, LICENCES_BY_ID
from app.catalogue.sources import APPROVED_SOURCES, APPROVED_UPSTREAMS, OPENVERSE

DOCS = Path(__file__).resolve().parents[2] / "docs"
ROW_RE = re.compile(r"^\|\s*([^|]+?)\s*\|\s*`([^`]+)`\s*\|\s*(Yes|No)\s*\|\s*(Yes|No)\s*\|")


def allowlist_table_rows() -> list[tuple[str, str, bool, bool]]:
    text = (DOCS / "licensing-policy.md").read_text(encoding="utf-8")
    start = text.index("## Licence allowlist")
    end = text.index("## Approved sources")
    rows: list[tuple[str, str, bool, bool]] = []
    for line in text[start:end].splitlines():
        match = ROW_RE.match(line.strip())
        if match:
            name, identifier, streaming, download = match.groups()
            rows.append((name, identifier, streaming == "Yes", download == "Yes"))
    return rows


def test_code_allowlist_matches_the_policy_document() -> None:
    rows = allowlist_table_rows()

    assert [identifier for _, identifier, _, _ in rows] == [
        licence.id for licence in LICENCE_ALLOWLIST
    ]
    for name, identifier, streaming, download in rows:
        licence = LICENCES_BY_ID[identifier]
        assert licence.name == name, identifier
        assert licence.allows_streaming is streaming, identifier
        assert licence.allows_download is download, identifier


def test_allowlist_flags_follow_licence_obligations() -> None:
    for licence in LICENCE_ALLOWLIST:
        assert licence.allows_streaming, licence.id
        if licence.id.startswith("cc-by"):
            assert licence.attribution_required, licence.id
            assert "Attribution" in licence.name
        else:
            assert not licence.attribution_required, licence.id
        assert licence.share_alike is (licence.id == "cc-by-sa-4.0"), licence.id
        assert licence.url.startswith("https://creativecommons.org/"), licence.id


def test_every_allowlisted_licence_is_reachable_from_an_upstream_mapping() -> None:
    from app.catalogue.evidence import UPSTREAM_LICENCE_MAP

    assert set(UPSTREAM_LICENCE_MAP.values()) == set(LICENCES_BY_ID)


def test_openverse_source_register_is_present_in_sources_doc() -> None:
    policy = APPROVED_SOURCES[OPENVERSE.slug]
    text = (DOCS / "sources.md").read_text(encoding="utf-8")

    assert policy.terms_url in text
    assert policy.attribution_notice in text
    assert OPENVERSE.api_base_url in text
    assert "Wikimedia Commons" in text
    assert "Jamendo" in text and "Freesound" in text
    for upstream in APPROVED_UPSTREAMS.values():
        assert upstream.provider in text
        assert upstream.terms_url in text
