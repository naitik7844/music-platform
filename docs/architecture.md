# Architecture

This document describes the system that Phases 1 and 2 establish and the shape later phases will
grow into. Sections marked **Planned** are design commitments, not implemented features.

## Goals

1. Stream openly licensed music with the polish and reliability listeners expect from a modern
   streaming service.
2. Make licence provenance, attribution, and download permission impossible to lose or bypass.
3. Share as much logic as possible across web, desktop, and mobile without forcing one UI stack on
   every platform.
4. Keep the deployment small enough for a community or small team to operate: one API, one worker,
   PostgreSQL, Redis, S3-compatible storage.

## System overview

```text
                    ┌───────────────────────────────────────────────┐
                    │                   Clients                     │
                    │                                               │
  Browser ────────► │  apps/web            Next.js 16 (React DOM)   │
                    │  apps/desktop        Tauri 2 + static UI      │
  Expo / RN ──────► │  apps/mobile         React Native (Expo)      │
                    └───────────────┬───────────────────────────────┘
                                    │  HTTPS · JSON · application/problem+json
                                    ▼
                    ┌───────────────────────────────────────────────┐
                    │            FastAPI  (backend/)                │
                    │  /api/v1 · catalogue · media · curator desk   │
                    │  (sessions · playlists · moderation: planned) │
                    └───────┬───────────────┬───────────────┬───────┘
                            │               │               │
                  ┌─────────▼─────┐ ┌───────▼──────┐ ┌──────▼────────┐
                  │  PostgreSQL   │ │    Redis     │ │ S3 / MinIO    │
                  │  source of    │ │ cache, rate  │ │ originals,    │
                  │  truth        │ │ limits, jobs │ │ HLS, artwork  │
                  └───────▲───────┘ └───────▲──────┘ └──────▲────────┘
                          │  jobs / results │               │ derivatives
                          │        ┌────────┴───────────────┴────────┐
                          └────────┤   FFmpeg worker (backend/worker)  │
                                   │   sandboxed · no egress · queue   │
                                   └───────────────────────────────────┘
```

The worker claims jobs from PostgreSQL, is woken quickly by a Redis list notification, and sweeps
the database every poll so a lost notification only delays work. Media is only fetched by the API
during import from approved upstream hosts; the worker has no network egress and reads/writes
objects through the storage adapter.

## Repository structure

| Path | Responsibility |
| --- | --- |
| `apps/web` | Public web client. Next.js App Router, server-capable, not static-exported. |
| `apps/desktop/ui` | UI host rendered inside Tauri. Static export (`output: "export"`) so it can be bundled. |
| `apps/desktop/src-tauri` | Rust shell: window management, secure session storage, later downloads. |
| `apps/mobile` | Expo / React Native client. Owns its UI; shares tokens, API client, playback logic. |
| `packages/api-client` | Framework-free typed HTTP client with problem-details errors. |
| `packages/playback-core` | Pure, immutable queue state machine (shuffle, repeat, upcoming). |
| `packages/design-tokens` | Colour, typography, radius, and motion tokens as TS + CSS variables. |
| `packages/ui` | Shared React DOM primitives, fonts, and Tailwind theme. |
| `packages/features` | Shared React DOM feature screens (`HomeScreen` today, listening features later). |
| `packages/config` | Shared TypeScript configurations. |
| `backend` | FastAPI application, settings, infrastructure adapters, catalogue engine, media worker, Alembic migrations, tests. |

## Client strategy

**Web and desktop share React DOM UI.** Both use Next.js 16 with the same workspace packages
(`@music-platform/ui`, `@music-platform/features`). The web app runs as a normal Next server; the
desktop UI is a static export consumed by Tauri. Keeping one DOM implementation avoids maintaining
two look-alike UIs.

**Mobile is separate.** React Native cannot render the DOM packages, so `apps/mobile` has its own
components styled from the shared design tokens. It shares `@music-platform/api-client` and
`@music-platform/playback-core`, so request shapes, error handling, and queue behaviour stay
identical across platforms.

**Transport is explicit.** `NEXT_PUBLIC_API_URL` and `EXPO_PUBLIC_API_URL` default to
`http://localhost:8000/api/v1`. In production they point at the deployed API origin.

## Backend

