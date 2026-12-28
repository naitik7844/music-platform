# Music Platform

An open-source streaming service for **openly licensed music** — Creative Commons and public-domain
recordings, imported by curators through approved provider APIs, verified by a licence gate, and
delivered through web, desktop, and mobile clients.

> **Status: Phase 2 — Catalogue engine.** The backend can import openly licensed recordings from
> Openverse (Wikimedia Commons upstream), verify their licence evidence, process audio into HLS,
> waveform and download derivatives with FFmpeg, and serve the published catalogue through a
> tested public API. A listening UI, accounts, and playlists arrive in the next phases. Nothing
> here contains mock catalogue data, and no feature is claimed before it is tested.

## Live now

| What | URL |
| --- | --- |
| Web client | <https://music-platform-web-brown.vercel.app> |
| API | <https://music-platform-api-roan.vercel.app> · [Swagger docs](https://music-platform-api-roan.vercel.app/docs) · [`/api/v1/health`](https://music-platform-api-roan.vercel.app/api/v1/health) |
| Source | <https://github.com/naitik7844/music-platform> |

The live instance serves the Phase 1 landing shell and reports the deployed API as online. Readiness
(`/api/v1/health/ready`) correctly returns `503` with `database` and `redis` unavailable until those
services are provisioned for the deployed API; the landing page only calls liveness. Hosting,
environment variables, and redeploy steps are in [docs/deployment.md](docs/deployment.md).

## What exists today

| Area | State |
| --- | --- |
| Monorepo (pnpm workspaces + `uv` backend) | Working |
| FastAPI service: liveness, readiness, CORS, request IDs, RFC 9457-style problem errors, JSON logs | Working, covered by tests; deployed on Vercel |
| Catalogue schema and Alembic migration (`backend/alembic`) | Working: sources, source records, artists, releases, tracks, licences, licence evidence, media assets, processing jobs, curator audit events; seeded allowlist and source register |
| Licence gate and evidence snapshots | Working in code at import, approve, and in the worker, **and** as a PostgreSQL `BEFORE INSERT OR UPDATE` trigger on `tracks` — a track cannot be published without a passing decision and four ready derivatives |
| Openverse source adapter + terms review | Working against recorded fixtures; Wikimedia Commons is the only approved upstream, Jamendo and Freesound are refused; see [docs/sources.md](docs/sources.md) |
| Curator Desk API (`/api/v1/curator/*`) | Working, bearer-token protected: sources, search, import, track inspection, approve, reject, unpublish, retry, jobs |
| Import pipeline | Working: provider re-fetch, licence gate, host-checked media download, SHA-256 checksum, S3 original, evidence snapshot, queued job |
| Media worker (`python -m app.worker`) | Working: PostgreSQL-claimed jobs with Redis wake-ups and DB sweep, stale-job recovery, transient retries, stable failure codes, sandboxed FFmpeg HLS 64k/128k/256k AAC ladder, waveform peaks, AAC download copy, attribution sidecar |
| Public catalogue and media API | Working: tracks, artists, releases, licences, search, pagination, HLS playlists + presigned segment redirects, waveform, attribution sidecar, licence-gated download manifest |
| Shared API client (`@music-platform/api-client`) | Working, covered by tests |
| Queue / shuffle / repeat logic (`@music-platform/playback-core`) | Working as pure functions, covered by tests |
| Design tokens, shared React UI and feature packages | Working |
| Web client (`apps/web`, Next.js 16) | Landing shell that reports live API status; deployed on Vercel |
| Desktop UI host (`apps/desktop/ui`, static export) + Tauri 2 shell | UI host builds locally; the Tauri shell passes `cargo check` in Linux CI; a native window and installers have not been built yet |
| Mobile shell (`apps/mobile`, Expo + React Native) | Landing shell that reports live API status |
| Local infrastructure (`docker-compose.yml`: PostgreSQL, Redis, MinIO, Mailpit) | Defined; requires Docker to run (unverified on the Phase 2 build machine) |
| CI, issue/PR templates, ADRs, licensing policy | [CI](.github/workflows/ci.yml) runs JavaScript, Python (with PostgreSQL 17, Redis 7, and FFmpeg service containers), and Tauri `cargo check` jobs |

