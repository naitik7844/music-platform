# Deployment

The Phase 1 shell and the Phase 2 API code are deployed on [Vercel](https://vercel.com) from the
public GitHub repository [naitik7844/music-platform](https://github.com/naitik7844/music-platform).
GitHub Actions runs the quality checks defined in `.github/workflows/ci.yml`, and two Vercel
projects in the `naitik-s-projects1` team serve the web client and the API. The deployed API
includes the catalogue, media, and curator routes in its OpenAPI schema, but no managed PostgreSQL,
Redis, or S3 is attached yet, so only liveness and documentation respond successfully (see
[Current limitations](#current-limitations)).

## Live endpoints

| Component | URL | Vercel project | Root Directory |
| --- | --- | --- | --- |
| Web client (`apps/web`, Next.js) | <https://music-platform-web-brown.vercel.app> | `music-platform-web` | `apps/web` |
| API (`backend`, FastAPI) | <https://music-platform-api-roan.vercel.app> | `music-platform-api` | `backend` |

Useful API URLs:

- Swagger UI: <https://music-platform-api-roan.vercel.app/docs>
- ReDoc: <https://music-platform-api-roan.vercel.app/redoc>
- OpenAPI schema: <https://music-platform-api-roan.vercel.app/api/v1/openapi.json>
- Liveness: <https://music-platform-api-roan.vercel.app/api/v1/health>
- Readiness: <https://music-platform-api-roan.vercel.app/api/v1/health/ready>

## How the API is hosted

The API project uses Vercel’s FastAPI preset. `backend/pyproject.toml` points the preset at the ASGI
app with `[tool.vercel] entrypoint = "app.main:app"`. `backend/vercel.json` caps the function at 30
seconds and excludes tests and caches from the bundle, and `backend/.vercelignore` keeps `.venv`,
local `.env*` files, caches, and tests out of the upload. A dry run of the upload contains only the
`app/` package, `pyproject.toml`, `uv.lock`, `.python-version` (pinned to `3.12` for Vercel),
`.vercelignore`, and `vercel.json` — 21 files in total.

Production environment variables (Vercel project → Settings → Environment Variables):

| Variable | Value | Notes |
| --- | --- | --- |
| `ENVIRONMENT` | `production` | Returned by `/api/v1/health` and shown by the web client. |
| `CORS_ORIGINS` | `["https://music-platform-web-brown.vercel.app"]` | JSON array. Only the production web origin may call the API from a browser. |
| `DATABASE_URL`, `REDIS_URL`, `S3_*` | not set | Defaults point at localhost, so readiness reports PostgreSQL and Redis as unavailable and catalogue routes return `503 dependency_unavailable`. Set managed service URLs (and run `alembic upgrade head`, then create the private media bucket) before enabling the catalogue on the deployment. |
| `CURATOR_API_TOKEN` | not set | Without it every `/api/v1/curator/*` route returns `503 curator_disabled`. Set a long random value as a Vercel secret to use the Curator API, and keep it out of the web client. |
| `OPENVERSE_ACCESS_TOKEN` | optional | Registers curator requests with Openverse; see [sources.md](sources.md). |
| `FFMPEG_*`, `WORKER_*`, `MEDIA_*` | not applicable | Used by the worker and import fetcher, which do not run on Vercel Functions. |

The media worker is a long-running process (`python -m app.worker`) that needs FFmpeg and a
sandbox wrapper such as bubblewrap; it must run on a container or VM host alongside the same
PostgreSQL, Redis, and S3 the API uses. Vercel Functions cannot host it. See
[curation.md](curation.md).

Vercel environment variables are the source of truth for the deployed API. Do not put production
secrets in `backend/.env` and expect them to deploy. A `.env.local` file created by the Vercel CLI
contains a short-lived OIDC token and is git-ignored.

## How the web client is hosted

The web project is a Next.js project whose **Root Directory** is `apps/web`. Vercel uploads the
repository root — the pnpm workspace, lockfile, and shared packages are required — and runs the
install and `next build` inside `apps/web`.

Deploying the `apps/web` directory on its own fails with `Command "npm install" exited with 1`,
because the workspace packages and `pnpm-lock.yaml` live outside that directory and Vercel falls
back to npm. Always deploy the web project from the repository root with the Root Directory set to
`apps/web`.

| Variable | Value | Notes |
| --- | --- | --- |
| `NEXT_PUBLIC_API_URL` | `https://music-platform-api-roan.vercel.app/api/v1` | Inlined into the client bundle at build time. `NEXT_PUBLIC_*` values are public. |

The landing page calls `GET /api/v1/health` directly from the browser, so the web origin must be in
the API’s `CORS_ORIGINS` allowlist. If the API origin changes, update `NEXT_PUBLIC_API_URL` and
redeploy the web project. If the web origin changes, update `CORS_ORIGINS` and redeploy the API.

## Redeploying

`pnpm dlx vercel@latest …` runs the Vercel CLI without a global install. Sign in and link both
projects once; the links are stored in git-ignored `.vercel/` directories.

```bash
pnpm dlx vercel@latest login

# Repository root → web project (Root Directory apps/web)
pnpm dlx vercel@latest link --yes --project music-platform-web

# API project
pnpm dlx vercel@latest link --yes --project music-platform-api --cwd backend
```

Deploy both projects from the repository root:

```bash
# API — uploaded from backend/
pnpm dlx vercel@latest deploy --prod --yes --cwd backend

# Web — uploaded from the repository root; Vercel builds apps/web
pnpm dlx vercel@latest deploy --prod --yes --cwd .
```

Environment variable changes only affect deployments created after the change. For example:

```bash
pnpm dlx vercel@latest env add CORS_ORIGINS production \
  --value '["https://music-platform-web-brown.vercel.app"]' --yes --cwd backend
pnpm dlx vercel@latest deploy --prod --yes --cwd backend
```

The CLI deployments are manual. To deploy on every push to `main`, connect the GitHub repository to
each Vercel project (Project → Settings → Git) and keep the Root Directory values above. The Vercel
GitHub app is not installed on the repository yet, so `vercel git connect` currently fails with
“install the GitHub integration first” until it is installed from <https://github.com/apps/vercel>.

## Verifying a deployment

```bash
curl -s https://music-platform-api-roan.vercel.app/api/v1/health
curl -s -i https://music-platform-api-roan.vercel.app/api/v1/health/ready
curl -s -o /dev/null -w "%{http_code}\n" https://music-platform-api-roan.vercel.app/docs
curl -s -o /dev/null -w "%{http_code}\n" https://music-platform-api-roan.vercel.app/api/v1/openapi.json
curl -s -o /dev/null -w "%{http_code}\n" https://music-platform-web-brown.vercel.app/
```

Then open the web client in a browser: the header pill should read **API online**, the status strip
should say **Connected**, the API reference button should open the deployed Swagger UI, and the
console should be free of errors.

A CORS preflight check:

```bash
curl -s -i -X OPTIONS \
  -H "Origin: https://music-platform-web-brown.vercel.app" \
  -H "Access-Control-Request-Method: GET" \
  https://music-platform-api-roan.vercel.app/api/v1/health
```

The response must include `Access-Control-Allow-Origin: https://music-platform-web-brown.vercel.app`.
Requests from other origins receive no `Access-Control-Allow-Origin` header.

## Current limitations

- The deployed API has no PostgreSQL, Redis, or S3 attached, so `/api/v1/health/ready` returns `503`
  with `{"status":"not_ready","checks":{"database":"unavailable","redis":"unavailable"}}`, and the
  Phase 2 catalogue, media, and curator endpoints return `503` because they need those services. The
  Phase 2 pipeline was verified end to end locally against PostgreSQL, Redis, moto S3, and FFmpeg
  (see [curation.md](curation.md)); the real import has not been run against the Vercel deployment.
- Vercel Functions are stateless request handlers, so the media worker (`python -m app.worker`)
  cannot run there; it needs a long-running container or VM host with FFmpeg and a sandbox wrapper.
- The Phase 2 Curator Desk is API-only (`/api/v1/curator/*` and Swagger); there is no web UI yet.
- Importing a real recording from Openverse on Vercel would also hit the function duration cap
  (`backend/vercel.json` caps at 30 s) on large originals, because `POST /curator/imports`
  downloads and stores the original synchronously. A production deployment should move the
  download into the job queue or run the import from a longer-lived process.
- Only the web client and API are deployed. The desktop shell and mobile apps are not packaged or
  published to app stores, and the desktop static-export UI host is served by Tauri rather than a
  public URL.
- Preview deployments are not in the API’s CORS allowlist and use the default `development`
  environment. Add an origin or a preview configuration before testing previews in a browser.
- Docker Compose has not been run on the original development machine (no Docker installed there).
  The Tauri shell passes `cargo check` in GitHub Actions on Ubuntu, but `tauri dev`, native windows,
  and installers have not been built or smoke-tested on Windows or macOS.

## Related

- [Development guide](development.md)
- [Architecture](architecture.md)
- [Roadmap](roadmap.md)