- **Framework:** FastAPI on Python 3.12, served by Uvicorn.
- **Settings:** `pydantic-settings` (`app/core/config.py`) reads environment variables and a local
  `.env` file. Secrets are wrapped in `SecretStr`. CORS origins are an explicit allowlist;
  production is expected to set `CORS_ORIGINS` explicitly.
- **Application factory:** `create_app(settings)` in `app/main.py` makes isolated test apps
  possible. Settings live on `app.state.settings`; only the module-level `app` uses the cached
  process settings.
- **Request IDs:** middleware accepts a well-formed incoming `X-Request-ID` or generates a UUID,
  exposes it on `request.state.request_id` and a context variable for logs, and echoes it on every
  response.
- **Errors:** every error is `application/problem+json`:

  ```json
  {
    "type": "about:blank",
    "title": "Validation failed",
    "status": 422,
    "detail": "The request contains invalid or missing fields.",
    "code": "validation_error",
    "request_id": "7c1f…",
    "field_errors": [{ "field": "name", "message": "Field required", "code": "missing" }]
  }
  ```

  `AppError` is the hook for expected domain failures. Unexpected exceptions are logged with
  context and returned as a generic `internal_error` without leaking internals.
- **Logging:** JSON lines on stdout with timestamp, level, logger, message, request ID, and
  optional structured fields.
- **Health:** `GET /api/v1/health` is a liveness check and never touches dependencies.
  `GET /api/v1/health/ready` checks PostgreSQL and Redis concurrently with a two-second timeout
  and returns `503` with per-dependency status when either is unavailable.
- **Infrastructure adapters:** `app/core/db.py` (async SQLAlchemy engine), `app/core/redis.py`
  (async Redis client), and `app/core/storage.py` (an `ObjectStorage` protocol with an S3/MinIO
  implementation and presigned URLs capped at one hour). Connections are created lazily and
  disposed during application shutdown, so importing the app or running the liveness test needs no
  running services.

### API conventions

- Base path `/api/v1`, configurable via `API_V1_PREFIX`.
- JSON request and response bodies; errors as `application/problem+json`.
- Stable machine-readable `code` on every error; `field_errors` for validation failures.
- Every response carries `X-Request-ID`; clients should log it with failures.
- OpenAPI schema at `/api/v1/openapi.json`; Swagger UI at `/docs`; ReDoc at `/redoc`.
- Breaking changes require a new version prefix; additive changes stay within `v1`.

## Catalogue engine (Phase 2, implemented)

### Modules

| Module | Responsibility |
| --- | --- |
| `app/models/` | SQLAlchemy 2 models for `sources`, `source_records`, `artists`, `releases`, `tracks`, `licences`, `licence_evidence`, `media_assets`, `processing_jobs`, `curator_audit_events`. |
| `alembic/versions/0001_catalogue_engine.py` | Schema, allowlist + source seeds, `tracks_publish_gate` trigger (`enforce_track_publish_gate()`). |
| `app/catalogue/licences.py` | The licence allowlist in code (`LICENCE_ALLOWLIST`), upstream `(slug, version)` mapping, and the pure licence gate. |
| `app/catalogue/sources.py` | Approved source register and upstream provider policies (landing/media hosts, download permission, terms URL). |
| `app/catalogue/openverse.py` | `CuratorSourceAdapter` for Openverse search and single-record fetch. |
| `app/catalogue/media_fetch.py` | Host-checked download of the original (HTTPS, approved hosts on every redirect hop, size cap, timeout). |
| `app/catalogue/evidence.py` | Evidence snapshot construction, canonical JSON, SHA-256 digest, attribution text, changes notice. |
| `app/catalogue/service.py` | Import, search, approve, reject, unpublish, retry use cases and evidence re-checks. |
| `app/catalogue/queue.py` | Redis list transport (`enqueue_job`, `dequeue_job`) — a wake-up hint over PostgreSQL job rows. |
| `app/api/v1/curator.py` | Curator Desk API (bearer token). |
| `app/api/v1/catalogue.py` | Public read API: tracks, artists, releases, licences. |
| `app/api/v1/media.py` | HLS playlists/segment redirects, waveform, attribution text, download manifest. |
| `app/worker/` | Job runner, sandbox wrapper, FFmpeg pipeline (HLS ladder, waveform, download copy, sidecar). |

### Licence gate and evidence

