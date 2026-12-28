# Licensing policy

This policy defines what music may enter the catalogue, how it gets there, and what the platform
owes creators and listeners. It is a product and engineering policy, not legal advice; the
allowlist should be reviewed by qualified counsel before public launch.

The [MIT License](../LICENSE) covers the source code only. Every recording keeps its own licence.

## Non-negotiables

1. **Curated imports only.** Music is imported by curators through approved provider APIs. There
   is no artist self-upload, no user upload, and no scraping of streaming services, websites, or
   private catalogues.
2. **Allowlisted licences only.** A track is publishable only when its licence is on the allowlist
   below and the licence evidence is complete.
3. **No evidence, no publish.** The catalogue enforces this in code: the publish transition
   requires a passing licence decision linked to stored evidence.
4. **Attribution travels with the audio.** Creator, source, licence name and URL, and any required
   attribution text are stored with the track and displayed wherever the track appears, including
   downloads and exported playlist metadata.
5. **Downloads are licence-gated.** Offline downloads are offered only when the recorded licence
   permits downloading and the evidence records it. The platform does not use DRM, and does not
   relabel or sublicense music.
6. **Takedowns are fast and recorded.** Rights holders can report a recording through the report
   flow (with an email channel before accounts exist). Valid claims unpublish first and ask
   questions second.

## Licence allowlist (initial)

| Licence | Identifier | Streaming | Download | Notes |
| --- | --- | --- | --- | --- |
| CC0 1.0 Universal | `cc0-1.0` | Yes | Yes | Public-domain dedication; attribution encouraged, not required. |
| Public Domain Mark 1.0 | `pdm-1.0` | Yes | Yes | For works already free of known copyright restrictions worldwide. |
| Creative Commons Attribution 4.0 | `cc-by-4.0` | Yes | Yes | Attribution required; indicate if changes were made. |
| Creative Commons Attribution 3.0 | `cc-by-3.0` | Yes | Yes | Same obligations; older licence version. |
| Creative Commons Attribution-ShareAlike 4.0 | `cc-by-sa-4.0` | Yes | Yes | Derivatives must carry the same licence; transcoding for streaming is a technical format change, not a derivative work under 4.0, but keep the licence and attribution visible. |

