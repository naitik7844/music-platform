# ADR 0002 — Open-licensed catalogue with a licence gate

- **Status:** Accepted
- **Date:** 2026-12-28
- **Phase:** 1 (policy), Phase 2 (implementation)

## Context

We are building a real streaming service, not a demo with placeholder tracks. The catalogue must be
lawful and defensible: every recording needs a licence that permits streaming and, where offered,
downloading. Common shortcuts — mirroring commercial catalogues, scraping metadata, or accepting
uploads on trust — create legal exposure and erode creator trust. Early drafts of this project
considered an artist-upload model and a museum-style archive; both were rejected in favour of a
curated open-licensed catalogue.

## Decision

1. The catalogue contains **only openly licensed music**: Creative Commons, public domain, or
   other licences explicitly allowlisted in [docs/licensing-policy.md](../licensing-policy.md).
2. Music enters **only through curator imports** using approved provider APIs. No artist
   self-upload, no scraping of commercial services, no user-uploaded audio.
3. A **licence gate** sits between import and publishing. Publishing requires a passing licence
   decision linked to complete evidence: creator, source, licence identifier and URL, attribution
   text, download permission, retrieval timestamp, and the audio checksum that was reviewed.
4. Licence metadata and attribution are **first-class fields** in the data model and API, not
   optional extras, and are shown on every listener surface.
5. Downloads are **licence-gated** and there is **no DRM and no monetization** in the MVP.
6. Takedown requests are honoured quickly, recorded, and fed back into source review.

## Consequences

- The catalogue grows more slowly than a scraper-backed service, and curators are a required role.
- Some popular Creative Commons tracks are excluded because they use NC or ND terms.
- The data model must carry evidence, review state, and checksums from the first migration.
- Every provider integration needs a terms review before its adapter is enabled.
- Tests must prove the gate blocks publishing without a valid decision, so the policy is enforced
  by code rather than convention.
- The policy is a living document: adding a licence means changing the policy, the allowlist, and
  the tests together.
