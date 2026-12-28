# Roadmap

The platform is built in vertical phases. Each phase ends with working code, tests, updated docs,
and an honest note of what was and was not verified. A phase does not start in earnest until the
previous one meets its exit criteria.

Statuses: **Live** · **In build** · **Next** · **Queued** · **Done**

## Phase 1 — Foundation (live)

Establish the repository and prove the toolchain end to end.

- pnpm + `uv` monorepo with shared TypeScript config and design tokens.
- FastAPI service: settings, structured JSON logs, request IDs, CORS allowlist, problem+json
  errors, and liveness/readiness endpoints with tests.
- Shared `api-client` (typed fetch, problem parsing, health/readiness) with tests.
- Shared `playback-core` queue state machine with tests.
- Shared UI primitives and the landing screen, rendered by the web client (Next.js) and the
  desktop static-export UI host.
- Expo / React Native mobile shell sharing tokens, API client, and design language.
- Tauri 2 Rust shell consuming the static UI export.
- Docker Compose definitions for PostgreSQL, Redis, MinIO, and Mailpit.
- CI workflow, issue and pull request templates, architecture/development/licensing/roadmap docs,
  and ADRs.
- Initial git commit.
- First public deployment: web client and API on Vercel, source on GitHub (see
  [deployment](deployment.md)).

**Exit criteria**

- `pnpm check` passes locally (lint, typecheck, unit tests, Ruff, mypy, pytest, web and desktop UI
  production builds).
- The web and desktop UI shells display live API status against a running backend.
- Known environment gaps (for example no Docker or Rust toolchain on a contributor’s machine) are
  recorded instead of being papered over; CI runs the corresponding checks.
- The repository is committed with no secrets or generated artefacts.
- The landing shell is publicly reachable and reports the live API as online.

## Phase 2 — Catalogue engine (done locally and in CI; not yet hosted)

Turn openly licensed audio into a trustworthy catalogue.

- PostgreSQL schema and Alembic migrations for artists, releases, tracks, sources, licences,
  evidence, and media assets.
- Source adapter interface plus the first approved provider integration and its terms review
  (`docs/sources.md`).
- Licence allowlist in code, licence gate service, and evidence snapshots.
- Curator Desk: search a provider, review metadata and licence evidence, start an import, approve
  or reject, inspect processing status.
- Import pipeline: fetch original → checksum and store in S3 → licence gate → queue processing job.
- Sandboxed FFmpeg worker with no network egress: transcode to HLS (AAC), generate waveform and
  downloadable derivative, store manifests, report failures.
- Public catalogue read API: tracks, artists, releases, licence details, pagination, search.
- Seed/import runbook and fixture media with known licences for tests.

**Exit criteria**

- At least one real, openly licensed recording is imported through the pipeline and published with
  complete licence evidence visible through the API.
- Publishing is impossible without a passing licence decision; a test proves the gate blocks it.
- Worker sandboxing and failure handling have automated tests.
- Catalogue endpoints are covered by backend tests and documented in OpenAPI.

**Delivery status (2026-12-28)**

Implemented and verified locally and in CI:

- Alembic migration `0001` (schema, licence/source seeds, database publish-gate trigger);
  `alembic upgrade head` and `alembic check` pass.
- Openverse adapter with terms review ([sources.md](sources.md)); Wikimedia Commons is the only
  approved upstream; Jamendo and Freesound are explicitly not approved and are refused in code.
- Allowlist in code plus licence gate, evidence snapshots with SHA-256 digests, and the publish
  gate enforced at import, approve, in the worker, and by a PostgreSQL trigger.
- Curator API (`/api/v1/curator/*`, bearer token) for search, import, inspection, approve, reject,
  unpublish, retry, and job listing — documented in OpenAPI. A web UI for the desk is not built yet.
- Import pipeline: provider re-fetch → licence gate → host-checked media fetch → checksum + S3
  original → evidence snapshot → queued job.
- Media worker (`python -m app.worker`): Postgres-claimed jobs with Redis wake-ups and DB sweep,
  stale-job recovery, retries, stable failure codes, sandboxed FFmpeg HLS 64k/128k/256k AAC ladder,
  waveform, AAC download copy, attribution sidecar, and derivatives manifest.
- Public catalogue and media API: tracks, artists, releases, licences, search, pagination, HLS
  playlists + presigned segment redirects, waveform, attribution sidecar, licence-gated download
  manifest.