Identifiers match the [SPDX licence list](https://spdx.org/licenses/) where one exists; `pdm-1.0`
is an internal identifier for the Public Domain Mark. New licences are added only by updating this
document, the allowlist in code, and the evidence requirements together.

### Not allowed initially

- **NonCommercial (NC) variants** — they restrict use by the platform and its operators, which is
  incompatible with running a public service, even one that does not monetize today.
- **NoDerivatives (ND) variants** — transcoding, clipping previews, and generating waveforms or
  spectrograms create modified files; ND leaves too little room to operate safely.
- **Custom “royalty-free”, “free for streaming”, or provider-specific licences** — only after
  explicit legal review and an entry in this table.
- **Anything unclear, missing, or “all rights reserved”.**
- **Music from commercial streaming services or scraped sources** — regardless of claimed licence.

A track whose licence cannot be established stays out of the catalogue. “We could not find the
rights holder” is not a licence.

## Approved sources

A source is an API, dataset, or archive approved by maintainers for curation. Onboarding a source
records:

- the provider’s name, API base, and terms of use;
- how the provider represents licences and how those map to our allowlist identifiers;
- rate limits and credential requirements (stored as secrets, never in the database);
- a named maintainer who reviewed the terms.

The approved source register, including the terms review, lives in [sources.md](sources.md). As of
Phase 2 the only approved source is **Openverse** (API <https://api.openverse.org/v1>) and the only
approved upstream provider is **Wikimedia Commons** (`wikimedia_audio`). Jamendo, Freesound, and any
other provider or direct website are **not approved** and are refused in code. A provider’s blanket
“royalty-free” claim is not enough by itself; the licence must be verifiable per work, which is why
curators confirm the upstream file page before approving a track.

## How the policy is enforced (Phase 2)

- **In code:** `LICENCE_ALLOWLIST` and the upstream mapping in `backend/app/catalogue/licences.py`
  are the single source of truth for the gate function; the licence, source, and upstream registers
  are in `backend/app/catalogue/sources.py`. A test checks that the allowlist table above and the
  registers in `docs/sources.md` match the code.
- **At import:** the gate runs on a freshly fetched provider record before anything is written; a
  refusal is `422 licence_gate_failed` with `reasons`, and no track, evidence, or media is stored.
- **At review and in the worker:** the stored evidence snapshot and its SHA-256 digest are
  re-evaluated; approval requires a passing decision and ready HLS, waveform, download, and
  attribution assets. A failure at approval records a rejected evidence row and blocks publication.
- **In PostgreSQL:** a `BEFORE INSERT OR UPDATE` trigger on `tracks` refuses `status = 'published'`
  unless the track has `published_at`, an allowlisted streaming licence, a passing evidence row for
  the same licence with a non-blank approver, approval time, matching snapshot licence and digest,
  the current gate version, complete attribution/URL fields, and four ready derivative assets.
- **Downloads:** `GET /api/v1/tracks/{id}/download` re-checks publication, licence download
  permission, the evidence decision and digest, and the snapshot’s download flag on every request.
- **Changes and attribution:** derived download files carry creator, licence, attribution, source,
  and a changes notice in their tags; every track provides an `ATTRIBUTION.txt` sidecar and the API
  returns attribution, licence, provenance, and the evidence snapshot. Openverse’s required notice
  (“Made using Openverse. Not endorsed or certified by Openverse.”) is stored with the source,
  included in the sidecar and download manifest, and shown in the curator API.

## What curators must record

Before a track is submitted for publishing, the importer (or Curator Desk) must capture:

| Field | Purpose |
| --- | --- |
| Creator / artist name(s) | Attribution and catalogue credits. |
| Work title and release information | Identification and deduplication. |
| Source provider and provider ID | Provenance and re-import stability. |
| Source URL and retrieval timestamp | Evidence that the licence was checked at a point in time. |
| Licence identifier, version, and licence URL | What listeners and reviewers see. |
| Attribution text as the licensor requests it | Displayed verbatim where required. |
| Download permission | Whether offline copies are allowed under the licence and source terms. |
| Evidence pointer | Stored copy or snapshot of the rights statement and licence metadata. |
| Technical file checksum and format | Ties the audio being published to the reviewed file. |
| Reviewer and decision | Accountability. |
| Notes / caveats | e.g. a pending inquiry, geographic limits, or uncertain authorship. |

If a creator asks for a specific attribution format, it is stored with the track and used
verbatim. If someone requests removal even when the licence permits use, we remove it: trust
matters more than one track.

## Changes to recordings

FFmpeg workers derive streaming renditions (HLS with AAC segments), waveforms, and download
files from the original. The track page lists the source licence and notes that files were
reformatted for streaming. We do not remix, re-encode for obfuscation, add DRM, or alter metadata
that identifies the creator. For CC BY works we indicate that the audio was reformatted; for CC BY-SA
we keep the licence visible on derived files and offer the licence text alongside downloads.

## Attribution surfaces

Attribution must be present, not buried:

- Track page: creator, licence name and link, source link, and “show licence details”.
- Player and queue items: creator at minimum; licence details reachable from the track.
- Downloads: embedded metadata plus a sidecar licence/attribution file.
- Public API: licence and attribution fields are part of track responses, not an optional include.
- Playlist exports (later): per-track licence and attribution entries.

## Handling complaints and takedowns

Until the in-app reporting tools ship, rights concerns go through the private maintainer channel
described in [SECURITY.md](../SECURITY.md) (GitHub private reporting once the repository is
published) and are triaged by maintainers. The process:

1. Acknowledge receipt and record the claim in the moderation log.
2. Unpublish the recording while it is reviewed if the claim is plausible.
3. Ask the reporter for evidence of rights (ownership, licence, or a request made to the source).
4. Restore only if the licence evidence is confirmed; otherwise keep it removed and notify the
   curator.
5. Feed the outcome back into source review: repeated problems can get a provider delisted.

## Reviewing this policy

This file and the code allowlist change together in a pull request that explains the legal and
product reasoning. Material changes are recorded as an ADR or an amendment to
[ADR 0002](adr/0002-open-catalogue-and-licence-gate.md).
