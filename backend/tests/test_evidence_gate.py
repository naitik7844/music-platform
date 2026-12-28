from datetime import UTC, datetime

import pytest

from app.catalogue.evidence import (
    GATE_VERSION,
    EvidenceSnapshot,
    build_evidence,
    download_is_permitted,
    evaluate_gate,
    map_upstream_licence,
    normalise_url,
    snapshot_digest,
)
from app.catalogue.licences import LicenceDefinition, get_licence
from tests.factories import FIXED_TIME, cc0_payload, openverse_payload, provider_audio_from_payload


def draft_from_payload(payload: dict[str, object]) -> tuple[EvidenceSnapshot, str]:
    audio = provider_audio_from_payload(payload)
    draft = build_evidence(
        source=audio.source,
        upstream_provider=audio.upstream_provider,
        provider_record_id=audio.provider_record_id,
        title=audio.title,
        creator=audio.creator,
        creator_url=audio.creator_url,
        landing_url=audio.landing_url,
        download_url=audio.download_url,
        upstream_licence=audio.upstream_licence,
        upstream_licence_version=audio.upstream_licence_version,
        upstream_licence_url=audio.upstream_licence_url,
        upstream_attribution=audio.upstream_attribution,
        retrieved_at=audio.fetched_at,
        raw_sha256=audio.raw_sha256,
    )
    return draft.snapshot, draft.snapshot_sha256


def test_valid_cc_by_record_passes_the_gate() -> None:
    snapshot, digest = draft_from_payload(openverse_payload())
    decision = evaluate_gate(snapshot, digest)

    assert decision.passed is True
    assert decision.reasons == ()
    assert decision.licence_id == "cc-by-4.0"
    assert decision.gate_version == GATE_VERSION
    assert snapshot.download_allowed is True
    assert "Test Composer" in snapshot.attribution_text
    assert "https://creativecommons.org/licenses/by/4.0/" in snapshot.attribution_text


def test_cc0_record_with_localised_deed_url_passes_the_gate() -> None:
    snapshot, digest = draft_from_payload(cc0_payload())

    assert snapshot.mapped_licence_id == "cc0-1.0"
    decision = evaluate_gate(snapshot, digest)
    assert decision.passed is True, decision.reasons
    assert decision.licence_id == "cc0-1.0"


@pytest.mark.parametrize(
    ("payload", "expected_reason"),
    [
        (
            openverse_payload(source="freesound", provider="freesound"),
            "Upstream provider 'freesound' is not approved",
        ),
        (
            openverse_payload(provider="jamendo", source="jamendo"),
            "Upstream provider 'jamendo' is not approved",
        ),
        (
            openverse_payload(
                license="by-sa",
                license_version="3.0",
                license_url="https://creativecommons.org/licenses/by-sa/3.0/",
            ),
            "is not on the allowlist",
        ),
        (
            openverse_payload(
                license="by-nc",
                license_version="4.0",
                license_url="https://creativecommons.org/licenses/by-nc/4.0/",
            ),
            "is not on the allowlist",
        ),
        (
            openverse_payload(
                license="by",
                license_version="2.0",
                license_url="https://creativecommons.org/licenses/by/2.0/",
            ),
            "is not on the allowlist",
        ),
        (
            openverse_payload(foreign_landing_url="https://example.com/audio/1"),
            "not on the approved upstream host",
        ),
        (
            openverse_payload(
                foreign_landing_url="http://commons.wikimedia.org/wiki/File:Test_Tone.ogg"
            ),
            "landing URL must be an https URL",
        ),
        (
            openverse_payload(url="https://upload.wikimedia.org.evil.example/Test_Tone.ogg"),
            "Audio URL is not on an approved media host",
        ),
        (
            openverse_payload(url="https://commons.wikimedia.org/wiki/File:Test_Tone.ogg"),
            "Audio URL is not on an approved media host",
        ),
        (
            openverse_payload(url="http://upload.wikimedia.org/Test_Tone.ogg"),
            "Audio URL is not on an approved media host",
        ),
        (openverse_payload(creator="Somebody Else"), "Attribution text must name the creator"),
        (openverse_payload(creator=""), "missing the required field 'creator'"),
        (openverse_payload(title=""), "missing the required field 'title'"),
        (
            openverse_payload(attribution="Test Tone by Test Composer"),
            "Attribution text must include the licence URL",
        ),
        (
            openverse_payload(license_url="https://creativecommons.org/licenses/by/3.0/"),
            "does not match the allowlisted URL",
        ),
    ],
)
def test_gate_rejects_incomplete_or_unapproved_evidence(
    payload: dict[str, object], expected_reason: str
) -> None:
    snapshot, digest = draft_from_payload(payload)
    decision = evaluate_gate(snapshot, digest)

    assert decision.passed is False
    assert any(expected_reason in reason for reason in decision.reasons), decision.reasons


def test_gate_rejects_tampered_snapshot_or_digest() -> None:
    snapshot, digest = draft_from_payload(openverse_payload())
    edited = snapshot.model_copy(update={"title": "Different Title"})
    decision = evaluate_gate(edited, digest)

    assert decision.passed is False
    assert "Evidence snapshot hash does not match its contents." in decision.reasons

    forged_digest = evaluate_gate(snapshot, "0" * 64)
    assert forged_digest.passed is False
    assert "Evidence snapshot hash does not match its contents." in forged_digest.reasons

    unknown_source = snapshot.model_copy(update={"source": "freesound"})
    source_decision = evaluate_gate(unknown_source, snapshot_digest(unknown_source))
    assert "Source 'freesound' is not an approved curation source." in source_decision.reasons


