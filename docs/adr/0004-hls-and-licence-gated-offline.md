# ADR 0004 — HLS streaming and app-managed offline downloads

- **Status:** Accepted
- **Date:** 2026-12-28
- **Phase:** 2 (pipeline), Phase 4 (offline downloads)

## Context

Playback has to work in desktop webviews, mobile browsers, and native mobile players, and it has
to hold up on unreliable connections. Offline listening is an expected feature of a music app,
but downloads must respect licences and must not turn into a home-grown DRM scheme. A plain
`<audio>` element with a progressive file is a poor fit for adaptive streaming and long tracks on
mobile networks; native mobile players support HLS well.

## Decision

- **Streaming uses HLS with AAC audio** in fMP4/MPEG-TS segments, generated from an approved
  original by a worker. The master playlist offers a small ladder (for example 64–128 kbps AAC-LC
  targeting mobile and 256 kbps for higher bandwidth); original lossless or high-bitrate files are
  not served directly.
- FFmpeg runs in a **sandboxed worker process or container with no network egress**, resource
  limits, and filenames passed as arguments — never shell-interpolated strings. Workers pull jobs
  from Redis, read originals from S3, and upload derivatives to S3. The API never runs FFmpeg.
- Media is served from a **private bucket** through short-lived signed URLs or signed cookies.
  Playlists reference relative segment URIs so a single signed cookie or playlist-scoped signature
  can authorize a session.
- **Offline downloads** are offered on desktop and mobile only, and only when the recorded licence
  permits downloading:
  - the client asks the API for a download manifest, which re-checks licence permission at
    request time and returns signed URLs plus the licence/attribution record;
  - the client stores files in an app-managed directory, encrypted at rest with a key held in the
    OS keystore (Stronghold / Keychain / Keystore), and keeps a local manifest mapping tracks to
    files and licence metadata;
  - playback uses the local files when present; removing a download deletes files, manifest
    entries, and keys;
  - web has no offline download feature.
- There is **no DRM, no Widevine/FairPlay/PlayReady, and no obfuscation**. The encryption is
  storage protection for the user, not content restriction. Downloaded files include licence and
  attribution metadata.
- If a licence is revoked or a track is removed, the client refuses to refresh the manifest and
  removes cached copies on its next sync.

## Consequences

- Phase 2 needs two extra derivatives per track (HLS renditions and a download file) and a
  waveform, increasing storage and processing time; the job table and retries become important.
- Signed URL lifetime and CORS/range rules for HLS must be tested in real browsers and on mobile.
- Desktop and mobile need their own download managers and tests; web playback must degrade
  gracefully on browsers without native HLS support (for example through hls.js or MPEG-TS
  handling in the player).
- Re-downloading on another device requires being online, and licence changes can remove offline
  copies — this is intended and must be explained in the UI.