- One real recording imported, processed, approved and published through the pipeline — see the
  verified run record in [curation.md](curation.md).
- Integration tests run against real PostgreSQL, Redis and FFmpeg locally and in GitHub Actions
  service containers: CI run `52245381795` passed on Ubuntu with PostgreSQL 17, Redis 7 and the
  distro FFmpeg (233 passed in 23 s), and the same 233 pass locally on Windows. Unit tests cover
  the gate, adapter, fetcher, storage, slugs, and sandbox command construction.

Not yet verified or not yet built:

- The live Vercel API has no managed PostgreSQL, Redis, or S3 attached, so the catalogue endpoints
  return `503` there; the real import was demonstrated locally, not on the public deployment.
- Worker OS-level network isolation (bubblewrap `FFMPEG_SANDBOX_PREFIX`) was not executed on the
  Windows build machine; production mode refuses to start without it. `docker-compose.yml` is
  likewise unverified locally (Docker was unavailable).
- Curator Desk web UI (the API and Swagger docs are the interface for now).

## Phase 3 — Listening room (next)

Make the catalogue enjoyable and social on the web.

- Accounts: registration, login, email verification, password reset (Mailpit in development),
  opaque server-side sessions with CSRF protection for the web client.
- Catalogue browsing: home, search, artist, release, and track pages with licence and attribution
  details always reachable.
- Playback: HLS streaming with a persistent player, media session controls, queue, shuffle, and
  repeat driven by `@music-platform/playback-core`.
- Library: likes, follows, playlists (private and public), and recently played.
- Synced progress across sessions via the API.
- Community baseline: comments on releases/tracks, reporting for content and rights concerns, and a
  moderator queue with audit logging.
- Web UI built in `@music-platform/features` so the desktop host inherits it.

**Exit criteria**

- A listener can register, verify, sign in, browse, stream a real track, build a playlist, like
  and follow, comment, and report content.
- Licence and attribution are visible on track surfaces and in the API responses.
- Session, CSRF, rate-limit, and authorization tests pass; no JWT is stored in the browser.
- Accessibility baseline: keyboard-operable player, visible focus, labelled controls, reduced
  motion respected.

## Phase 4 — Everywhere (queued)

Bring the experience to desktop and mobile, including offline listening.

- Desktop: session storage in Tauri Stronghold, signed packaging and updates, native window and
  media-key integration.
- Mobile: native playback with background controls, sign-in with SecureStore, catalogue browsing,
  library and playlists.
- Licence-gated offline downloads on desktop and mobile (never web): manifest check, encrypted
  app-managed storage, playback from the local cache, revocation/expiry handling, and a visible
  licence note alongside downloaded tracks.
- Collaborative playlists with invitations, roles, and conflict-safe reordering.
- Push notifications (mobile) for collaboration invites, comments, and moderation outcomes.

**Exit criteria**

- Signed desktop builds and installable mobile builds are produced by CI or a documented release
  process, and smoke-tested on real devices.
- Downloads are offered only for tracks whose recorded licence allows them; a test proves
  disallowed tracks cannot be downloaded.
- Offline playback works without a network connection and reports storage use and removal cleanly.

## Phase 5 — Public release (queued)

Open the doors responsibly.

- Deployment artefacts: container images for the API and worker, reverse proxy/TLS guidance,
  managed PostgreSQL/Redis/S3 configuration, migrations on deploy, backups and restore drills.
- Observability: metrics, dashboards for playback and processing, error tracking, log retention.
- Security review: dependency scanning, secret handling, rate limits, abuse cases, and a
  third-party assessment if resources allow.
- Legal review of the licensing policy and source agreements.
- Documentation pass, accessibility audit, performance budgets, and contributor onboarding.
- First tagged release (`v1.0.0`) with release notes and a public instance.

**Exit criteria**

- A public instance serves real, fully attributed openly licensed music.
- Restore and incident runbooks are tested.
- Known issues and limitations are published in the release notes.

## Post-MVP ideas

Not commitments; ordered roughly by expected value:

- Editorial collections and curator profiles.
- Gapless playback, crossfade, and volume normalisation (ReplayGain).
- Playlist import/export with licence and attribution metadata.
- Embeddable player for partner sites.
- More approved sources and bulk curation tooling.
- Personal recommendations built from transparent, local signals.
- Localisation and right-to-left layout support.
- API tokens and a documented public API for third-party clients.