Not yet built: the listening UI (catalogue browsing and playback in the clients), a Curator Desk
web UI, per-curator accounts, playlists, comments, and reports. Managed PostgreSQL, Redis, and S3
for the deployed API are not provisioned yet, so the public catalogue endpoints return `503` on the
live deployment; the real import and media pipeline were exercised locally against PostgreSQL,
Redis, S3 (moto), and FFmpeg. See [docs/roadmap.md](docs/roadmap.md) and
[docs/curation.md](docs/curation.md).

## Principles

- **Open catalogue only.** No commercial catalogue mirroring, no scraping, no artist self-upload.
  Music enters through approved provider APIs and an explicit licence gate.
- **Licence metadata is a first-class feature.** Every track carries its creator, source, licence,
  attribution text, and evidence. Publishing without evidence is impossible by design.
- **No monetization or DRM in the MVP.** Offline downloads are app-managed and honest: available
  only when the recorded licence permits it.
- **One API, three clients.** Web and desktop share React DOM packages; mobile shares the API
  client, design tokens, and pure playback logic.
- **Documented and tested.** Each phase ships working code, tests, docs, and honest limitations.

Read the [licensing policy](docs/licensing-policy.md) before proposing a music source.

## Repository layout

```text
apps/
  web/                  Next.js 16 web client (port 3000)
  desktop/
    ui/                 Next.js static-export UI host for Tauri (port 3001 in dev)
    src-tauri/          Tauri 2 Rust shell (scaffold)
  mobile/               Expo / React Native client
packages/
  config/               Shared TypeScript configs
  design-tokens/        TypeScript + CSS design tokens shared by every client
  api-client/           Typed fetch client, problem details, health methods
  playback-core/        Platform-independent immutable queue logic
  ui/                   Shared React DOM components, fonts, Tailwind theme
  features/             Shared React DOM feature screens
backend/
  app/
    api/v1/             health, public catalogue, media, and curator routers
    catalogue/          licences allowlist and gate, sources register, Openverse adapter,
                        media fetch, evidence snapshots, import/approve/reject service
    models/             SQLAlchemy models
    schemas/            Pydantic response/request models (OpenAPI)
    worker/             job runner, sandbox, FFmpeg pipeline
  alembic/              migration 0001 (schema, seeds, publish-gate trigger)
  tests/                unit and integration tests (fixtures in tests/fixtures)
docs/                   Architecture, development, licensing policy, sources, curation, roadmap, ADRs
scripts/                Environment doctor
.github/                CI workflow, issue and pull-request templates
docker-compose.yml      PostgreSQL, Redis, MinIO, Mailpit for local development
```

## Quick start