def test_gate_rejects_mismatched_mapping_and_missing_payload_digest() -> None:
    snapshot, _ = draft_from_payload(
        openverse_payload(
            license="by-sa",
            license_version="3.0",
            license_url="https://creativecommons.org/licenses/by-sa/3.0/",
        )
    )
    tampered = snapshot.model_copy(update={"mapped_licence_id": "cc-by-sa-4.0"})
    decision = evaluate_gate(tampered, snapshot_digest(tampered))
    assert "The recorded licence mapping does not match the upstream licence." in decision.reasons

    no_digest = snapshot.model_copy(update={"raw_sha256": "", "mapped_licence_id": None})
    decision = evaluate_gate(no_digest, snapshot_digest(no_digest))
    assert "Evidence is missing the provider payload digest." in decision.reasons


def test_upstream_licence_mapping_normalises_case_and_version_prefix() -> None:
    assert map_upstream_licence(" BY ", "v4.0") == "cc-by-4.0"
    assert map_upstream_licence("by-sa", "4.0") == "cc-by-sa-4.0"
    assert map_upstream_licence("pdm", "1.0") == "pdm-1.0"
    assert map_upstream_licence("by-sa", "2.0") is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "https://creativecommons.org/publicdomain/zero/1.0/deed.en/",
            "https://creativecommons.org/publicdomain/zero/1.0",
        ),
        (
            "http://CreativeCommons.org/licenses/by/4.0/deed.pt-br",
            "https://creativecommons.org/licenses/by/4.0",
        ),
        (
            "https://creativecommons.org/licenses/by/4.0/",
            "https://creativecommons.org/licenses/by/4.0",
        ),
        (
            "https://example.org/licence/deed.en/",
            "https://example.org/licence/deed.en",
        ),
        ("not a url", None),
        ("ftp://creativecommons.org/licenses/by/4.0/", None),
    ],
)
def test_normalise_url(raw: str, expected: str | None) -> None:
    assert normalise_url(raw) == expected


def test_default_attribution_is_built_when_upstream_omits_it() -> None:
    payload = openverse_payload(attribution=None)
    snapshot, digest = draft_from_payload(payload)

    assert snapshot.attribution_text == (
        '"Test Tone" by Test Composer is licensed under Creative Commons Attribution 4.0 '
        "(https://creativecommons.org/licenses/by/4.0/)."
    )
    assert evaluate_gate(snapshot, digest).passed is True


def test_unapproved_upstream_never_records_download_permission() -> None:
    payload = openverse_payload(
        source="jamendo",
        provider="jamendo",
        foreign_landing_url="https://www.jamendo.com/track/1",
        url="https://prod-1.storage.jamendo.com/?trackid=1",
    )
    snapshot, _ = draft_from_payload(payload)

    assert snapshot.download_allowed is False


def test_download_is_permitted_requires_licence_and_evidence_support() -> None:
    snapshot, digest = draft_from_payload(openverse_payload())
    licence = get_licence("cc-by-4.0")
    assert licence is not None
    assert download_is_permitted(licence=licence, snapshot=snapshot, snapshot_sha256=digest) is True

    no_download = snapshot.model_copy(update={"download_allowed": False})
    assert (
        download_is_permitted(
            licence=licence,
            snapshot=no_download,
            snapshot_sha256=snapshot_digest(no_download),
        )
        is False
    )
    assert download_is_permitted(licence=None, snapshot=snapshot, snapshot_sha256=digest) is False
    assert (
        download_is_permitted(licence=licence, snapshot=snapshot, snapshot_sha256="0" * 64) is False
    )

    streaming_only = LicenceDefinition(
        id="cc-by-4.0",
        name="Streaming only",
        url="https://creativecommons.org/licenses/by/4.0/",
        spdx_id=None,
        version="4.0",
        allows_streaming=True,
        allows_download=False,
        attribution_required=True,
        share_alike=False,
        summary="",
    )
    assert (
        download_is_permitted(licence=streaming_only, snapshot=snapshot, snapshot_sha256=digest)
        is False
    )

    other_licence = get_licence("cc0-1.0")
    assert other_licence is not None
    assert (
        download_is_permitted(licence=other_licence, snapshot=snapshot, snapshot_sha256=digest)
        is False
    )


def test_attribution_without_creator_is_rejected_for_attribution_licences() -> None:
    payload = openverse_payload(
        attribution="Licensed under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)."
    )
    snapshot, digest = draft_from_payload(payload)
    decision = evaluate_gate(snapshot, digest)

    assert decision.passed is False
    assert "Attribution text must name the creator for cc-by-4.0." in decision.reasons


def test_gate_rejects_a_snapshot_with_blank_attribution() -> None:
    snapshot, _ = draft_from_payload(openverse_payload())
    blank = snapshot.model_copy(update={"attribution_text": "   "})
    decision = evaluate_gate(blank, snapshot_digest(blank))

    assert decision.passed is False
    assert "Attribution text is required." in decision.reasons


def test_gate_uses_current_time_when_not_supplied() -> None:
    snapshot, digest = draft_from_payload(openverse_payload())
    checked_at = datetime(2026, 12, 28, tzinfo=UTC)
    decision = evaluate_gate(snapshot, digest, checked_at=checked_at)
    assert decision.checked_at == checked_at
    assert FIXED_TIME.year == 2026