The gate is a pure function evaluated in three places: at import (refusal means nothing is stored),
at approve and inside the worker (re-evaluated against the stored snapshot and its digest), and in
the database trigger on `tracks` (the last line of defence). Evidence snapshots are stored verbatim
with a SHA-256 digest; approval must reference the same licence, carry a reviewer, and be backed by
ready `hls_master`, `waveform`, `download`, and `attribution_sidecar` assets. The full rule list is
in [curation.md](curation.md) and the policy in [licensing-policy.md](licensing-policy.md).

### Import and processing

`POST /api/v1/curator/imports` is synchronous up to queueing: the adapter re-fetches the record by
id, the gate runs, the original is downloaded from approved hosts, checked for SHA-256 and stored in
S3, and one transaction writes artist/release/track (`processing`), source record, passing evidence
(not yet approved), the original asset, a queued job, and an audit event. A best-effort Redis push
wakes a worker; the PostgreSQL row is the source of truth.

The worker (`python -m app.worker [--once] [--max-jobs N]`) claims jobs with an atomic
`UPDATE … WHERE status = 'queued' OR stale running RETURNING`, re-checks the gate, verifies the
stored original's checksum, and runs FFmpeg only inside per-job temporary directories through the
sandbox wrapper. It produces 64k/128k/256k AAC-LC HLS renditions (4-second segments) plus a
hand-written master playlist, a 240-bucket waveform JSON, an AAC `.m4a` download copy tagged with
licence and attribution, and `ATTRIBUTION.txt`. Derivatives are recorded as `media_assets` and the
track moves to `in_review`. Permanent failures mark the job and track failed with a stable
`error_code`; transient storage/I/O errors re-queue while attempts remain; stale running jobs are
reclaimed by the database sweep. See [curation.md](curation.md#failure-handling).

### Media delivery

The bucket is private. HLS playlists are served from the API; `.ts` segments redirect (`302`) to
short-lived presigned URLs, and only segment paths listed in the `hls_master` asset manifest are
redirected. Waveform and attribution files are served by the API. `GET /tracks/{id}/download` returns
a JSON manifest of presigned URLs only after re-checking the track is published, the licence permits
downloads, the evidence has a passing gate decision matching the snapshot digest, and the snapshot
allows downloads. Public track queries filter to `published` tracks.

## Shared packages

### `@music-platform/api-client`

A small typed client over `fetch`. It normalises the base URL, sends `Accept: application/json`,
parses problem documents into `ApiError` (with `status`, `problem`, `requestId`), and falls back to
a deterministic problem when an upstream returns non-JSON. `health()` and `readiness()` are the
first typed methods; catalogue and auth methods will be added alongside the corresponding API
endpoints.

### `@music-platform/playback-core`

`QueueState` is immutable: `items` holds the tracks in insertion order, `order` maps play positions
to item indices, and `position` is the cursor. Shuffle rewrites `order` while keeping the current
track first, so toggling shuffle off restores the natural order at the current track. Repeat cycles
`off → all → one`. `advance(state, { auto: true })` only replays the current track for natural
track endings; manual skips ignore repeat-one. The module has no platform dependencies and is
tested in isolation.

### `@music-platform/ui` and `@music-platform/features`

`ui` owns fonts (Fraunces, Manrope, IBM Plex Mono via `@fontsource`), the Tailwind v4 theme mapped
to `--mp-*` variables, and accessible primitives (`Button`, `ButtonLink`, `BrandMark`, `StatusPill`,
`RecordArtwork`). `features` composes screens from those primitives. `HomeScreen` is a client
component that calls the API health endpoint on mount with an abortable request and renders the
real connection state — there is no simulated success path.

## Security model

Implemented in Phases 1 and 2:

- Explicit CORS allowlist with credentials enabled only for listed origins.
- Request ID validation (length and character allowlist) before trusting client input.
- Generic 500 responses; internal error detail never leaves the process.
- Secrets typed as `SecretStr` and excluded from `repr`.
- The API client validates error payloads defensively and never evaluates API content as code.
- **Curator API:** shared bearer token (`CURATOR_API_TOKEN`) compared in constant time with
  `secrets.compare_digest`; routes return `503 curator_disabled` when unset and
  `401 invalid_curator_token` with `WWW-Authenticate: Bearer` otherwise. Per-curator accounts and a
  Curator Desk UI are planned.
- **Media access:** private bucket; HLS segments are delivered only through short-lived presigned
  URLs (`MEDIA_PRESIGN_TTL_SECONDS`, default 300 s) minted after checking the track is published;
  playlists and sidecars are served by the API. The bucket is never public.
- **Downloads:** licence-gated at request time by re-checking the licence, evidence decision, and
  stored snapshot digest; the returned manifest expires with the presigned URLs.
- **Import fetch:** only HTTPS URLs on approved upstream hosts, re-validated on every redirect hop,
  with timeout and byte cap.
- **Workers:** FFmpeg always runs as an argv vector (never a shell), in a fresh per-job directory,
  with a scrubbed environment, its own process group, and a timeout that kills the process tree.
  `FFMPEG_SANDBOX_PREFIX` prepends a wrapper such as bubblewrap with `--unshare-net`, and production
  refuses to start the worker unless the prefix declares network isolation. Without a prefix (local
  development) the worker is not OS-isolated — see the honest note in
  [curation.md](curation.md#worker-sandbox).
- **Publish integrity:** database trigger `tracks_publish_gate` rejects any `published` track that
  lacks a passing, approved, digest-matching evidence row and four ready derivatives.

Planned, with decisions recorded in ADRs:

- **Authentication:** opaque, server-side sessions stored hashed in PostgreSQL; web uses a
  `HttpOnly`, `Secure`, `SameSite=Lax` cookie plus CSRF tokens; desktop stores its session token in
  Tauri Stronghold; mobile uses `expo-secure-store`. No JWTs in the browser. Email verification
  and password reset are part of Phase 3.
- **Community features:** rate limits in Redis, report queues, and moderator actions with audit
  logs.

## Data model

Phase 2 (migration `0001`) implements the catalogue core:

- `artists`, `releases`, `tracks` — catalogue metadata, with a stable internal ID independent of
  provider IDs; tracks carry status (`processing`, `in_review`, `published`, `unpublished`,
  `rejected`, `processing_failed`) and `published_at`.
- `sources` and `source_records` — approved providers, provider identifiers, raw import snapshots,
  and reviewed provider terms (including the required Openverse notice).
- `licences` — allowlisted licence identifiers, URLs, streaming/download permissions, and
  human-readable terms (seeded by the migration).
- `licence_evidence` — per-track evidence: creator, source URL, upstream provider, retrieval
  timestamp, attribution text, download permission, the full snapshot + SHA-256 digest, gate
  version, reviewer, decision (`passed`/`rejected`), approval actor/time, and notes.
- `media_assets` — original, HLS master, waveform, download copy, attribution sidecar; kind,
  storage key, content type, byte size, SHA-256, `status` (`pending`/`ready`/`failed`), and
  JSONB metadata (for HLS: the derivative file manifest).
- `processing_jobs` — queued/running/succeeded/failed jobs with attempts, error codes, and
  timestamps.
- `curator_audit_events` — actor, action, track, and JSONB details for every curator/worker action.

Planned for Phase 3: `users`, `sessions`, `playlists`, `playlist_items`, `playlist_collaborators`,
`likes`, `follows`, `comments`, `reports`.

A track cannot transition to `published` without a passing licence decision referencing evidence;
the migration enforces this with a trigger, not only in application code.

## Technology choices

| Concern | Choice | Why |
| --- | --- | --- |
| Web | Next.js 16, React 19, Tailwind CSS 4 | App Router, strong typing, shares React DOM packages with desktop. |
| Desktop | Tauri 2 | Small binaries, OS webview, Rust access to secure storage and the file system. |
| Mobile | Expo (React Native) | Fast iteration, native modules for playback and secure storage. |
| API | FastAPI, Pydantic 2, SQLAlchemy 2 (async) | Typed endpoints, OpenAPI for free, async I/O for media workloads. |
| Data | PostgreSQL 17, Redis 7 | Reliable relational core; Redis for cache, rate limits, and job transport. |
| Objects | S3-compatible (MinIO locally) | Portable object storage with presigned URL support. |
| Tooling | pnpm workspaces, `uv`, Ruff, mypy, ESLint, Vitest, pytest | Fast, deterministic installs and checks in one command. |

See [docs/adr](adr/) for the full decision records.