Prerequisites: Node.js ≥ 22, pnpm 12 (`npm install -g pnpm@12.31.0`), Python 3.12 and
[`uv`](https://docs.astral.sh/uv/). Docker and Rust are optional — Docker runs the infrastructure
services, Rust builds the Tauri desktop shell. The catalogue pipeline additionally needs PostgreSQL,
Redis, S3-compatible storage, and FFmpeg; see [docs/curation.md](docs/curation.md) for the full
runbook (including a Docker-free local setup). Run `pnpm doctor` to check your machine.

```bash
pnpm install
uv sync --directory backend
cp .env.example .env            # optional for the skeleton; set CURATOR_API_TOKEN for curation

# Terminal 1 — API on http://localhost:8000
uv run --directory backend uvicorn app.main:app --reload --port 8000

# Terminal 2 — web client on http://localhost:3000
pnpm dev:web
```

Open <http://localhost:3000>. The header pill switches from “Checking API” to “API online” once the
FastAPI service answers; API docs are at <http://localhost:8000/docs>.

With PostgreSQL, Redis, and S3 running (for example `docker compose up -d`), apply the migration and
start the media worker:

```bash
uv run --directory backend alembic upgrade head
uv run --directory backend python -m app.worker            # add --once to drain and exit
```

Other entry points:

```bash
pnpm dev:desktop:ui    # static-export UI host on http://localhost:3001
pnpm dev:mobile        # Expo dev server (press a / i / w, or scan the QR code)
docker compose up -d   # PostgreSQL, Redis, MinIO, Mailpit (needs Docker)
```

For the Tauri desktop shell, install Rust, build the UI (`pnpm build:desktop:ui`), then run
`pnpm --filter @music-platform/desktop dev` from `apps/desktop`. Full instructions and
troubleshooting live in [docs/development.md](docs/development.md).

## Verify everything

```bash
pnpm check          # ESLint, TypeScript, Vitest, Ruff, mypy, pytest, web + desktop UI builds
pnpm doctor         # reports required and optional tooling
```

Individually:

| Command | What it checks |
| --- | --- |
| `pnpm lint` | ESLint across all JavaScript workspaces |
| `pnpm typecheck` | `tsc --noEmit` for every TypeScript workspace (includes Next route typegen) |
| `pnpm test` | Vitest suites for `api-client` and `playback-core` |
| `pnpm lint:backend` | `ruff check` and `ruff format --check` |
| `pnpm typecheck:backend` | `mypy app` |
| `pnpm test:backend` | `pytest` |
| `pnpm build` | Production build of the web client and static export of the desktop UI |
| `pnpm build:mobile:android` | Metro export of the mobile Android bundle into `apps/mobile/dist` (run in CI, not in `pnpm check`) |

The API exposes:

| Endpoint | Purpose |
| --- | --- |
| `GET /` | Service metadata and links |
| `GET /docs`, `GET /redoc` | OpenAPI documentation |
| `GET /api/v1/health` | Liveness — process is serving requests |
| `GET /api/v1/health/ready` | Readiness — checks PostgreSQL and Redis; `503` when unavailable |
| `GET /api/v1/tracks`, `/tracks/{id}`, `/tracks/{id}/download` | Published tracks (search, licence/artist filters, pagination), full provenance and evidence snapshot, licence-gated download manifest |
| `GET /api/v1/artists`, `/artists/{id}`, `/releases`, `/releases/{id}`, `/licences`, `/licences/{id}` | Published artists, releases, and the licence allowlist |
| `GET /api/v1/media/tracks/{id}/hls/...`, `/waveform.json`, `/attribution.txt` | HLS playlists (segments redirect to short-lived presigned URLs), waveform peaks, attribution text |
| `/api/v1/curator/*` | Curator Desk (bearer token): sources, search, imports, tracks, approve, reject, unpublish, retry, jobs |

Errors use `application/problem+json` with a stable `code` and the request’s `X-Request-ID`.

## Documentation

- [Architecture](docs/architecture.md) — system shape, client strategy, API conventions, security.
- [Development](docs/development.md) — local setup, commands, infrastructure, troubleshooting.
- [Deployment](docs/deployment.md) — live URLs, Vercel projects, environment variables, redeploy steps.
- [Licensing policy](docs/licensing-policy.md) — which licences are allowed and what evidence is required.
- [Sources and terms review](docs/sources.md) — approved providers, upstream policy, and what the terms require.
- [Curation runbook](docs/curation.md) — import → worker → review → publish, failure handling, local stack.
- [Roadmap](docs/roadmap.md) — phases, deliverables, and exit criteria.
- [Architecture decision records](docs/adr/) — the decisions behind the design.
- [Contributing](CONTRIBUTING.md) · [Code of Conduct](CODE_OF_CONDUCT.md) · [Security](SECURITY.md)

## License

The source code in this repository is licensed under the [MIT License](LICENSE). That licence does
**not** cover music or other media imported into the platform: each recording remains under its own
licence, recorded in the catalogue and shown with attribution. See the
[licensing policy](docs/licensing-policy.md).
