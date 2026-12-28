# Music sources and terms review

Music enters Music Platform only through approved provider APIs and an explicit licence gate. No
artist self-upload, no mainstream catalogue mirroring, and no scraping. This document is the
narrative register of the sources and upstream providers the code is allowed to talk to. The
machine-readable version lives in [`backend/app/catalogue/sources.py`](../backend/app/catalogue/sources.py),
and `backend/tests/test_licences_policy.py` checks that this register stays in sync with it.

Statuses: **Approved** (curators may import from it) · **Not approved** (blocked in code).

## Source register

| Slug | Name | Status | API base | Terms reviewed | Reviewed by |
| --- | --- | --- | --- | --- | --- |
| `openverse` | Openverse | Approved | <https://api.openverse.org/v1> | 2026-12-28 | Music Platform maintainers |

### Openverse — approved source

- **Role.** Discovery and metadata provider. Curators search Openverse for openly licensed audio,
  then import a single record by id. The API base is <https://api.openverse.org/v1>.
- **Terms of service.** <https://docs.openverse.org/terms_of_service.html> (effective
  2022-05-05), reviewed 2026-12-28.
- **What the terms require of us, and how the code complies:**
  - *Respect rate limits and do not scrape or bypass them.* We use the public API only, never
    scrape the Openverse website, and never rotate credentials or IPs to dodge limits. Curator
    search is explicit and paginated (default 12 results per page, maximum 20, 10 pages maximum
    requested per query); imports fetch exactly one record by id. HTTP 429 responses become a
    `429 provider_rate_limited` problem response carrying `Retry-After` when Openverse sends one;
    nothing retries in a loop.
  - *Attribute Openverse properly.* Any surface or artefact that uses Openverse data carries the
    required notice, verbatim: **Made using Openverse. Not endorsed or certified by Openverse.**
    The notice is stored on the `sources` row, returned by the curator API, embedded in the
    `ATTRIBUTION.txt` sidecar, and included in the download manifest (`attribution_notice`).
  - *Respect upstream terms.* Openverse indexes media hosted elsewhere. We only import records
    whose upstream provider is on our approved upstream list (currently Wikimedia Commons) and
    only download media from that upstream's approved host, after re-checking the landing page
    policy and the licence gate.
  - *Verify licensing independently.* Openverse's licence fields are treated as claims, not proof.
    The licence gate maps the upstream licence to our allowlist, requires a complete evidence
    snapshot (creator, attribution, landing URL, download URL, upstream licence URL, retrieval
    time, raw payload digest), and curators must open the upstream landing page and confirm the
    licence and author before a track can be published. No evidence, no publish — enforced in the
    API, the database trigger, and the worker.
  - *Commercial or heavy use.* Openverse reserves the right to charge for commercial or heavy use
    and offers registered API keys with higher limits. Music Platform is non-commercial and uses
    anonymous access at low volume. If volume ever grows, register an application with Openverse
    and set `OPENVERSE_ACCESS_TOKEN`; do not raise request volume without checking the current
    terms.
- **Search restrictions applied in code.** The adapter always sends `source=wikimedia_audio`
  (approved upstreams only) and `license=cc0,pdm,by,by-sa` (allowlisted licence families only).
  Search hits are still passed through the licence gate individually: for example `by-sa` 2.0 or
  3.0 recordings are shown as not importable because only CC BY-SA 4.0 is allowlisted.
- **Observed anonymous limits (2026-12-28).** Anonymous callers get a burst allowance of about
  100 requests per minute and a daily allowance of about 1,000 requests, but **search** is capped at
  roughly 10 requests per day (`anon_search`). A single-record fetch (`GET /audio/{id}/`) is much
  cheaper than search, so import runbooks capture a record id once and reuse it. Anonymous access
  is sufficient for development and a small demonstration catalogue; sustained curation needs a
  registered Openverse API token.
- **User agent.** Requests identify the project through `CURATOR_USER_AGENT` (default
  `music-platform-curator/0.2 (+https://github.com/naitik7844/music-platform)`).

### Not approved sources

These providers are **not** approved and appear in code only as examples of what the gate refuses:

- **Jamendo** — not reviewed, not approved. Its API terms, commercial licensing tiers, and
  catalogue licensing model differ from our allowlist and have not been accepted by this project.
  Import requests and search requests naming `jamendo` are rejected (`source_not_found`), and a
  record that claims `provider=jamendo` fails the licence gate.
- **Freesound** — not reviewed, not approved. Freesound's API terms, download licence acceptance,
  and per-sound licensing (including non-allowlisted variants) have not been reviewed for this
  project.
- Any other provider, aggregator, label feed, or direct website — not approved.

Adding any of these requires the process below; until then the code refuses them.

## Approved upstream providers

An upstream provider is where the audio file and its authoritative licence page actually live.

| Provider | Display name | Landing hosts | Media hosts | Download | Terms / guidance |
| --- | --- | --- | --- | --- | --- |
| `wikimedia_audio` | Wikimedia Commons | `commons.wikimedia.org` | `upload.wikimedia.org` | Allowed | <https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia> |

### Wikimedia Commons (`wikimedia_audio`) — approved upstream

- **Authoritative licence page.** `commons.wikimedia.org`, including `w/index.php?curid=...` file
  links that Openverse often returns. The media bytes come only from `upload.wikimedia.org`.
- **Why it is approved.** Each Commons file page carries a per-file licence, author, and source
  history; the project's re-use guidance (<https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia>)
  is compatible with our attribution-first catalogue. Downloads are allowed for allowlisted
  licences.
- **Curator obligation.** Metadata from any API can lag or be wrong. Before approving a track the
  curator must open the Commons file page and confirm the licence, version, and author match the
  evidence snapshot. If the page does not match, reject the track with a reason; the rejection is
  recorded in the audit trail.
- **Host checks in code.** Landing URLs must be HTTPS on `commons.wikimedia.org`; download URLs
  must be HTTPS on `upload.wikimedia.org`; redirects during media fetch are followed only when
  every hop stays on approved hosts and HTTPS. Any other host fails the licence gate or the media
  fetcher before bytes are stored.

## How a source is added

1. Read the provider's API terms and the upstream licences it serves; write the review into this
   document (terms URL, review date, reviewer, obligations, rate limits, commercial-use rules).
2. Decide the licence mapping. Only licences already on the [allowlist](licensing-policy.md) may
   be mapped; adding a licence is a separate policy change.
3. Add the upstream policy (`landing_hosts`, `media_hosts`, `terms_url`, `review_note`) to
   `APPROVED_UPSTREAMS` and the source policy to `APPROVED_SOURCES` in
   `backend/app/catalogue/sources.py`.
4. Implement a `CuratorSourceAdapter` that maps provider responses to `ProviderAudio` and never
   fetches media itself.
5. Add contract and gate tests with recorded fixtures (no live API calls in tests), and extend the
   register test so this document and the code must agree.
6. Update the Curator API documentation and OpenAPI descriptions.

## Related documents

- [Licensing policy](licensing-policy.md) — licence allowlist, evidence requirements, publish gate.
- [Curation runbook](curation.md) — import, process, review, and publish workflow.
- [Architecture](architecture.md) — where the adapter, gate, and worker sit in the system.
