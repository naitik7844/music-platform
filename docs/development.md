# Development guide

## Prerequisites

| Tool | Version | Needed for | Notes |
| --- | --- | --- | --- |
| Node.js | ≥ 22 | everything JavaScript | Developed on Node 24.13. |
| pnpm | 12.31.0 | workspace installs and scripts | `npm install -g pnpm@12.31.0` or `corepack enable`. |
| Python | 3.12 | backend | `uv` downloads a managed 3.12 if your system Python is older. |
| uv | recent | backend installs and checks | <https://docs.astral.sh/uv/> |
| Git | any recent | version control | |
| Docker + Compose | optional | PostgreSQL, Redis, MinIO, Mailpit | Not required for the API unit tests; the catalogue integration tests need PostgreSQL and Redis (Compose, CI service containers, or local installs). |
| FFmpeg | optional | media worker and worker integration tests | `FFMPEG_BINARY` points at the binary. The Phase 2 run used FFmpeg 9.0.2 on Windows and CI installs the distro package. |
| Rust (stable) + Tauri system libraries | optional | building the Tauri desktop shell | See [Desktop shell](#desktop-shell-tauri). |

Run `pnpm doctor` to see what your machine has. Required tools exit non-zero when missing; Docker
and Cargo are reported as optional.

> **Windows note:** if `pnpm` is not recognised after a global install, add `%APPDATA%\npm` to your
> `PATH` (PowerShell: `$env:PATH = "$env:APPDATA\npm;$env:PATH"`).

The Phase 1 shell is also deployed: the web client at <https://music-platform-web-brown.vercel.app>
and the API at <https://music-platform-api-roan.vercel.app>. See [deployment](deployment.md) for
how the two Vercel projects are configured and redeployed.

## First-time setup

```bash
pnpm install                     # installs all JS workspaces into one pnpm store
uv sync --directory backend      # creates backend/.venv from uv.lock
cp .env.example .env             # optional locally; settings have working defaults
```

`backend/uv.lock` and `pnpm-lock.yaml` are committed. Use `--frozen-lockfile` / `--frozen` in CI
and when reproducing a build; update lockfiles deliberately in their own commit.

## Running the stack

Start each piece in its own terminal. Commands are run from the repository root.

### Backend API — <http://localhost:8000>

```bash
uv run --directory backend uvicorn app.main:app --reload --port 8000
```

- Swagger UI: <http://localhost:8000/docs>, ReDoc: <http://localhost:8000/redoc>
- OpenAPI schema: <http://localhost:8000/api/v1/openapi.json>
- Liveness: `curl http://localhost:8000/api/v1/health`
- Readiness (needs PostgreSQL and Redis): `curl -i http://localhost:8000/api/v1/health/ready`

Settings load from environment variables and a `.env` file. With `--directory backend` the working
directory is `backend/`, so `../.env` (the repository root `.env`) and `backend/.env` are both
read. Environment variables take precedence over `.env`.

### Catalogue database and media worker (Phase 2)

With PostgreSQL, Redis, and S3-compatible storage running (for example `docker compose up -d`):

```bash
uv run --directory backend alembic upgrade head        # migration 0001: schema, seeds, publish-gate trigger
uv run --directory backend alembic check               # model/migration drift check
uv run --directory backend python -m app.worker        # long-running worker (--once drains and exits)
```

The curator API (`/api/v1/curator/*`) is enabled when `CURATOR_API_TOKEN` is set. The full import →
process → review → publish walkthrough, the failure codes, worker sandbox settings, and the
Docker-free local stack used to verify Phase 2 live in the [curation runbook](curation.md).

### Web client — <http://localhost:3000>

```bash
pnpm dev:web
```

The page calls `NEXT_PUBLIC_API_URL` (default `http://localhost:8000/api/v1`) from the browser.
Make sure the API’s `CORS_ORIGINS` includes the origin you open. The default list covers
`http://localhost:3000`, `http://localhost:3001`, `tauri://localhost`, and
`http://tauri.localhost`.

### Desktop UI host — <http://localhost:3001>

```bash
pnpm dev:desktop:ui     # Next dev server for the UI that Tauri loads
pnpm build:desktop:ui   # static export into apps/desktop/ui/out
```

`apps/desktop/ui` uses `output: "export"`. Anything added there must work without a Node server
(no server actions, no dynamic route handlers). Use a trailing slash in links so the exported
files resolve when opened by the Tauri webview.

### Mobile shell — Expo

```bash
pnpm dev:mobile
```

Press `a` for an Android emulator, `i` for the iOS simulator (macOS), or `w` for web; physical
devices scan the QR code with Expo Go. The app calls `EXPO_PUBLIC_API_URL` (default
`http://localhost:8000/api/v1`).

- **Android emulator:** the host machine is `10.0.2.2`, not `localhost`. Set
  `EXPO_PUBLIC_API_URL=http://10.0.2.2:8000/api/v1` in the environment before starting Expo.
- **Physical device:** use your computer’s LAN address (for example
  `http://192.168.1.20:8000/api/v1`) and make sure port 8000 is reachable.

`EXPO_PUBLIC_*` values are inlined when the bundle is built, so restart the dev server after
changing them.

### Local infrastructure (Docker Compose)

```bash
docker compose up -d
docker compose ps
docker compose logs -f postgres
docker compose down          # add -v to delete volumes
```

| Service | Port(s) | Credentials (defaults from `.env.example`) |
| --- | --- | --- |
| PostgreSQL 17 | `5432` | `musicplatform` / `musicplatform`, database `musicplatform` |
| Redis 7 | `6379` | none (local only) |
| MinIO S3 API | `9000` | `minioadmin` / `minioadmin` |
| MinIO console | `9001` | same as above |
| Mailpit SMTP / UI | `1025` / `8025` | none; UI at <http://localhost:8025> |

`minio-init` creates the bucket named by `S3_BUCKET_MEDIA` and leaves it private. With PostgreSQL
and Redis running, `GET /api/v1/health/ready` returns `200` with both checks `ok`. If either is
stopped it returns `503` naming the unavailable dependency.

> Docker is not required for the API tests: readiness is tested with stubbed dependency checks,
> and connections are opened lazily. Treat `docker-compose.yml` as unverified locally until you
> have run `docker compose config` and `docker compose up` on a machine with Docker.

## Desktop shell (Tauri)

The Rust shell in `apps/desktop/src-tauri` is a Tauri 2 scaffold that loads the static UI export.
`cargo check` passes in GitHub Actions on Ubuntu (the `desktop-shell` job in
`.github/workflows/ci.yml`). A native window, `tauri dev`, and release bundles have not been run
yet, because the machine where Phase 1 was assembled has no Rust toolchain.

Prerequisites on Windows: Rust (MSVC toolchain), Visual Studio Build Tools with the C++ workload,
and WebView2 (preinstalled on current Windows). On Linux install WebKitGTK 4.1 and the usual Tauri
dependencies (`libwebkit2gtk-4.1-dev`, `libayatana-appindicator3-dev`, `librsvg2-dev`, `patchelf`,
`libssl-dev`, `libxdo-dev`). On macOS install Xcode command line tools.

```bash
rustup install stable
pnpm install
pnpm build:desktop:ui                                 # produces apps/desktop/ui/out
pnpm --filter @music-platform/desktop exec tauri dev  # dev: UI host on :3001 + window
pnpm --filter @music-platform/desktop build           # release bundles
```

From `apps/desktop`, plain `pnpm dev` and `pnpm build` map to `tauri dev` / `tauri build`.
`tauri.conf.json` runs `pnpm --dir ui dev` / `pnpm --dir ui build` for the frontend and loads
`../ui/out` for bundled builds. The CSP in `tauri.conf.json` allows the local UI, the local API on
port 8000, and the dev server on port 3001 — update it when you add API origins.

## Checks

```bash
pnpm check
```

runs, in order:

1. `pnpm lint` — ESLint over all JS workspaces (root config for packages, Next config for
   `apps/web` and `apps/desktop/ui`, Expo config for `apps/mobile`).
2. `pnpm typecheck` — `tsc --noEmit` for every workspace; the Next apps run `next typegen` first.
3. `pnpm test` — Vitest for `@music-platform/api-client` and `@music-platform/playback-core`.
4. `pnpm lint:backend` — `ruff check .` and `ruff format --check .` in `backend/`.
5. `pnpm typecheck:backend` — `mypy app`.
6. `pnpm test:backend` — `pytest`.
7. `pnpm build` — production build of `apps/web` and static export of `apps/desktop/ui`.

Useful while iterating:

```bash
pnpm --filter @music-platform/playback-core test -- --watch
pnpm --filter @music-platform/mobile exec expo export --platform android --output-dir dist
uv run --directory backend pytest tests/test_health.py -q
uv run --directory backend ruff format .
uv run --directory backend ruff check . --fix
```

The Expo export bundles the mobile app with Metro into `apps/mobile/dist` (git-ignored). CI runs
it to catch module-resolution problems in the React Native bundle; it is not part of `pnpm check`
because a first bundle takes about a minute.

Backend code is formatted with Ruff (`line-length = 100`). Python is fully type-annotated;
`mypy` runs with `disallow_untyped_defs = true`. FastAPI dependency functions are exempt from the
Ruff `B008` rule through the config.

### Test and QA notes

- API tests build isolated apps with `create_app(Settings(environment="test"))`, so they do not
  depend on a developer `.env`. Starlette’s test client currently uses `httpx2` (see
  `[dependency-groups] dev` in `backend/pyproject.toml`).
- `test_readiness_*` stubs `check_database` and `check_redis`; no services are contacted.
- Pure unit tests always run: licence gate, Openverse adapter contract (recorded fixtures, no live
  HTTP), media-fetch validation, slugs, storage, worker sandbox/command/waveform logic, policy
  document register checks, OpenAPI schema, and curator auth.
- Integration tests are opt-in through environment variables and are skipped when those are unset:

  | Variable | Exercises |
  | --- | --- |
  | `TEST_DATABASE_URL` | Alembic `upgrade head`, catalogue API, publish-gate trigger, worker state |
  | `TEST_REDIS_URL` | job notifications and sweeps (DB 15 is flushed per test) |
  | `TEST_FFMPEG_BINARY` | real FFmpeg transcodes in the worker and full-pipeline tests |

  They never call Openverse or Wikimedia: provider responses come from `tests/factories.py` and a
  deterministic 4-second tone fixture, and object storage is an in-memory implementation. CI
  provides PostgreSQL 17, Redis 7, and FFmpeg as service containers / packages, so the integration
  suite runs on every push.
- Vitest runs in Node with no DOM environment. `playback-core` tests use deterministic random
  sources instead of relying on `Math.random`.
- There is no end-to-end browser test yet. Phase 1 was manually checked by loading the web shell
  against a running API, and the live deployment was checked against the deployed API. The Phase 2
  pipeline was checked manually end to end with a real recording against a local stack (see
  [curation.md](curation.md)).

## Environment variables

| Variable | Used by | Default |
| --- | --- | --- |
| `ENVIRONMENT` | backend | `development` |
| `API_V1_PREFIX` | backend | `/api/v1` |
| `CORS_ORIGINS` | backend | localhost:3000, localhost:3001, Tauri origins |
| `DATABASE_URL` | backend | `postgresql+asyncpg://musicplatform:musicplatform@localhost:5432/musicplatform` |
| `REDIS_URL` | backend | `redis://localhost:6379/0` |
| `S3_ENDPOINT_URL` | backend | `http://localhost:9000` |
| `S3_ACCESS_KEY` / `S3_SECRET_KEY` | backend, MinIO | `minioadmin` / `minioadmin` |
| `S3_BUCKET_MEDIA` | backend, MinIO init | `music-platform-media` |
| `S3_REGION` | backend | `us-east-1` |
| `LOG_LEVEL` | backend | `INFO` |
| `CURATOR_API_TOKEN` | curator API | empty — curator routes return `503 curator_disabled` |
| `CURATOR_NAME` | audit trail actor name | `curator` |
| `OPENVERSE_API_URL` / `OPENVERSE_ACCESS_TOKEN` | Openverse adapter | `https://api.openverse.org/v1` / empty (anonymous) |
| `CURATOR_USER_AGENT` | provider requests | `music-platform-curator/0.2 (+https://github.com/naitik7844/music-platform)` |
| `MEDIA_FETCH_TIMEOUT_SECONDS` / `MEDIA_FETCH_MAX_BYTES` | import media download | `60` / `157286400` |
| `WORKER_QUEUE_NAME` | worker, import pipeline | `music-platform:media-jobs` |
| `WORKER_MAX_ATTEMPTS` / `WORKER_STALE_JOB_SECONDS` / `WORKER_POLL_TIMEOUT_SECONDS` | worker | `2` / `900` / `5` |
| `FFMPEG_BINARY` / `FFMPEG_TIMEOUT_SECONDS` | worker | `ffmpeg` / `300` |
| `FFMPEG_SANDBOX_PREFIX` | worker | empty (not OS-isolated); required to contain `--unshare-net` or `--net=none` when `ENVIRONMENT=production` |
| `MAX_AUDIO_DURATION_SECONDS` | worker | `3600` |
| `MEDIA_PRESIGN_TTL_SECONDS` | media redirects, download manifest | `300` |
| `NEXT_PUBLIC_API_URL` | web, desktop UI | `http://localhost:8000/api/v1` |
| `EXPO_PUBLIC_API_URL` | mobile | `http://localhost:8000/api/v1` |

`.env` files are git-ignored except `.env.example`. Never commit real credentials; production
secrets belong in your platform’s secret manager. `S3_ENDPOINT_URL` may be left blank to use AWS S3
(the default endpoint is MinIO at `http://localhost:9000`).

## Troubleshooting

| Symptom | Likely cause and fix |
| --- | --- |
| Home page stays on “API offline” | API not running on port 8000, wrong `NEXT_PUBLIC_API_URL`, or origin missing from `CORS_ORIGINS`. Check the browser console and `curl` the health URL. |
| `/health/ready` returns 503 | PostgreSQL or Redis not running, or the URLs in `.env` are wrong. Start `docker compose up -d` and read `checks` in the response. |
| `request timed out` / 503 in tests | Readiness checks have a 2 s timeout per dependency; tests should stub those checks rather than hit real services. |
| `pnpm: command not found` | Add the global npm bin directory to `PATH` (see the Windows note above). |
| Mobile app cannot reach the API | `localhost` inside an emulator or phone is the device itself. Use `10.0.2.2` (Android emulator) or your LAN IP, then restart Expo. |
| Expo keeps the old API URL | `EXPO_PUBLIC_*` is inlined at bundle time; stop and restart `pnpm dev:mobile`. |
| Next build errors about server features in the desktop UI | `apps/desktop/ui` is static-exported; move server-only logic to `apps/web` or the API. |
| Port already in use | Stop the other process or pass a different `--port` to Uvicorn/Next and update CORS and client URLs accordingly. |
| `cargo` / `tauri` missing | Install Rust stable and follow [Desktop shell](#desktop-shell-tauri). |

## Adding a workspace package

1. Create `packages/<name>/package.json` named `@music-platform/<name>` with `"private": true`,
   `"type": "module"`, source exports (`"exports": { ".": "./src/index.ts" }`), and `lint`,
   `typecheck`, and (if it has logic) `test` scripts. Copy `tsconfig.json` from a sibling package.
2. Depend on it with `"workspace:*"`. Add it to `transpilePackages` in both Next configs if the
   Next apps consume its TypeScript source.
3. If Tailwind classes live in a new package, add an `@source` line in
   `packages/ui/src/styles/globals.css`.
4. Run `pnpm install` to update the lockfile.
