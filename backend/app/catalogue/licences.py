"""Licence allowlist. Keep in sync with docs/licensing-policy.md (a test enforces it)."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class LicenceDefinition:
    id: str
    name: str
    url: str
    spdx_id: str | None
    version: str
    allows_streaming: bool
    allows_download: bool
    attribution_required: bool
    share_alike: bool
    summary: str


LICENCE_ALLOWLIST: tuple[LicenceDefinition, ...] = (
    LicenceDefinition(
        id="cc0-1.0",
        name="CC0 1.0 Universal",
        url="https://creativecommons.org/publicdomain/zero/1.0/",
        spdx_id="CC0-1.0",
        version="1.0",
        allows_streaming=True,
        allows_download=True,
        attribution_required=False,
        share_alike=False,
        summary="Public-domain dedication; attribution encouraged, not required.",
    ),
    LicenceDefinition(
        id="pdm-1.0",
        name="Public Domain Mark 1.0",
        url="https://creativecommons.org/publicdomain/mark/1.0/",
        spdx_id=None,
        version="1.0",
        allows_streaming=True,
        allows_download=True,
        attribution_required=False,
        share_alike=False,
        summary="For works already free of known copyright restrictions worldwide.",
    ),
    LicenceDefinition(
        id="cc-by-4.0",
        name="Creative Commons Attribution 4.0",
        url="https://creativecommons.org/licenses/by/4.0/",
        spdx_id="CC-BY-4.0",
        version="4.0",
        allows_streaming=True,
        allows_download=True,
        attribution_required=True,
        share_alike=False,
        summary="Attribution required; indicate if changes were made.",
    ),
    LicenceDefinition(
        id="cc-by-3.0",
        name="Creative Commons Attribution 3.0",
        url="https://creativecommons.org/licenses/by/3.0/",
        spdx_id="CC-BY-3.0",
        version="3.0",
        allows_streaming=True,
        allows_download=True,
        attribution_required=True,
        share_alike=False,
        summary="Same obligations as 4.0; older licence version.",
    ),
    LicenceDefinition(
        id="cc-by-sa-4.0",
        name="Creative Commons Attribution-ShareAlike 4.0",
        url="https://creativecommons.org/licenses/by-sa/4.0/",
        spdx_id="CC-BY-SA-4.0",
        version="4.0",
        allows_streaming=True,
        allows_download=True,
        attribution_required=True,
        share_alike=True,
        summary=(
            "Derivatives must carry the same licence; keep the licence and attribution visible."
        ),
    ),
)

LICENCES_BY_ID: dict[str, LicenceDefinition] = {
    licence.id: licence for licence in LICENCE_ALLOWLIST
}


def get_licence(licence_id: str | None) -> LicenceDefinition | None:
    if licence_id is None:
        return None
    return LICENCES_BY_ID.get(licence_id)
