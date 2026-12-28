# Architecture

This document describes the system that Phase 1 establishes and the shape later phases will grow
into. Sections marked **Planned** are design commitments, not implemented features.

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
                    │  /api/v1 · sessions · catalogue · playlists   │
                    │  signed media URLs · moderation               │
                    └───────┬───────────────┬───────────────┬───────┘
                            │               │               │
                  ┌─────────▼─────┐ ┌───────▼──────┐ ┌──────▼────────┐
                  │  PostgreSQL   │ │    Redis     │ │ S3 / MinIO    │
                  │  source of    │ │ cache, rate  │ │ originals,    │
                  │  truth        │ │ limits, jobs │ │ HLS, artwork  │
                  └───────────────┘ └───────▲──────┘ └──────▲────────┘
                                            │               │
                                  ┌─────────┴───────────────┴─────────┐
                                  │   FFmpeg worker (Planned)         │
                                  │   sandboxed · no egress · queue   │
                                  └───────────────────────────────────┘
```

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
| `backend` | FastAPI application, settings, infrastructure adapters, tests. |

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

Implemented in Phase 1:

- Explicit CORS allowlist with credentials enabled only for listed origins.
- Request ID validation (length and character allowlist) before trusting client input.
- Generic 500 responses; internal error detail never leaves the process.
- Secrets typed as `SecretStr` and excluded from `repr`.
- The API client validates error payloads defensively and never evaluates API content as code.

Planned, with decisions recorded in ADRs:

- **Authentication:** opaque, server-side sessions stored hashed in PostgreSQL; web uses a
  `HttpOnly`, `Secure`, `SameSite=Lax` cookie plus CSRF tokens; desktop stores its session token in
  Tauri Stronghold; mobile uses `expo-secure-store`. No JWTs in the browser. Email verification
  and password reset are part of Phase 3.
- **Media access:** short-lived signed URLs or signed cookies for HLS segments; no public buckets.
- **Downloads:** allowed only when the licence record grants it; offline files are stored in an
  app-managed, encrypted cache. This is a licence and storage control, not DRM.
- **Workers:** FFmpeg runs in a sandboxed process with no network egress, resource limits, and
  inputs passed as files rather than shell strings.
- **Community features:** rate limits in Redis, report queues, and moderator actions with audit
  logs.

## Data model direction (Planned)

Phase 2 introduces the first migrations. The core entities:

- `artists`, `releases`, `tracks` — catalogue metadata, with a stable internal ID independent of
  provider IDs.
- `sources` and `source_records` — approved providers, provider identifiers, and raw import
  snapshots.
- `licences` — allowlisted licence identifiers, URLs, and human-readable terms.
- `licence_evidence` — per-track evidence: creator, source URL, retrieval timestamp, attribution
  text, download permission, reviewer, and decision.
- `media_assets` — original uploads, HLS renditions, waveforms, artwork, checksums, and processing
  status.
- `users`, `sessions`, `playlists`, `playlist_items`, `playlist_collaborators`, `likes`, `follows`,
  `comments`, `reports`.

A track cannot transition to `published` without a passing licence decision referencing evidence.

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
