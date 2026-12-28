# Curation runbook

How a recording gets from an approved provider into the public catalogue, and how to run the
pipeline yourself. For the rules behind each step read [licensing policy](licensing-policy.md) and
[sources and terms review](sources.md).

## Pipeline at a glance

```text
Curator Desk / API                 API transaction                         Worker (no egress)
──────────────────                 ───────────────                         ──────────────────
search provider  ──►  pick id  ──►  re-fetch record by id
                                    build evidence snapshot
                                    licence gate  ── fail ──► 422, nothing stored
                                    fetch media (approved hosts only)
                                    store original in S3 (+sha256)
                                    evidence row (passed, unapproved)
                                    processing_job (queued) ──► Redis RPUSH (or DB sweep)
                                                                    claim job (Postgres)
                                                                    re-run licence gate on stored evidence
                                                                    verify original sha256
                                                                    sandboxed FFmpeg:
                                                                      HLS 64k/128k/256k AAC
                                                                      waveform.json
                                                                      download.m4a
                                                                      ATTRIBUTION.txt
                                                                    upload derivatives
                                                                    track → in_review
review evidence + landing page  ──► approve ──► re-run gate on stored snapshot
                                                 require 4 ready assets
                                                 evidence approved_at/by
                                                 track → published (DB trigger re-checks)
                                    public catalogue + media endpoints
```

Track statuses: `processing` → `in_review` → `published`; exceptions `processing_failed`,
`rejected` (terminal here, kept for audit), `unpublished` (takedown).

## Prerequisites

| Component | Version used | Needed for |
| --- | --- | --- |
| PostgreSQL | 16.2 local (embedded pgserver); 17 in CI and Compose | schema, migrations, jobs, publish gate |
| Redis | 8.12 local; 7 in CI and Compose | wake-up notifications for the worker |
| S3-compatible storage | moto 5.2.7 server locally; MinIO or AWS S3 otherwise | private media bucket |
| FFmpeg | 9.0.2 local (CI installs the distro package) | worker media pipeline |
| Python | 3.12 via `uv` | API and worker |

Migrations seed the five allowlisted licences and the `openverse` source row. The bucket is **not**
created by the API; create it once, private (the Compose `minio-init` service does this for MinIO).

## Option A — Docker Compose infrastructure

```bash
docker compose up -d                    # PostgreSQL 17, Redis 7, MinIO, Mailpit
cp .env.example .env                    # set CURATOR_API_TOKEN, leave FFMPEG_BINARY as ffmpeg
uv run --directory backend alembic upgrade head
uv run --directory backend uvicorn app.main:app --reload --port 8000
# second terminal, with FFmpeg installed on the host:
uv run --directory backend python -m app.worker
```

> Docker was not available on the machine where Phase 2 was assembled, so `docker-compose.yml`
> itself remains unverified locally. CI exercises the same PostgreSQL 17 + Redis 7 + FFmpeg
> integration tests in service containers on Ubuntu.

## Option B — Portable local stack without Docker (what was actually run)

Phase 2 was verified end to end on Windows with portable tools outside the repository (nothing in
this list is committed):

1. **PostgreSQL** through the `pgserver` dev dependency (embedded PostgreSQL 16.2). A small holder
   process starts it and prints the URL:

   ```powershell
   uv run --directory backend python -c "import pgserver, pathlib, time; s = pgserver.get_server(pathlib.Path(r'C:\temp\mp-tools\pgdata'), cleanup_mode=None); pathlib.Path(r'C:\temp\mp-tools\pg.uri').write_text(s.get_uri().replace('postgresql://','postgresql+asyncpg://',1)); time.sleep(10**9)"
   ```

2. **Redis** from the official Windows ZIP build started with persistence disabled:
   `redis-server.exe --save "" --appendonly no`.
3. **S3** through the moto development server (needs the `moto[server,s3]` dev extra):
   `uv run --directory backend moto_server -H 127.0.0.1 -p 5055`. Create the private bucket once:

   ```powershell
   $env:S3_ENDPOINT_URL = "http://127.0.0.1:5055"
   uv run --directory backend python -c "from app.core.config import Settings; from app.core.storage import ensure_bucket; print(ensure_bucket(Settings()))"
   ```

4. **FFmpeg** static build unpacked to a tools directory; point `FFMPEG_BINARY` at it.

Then migrate, start the API, and start the worker:

```powershell
$env:DATABASE_URL = (Get-Content "$env:TEMP\mp-tools\pg.uri" -Raw).Trim()
$env:REDIS_URL = "redis://127.0.0.1:6379/1"
$env:S3_ENDPOINT_URL = "http://127.0.0.1:5055"
$env:S3_ACCESS_KEY = "testing"; $env:S3_SECRET_KEY = "testing"
$env:CURATOR_API_TOKEN = "choose-a-long-random-token"
$env:FFMPEG_BINARY = "$env:TEMP\mp-tools\bin\ffmpeg.exe"

uv run --directory backend alembic upgrade head
uv run --directory backend uvicorn app.main:app --port 8000
uv run --directory backend python -m app.worker            # add --once to drain and exit
```

`python -m app.worker --once [--max-jobs N]` processes queued and stale jobs until the queue is
empty and exits; use it in scripts and tests. Without `--once` the worker blocks on the Redis list
and also sweeps PostgreSQL every poll, so a lost Redis notification only delays a job.

## Curator API walkthrough

All curator routes live under `/api/v1/curator` and require
`Authorization: Bearer $CURATOR_API_TOKEN`. If `CURATOR_API_TOKEN` is empty the whole desk returns
`503 curator_disabled`; a missing or wrong token returns `401 invalid_curator_token`.

```bash
API=http://localhost:8000/api/v1
AUTH="Authorization: Bearer $CURATOR_API_TOKEN"

# 1. Approved sources and their terms metadata
curl -s -H "$AUTH" $API/curator/sources

# 2. Search (avoid repeated searches: anonymous Openverse search is limited, see docs/sources.md)
curl -s -H "$AUTH" "$API/curator/search?q=piano&page=1&page_size=10"

# 3. Import one record by provider id (re-fetches it, runs the gate, downloads the original)
curl -s -X POST -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"source":"openverse","provider_record_id":"<uuid>"}' \
  $API/curator/imports

# 4. Run the worker (separate terminal): python -m app.worker --once

# 5. Inspect evidence, assets, jobs and the audit trail
curl -s -H "$AUTH" $API/curator/tracks/<track_id>

# 6. Review the landing page, then approve (publish) or reject
curl -s -X POST -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"notes":"Commons file page confirms CC0 and author."}' \
  $API/curator/tracks/<track_id>/approve
curl -s -X POST -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"reason":"Landing page licence differs from API metadata."}' \
  $API/curator/tracks/<track_id>/reject

# 7. Takedown / retry after a processing failure
curl -s -X POST -H "$AUTH" -H "Content-Type: application/json" \
  -d '{"reason":"Rights holder request."}' $API/curator/tracks/<track_id>/unpublish
curl -s -X POST -H "$AUTH" $API/curator/tracks/<track_id>/retry

# 8. Jobs and listings
curl -s -H "$AUTH" "$API/curator/jobs?status=failed"
curl -s -H "$AUTH" "$API/curator/tracks?status=in_review"
```

Public catalogue and media (no token, published tracks only):

| Endpoint | Returns |
| --- | --- |
| `GET /api/v1/tracks?q=&licence=&artist_id=&page=&page_size=` | Published tracks with artist, release, licence, attribution, stream/waveform/download URLs |
| `GET /api/v1/tracks/{id}` | Track plus provenance, the full evidence snapshot and its SHA-256 digest, changes notice |
| `GET /api/v1/artists`, `/artists/{id}` | Artists with published tracks and releases |
| `GET /api/v1/releases`, `/releases/{id}` | Releases with published tracks |
| `GET /api/v1/licences`, `/licences/{id}` | Allowlisted licences and what they permit |
| `GET /api/v1/media/tracks/{id}/hls/master.m3u8` and `/{rendition}/playlist.m3u8` | HLS playlists with relative URIs |
| `GET /api/v1/media/tracks/{id}/hls/{rendition}/segment_*.ts` | `302` to a short-lived presigned bucket URL (only paths listed in the asset manifest) |
| `GET /api/v1/media/tracks/{id}/waveform.json` | 240-bucket normalised peak waveform |
| `GET /api/v1/media/tracks/{id}/attribution.txt` | Plain-text attribution, licence, source, changes and provider notice |
| `GET /api/v1/tracks/{id}/download` | Licence-gated download manifest: presigned `.m4a` + `ATTRIBUTION.txt`, licence, attribution, expiry (`403 download_not_permitted` when the evidence/licence does not permit downloads, `404` when not published) |

## What the licence gate enforces

The same rules run in three places: at import (refuse with `422`, nothing stored), at approve / in
the worker (re-evaluate the stored snapshot and digest), and in PostgreSQL as a `BEFORE INSERT OR
UPDATE` trigger on `tracks` (last line of defence). A track can be `published` only when:

- `published_at` is set;
- its licence is allowlisted and `allows_streaming` is true;
- a `licence_evidence` row for the same track and licence has `decision = 'passed'`,
  non-blank `approved_by`, `approved_at`, a 64-hex `snapshot_sha256`, the snapshot's
  `mapped_licence_id` equal to the track licence, `gate_version = 'licence-gate/1'`, and non-empty
  attribution text, landing URL, download URL and upstream licence URL;
- ready (`status = 'ready'`) media assets exist for `hls_master`, `waveform`, `download`, and
  `attribution_sidecar`.

The pure gate also requires: allowlisted `(upstream licence, version)` mapping; HTTPS URLs on
approved hosts for the landing page and media (`commons.wikimedia.org`, `upload.wikimedia.org` for
`wikimedia_audio`); approved upstream provider (`wikimedia_audio`, `download_allowed`); a creator
name; attribution text that names the creator for attribution licences; landing and download URLs
on the matching approved hosts; and a snapshot digest that matches its contents. Evidence
snapshots are stored verbatim and hashed with SHA-256; tampering with a stored snapshot makes the
digest fail and blocks approval and downloads.

## Failure handling

Worker failure codes are stable strings stored on the job (`error_code`, `error_message`) and in
the audit trail; the track status reason starts with the code.

| Code | Class | Meaning / operator action |
| --- | --- | --- |
| `unsupported_media` | permanent | FFmpeg cannot read the original as audio. Reject the track or fix the provider record and re-import. |
| `media_too_long` | permanent | Duration exceeds `MAX_AUDIO_DURATION_SECONDS`. |
| `empty_audio` | permanent | No audio samples were produced for the waveform. |
| `original_checksum_mismatch` | permanent | Bytes in storage no longer match the checksum recorded at import. Do not publish; re-import. |
| `original_missing` / `track_missing` | permanent | Evidence/asset/job inconsistency; inspect the database. |
| `licence_gate_failed` | permanent | Stored evidence no longer passes the gate when the worker re-checks it. A rejected evidence row is recorded; the track goes to `processing_failed`. |
| `ffmpeg_output_missing` | permanent | FFmpeg exited 0 but an expected playlist/segment/derivative is missing. |
| `ffmpeg_timeout` | permanent | Exceeded `FFMPEG_TIMEOUT_SECONDS`; the process tree is killed. |
| `ffmpeg_failed` | permanent | FFmpeg exited non-zero while producing derivatives. |
| `ffmpeg_not_found` | permanent | `FFMPEG_BINARY` cannot be resolved on the worker host. |
| `storage_unavailable` | transient | S3 read/write failed. Job is re-queued while attempts remain. |
| `worker_io_error` | transient | Local work directory I/O failed. Job is re-queued while attempts remain. |
| `worker_error` | transient | Unexpected exception; logged with stack trace, re-queued while attempts remain. |
| `worker_interrupted` | permanent | A stale `running` job was reclaimed after its attempt budget was already spent. |
| `track_not_processing` | skip | The curator rejected the track while the job was queued; nothing was transcoded. |

- **Attempts.** `WORKER_MAX_ATTEMPTS` (default 2) bounds transient retries. Retries re-enqueue in
  Redis and are also picked up by the database sweep.
- **Stale jobs.** A `running` job whose `started_at` is older than `WORKER_STALE_JOB_SECONDS`
  (default 900) is reclaimed by the next sweep. A fresh `running` job is never stolen.
- **Curator actions.** `processing_failed` tracks can be `retry`ed (new job, attempts reset) or
  `rejected`. Rejected tracks cannot be approved or retried. Published tracks must be
  `unpublished` before they can be rejected.
- **Approval blocked.** If the gate fails at approve time, a rejected evidence row is stored, the
  track becomes `rejected` with the reasons, an audit event `publish_blocked` is recorded, and the
  API returns `409 licence_gate_failed` with a `reasons` array. If processing is incomplete the
  same path reports the missing ready asset kinds.

## Worker sandbox

- FFmpeg is always launched as an argument vector (never a shell string) from
  `app.worker.sandbox.run_sandboxed`, in a fresh per-job temporary directory, with `cwd` set to the
  work directory, a scrubbed environment (`PATH`, `SYSTEMROOT`/`WINDIR`/`COMSPEC`, and
  `HOME`/`USERPROFILE`/`TMP`/`TEMP`/`TMPDIR` redirected inside the work directory, `LC_ALL=C`), and
  its own process group/session. On timeout the whole process tree is terminated.
- `FFMPEG_SANDBOX_PREFIX` is split with `shlex.split` and prepended to the FFmpeg argv; every
  `{workdir}` token is replaced with the per-job directory. Set it to a network-isolating wrapper,
  for example bubblewrap:

  ```text
  FFMPEG_SANDBOX_PREFIX=bwrap --unshare-net --die-with-parent --ro-bind / / --bind {workdir} {workdir}
  ```

- With `ENVIRONMENT=production`, the worker refuses to start (`SandboxPolicyError`) unless the
  prefix contains `--unshare-net` or `--net=none`.
- **Honest limitation.** Without a prefix, local development runs FFmpeg as a normal child process
  — the timeout, scrubbed environment, work directory, and argv construction still apply, but it is
  not OS-isolated and has host network access. The bubblewrap path was not executed on the Windows
  machine where Phase 2 was built and is not covered by CI; test it on your Linux host before
  relying on it.

## Tests and fixtures

Run everything with real PostgreSQL, Redis and FFmpeg:

```bash
TEST_DATABASE_URL=postgresql+asyncpg://musicplatform:musicplatform@localhost:5432/musicplatform \
TEST_REDIS_URL=redis://localhost:6379/15 \
TEST_FFMPEG_BINARY=ffmpeg \
uv run --directory backend pytest
```

| Variable | When unset |
| --- | --- |
| `TEST_DATABASE_URL` | DB/worker/API integration tests are skipped (they run `alembic upgrade head` once per session and truncate catalogue tables per test) |
| `TEST_REDIS_URL` | the same integration tests are skipped; the Redis DB is flushed per test |
| `TEST_FFMPEG_BINARY` | worker integration tests are skipped; pure unit tests that fake the FFmpeg binary still run |

Pure unit tests (licence gate, Openverse adapter contract, media fetch validation, slugs, storage,
worker sandbox/command/waveform/trigger-independent logic, policy/doc register checks, OpenAPI
schema, curator auth) always run. Integration coverage includes: the PostgreSQL publish gate
(every evidence and asset precondition plus the streaming-disallowed licence, and the control path);
the full import → FFmpeg worker → approve → public catalogue/media flow; licence-gate refusals at
import and approve; download permission re-checks; corrupt media, checksum mismatch, storage
outage retry and budget exhaustion, stale-job reclaim and `worker_interrupted`, reject-while-queued
skip, and the worker-side gate re-check.

Fixtures in `backend/tests/fixtures/`: `tone-4s.wav` (deterministic 4-second 8 kHz mono tone with a
silence gap, generated by `backend/scripts/generate_test_audio.py`), `corrupt-audio.bin`,
`openverse_record_cc0.json` and `openverse_search_page.json` (recorded from the real Openverse API
on 2026-12-28, with attribution text and URLs untouched). Tests never call Openverse or Wikimedia.

## Verified run (2026-12-28)

One real openly licensed recording was taken through the entire pipeline against the portable
local stack described in Option B (embedded PostgreSQL 16.2, Redis 8.12 at DB 1, moto 5.2.7 S3 at
`127.0.0.1:5055`, FFmpeg 9.0.2, API on `127.0.0.1:8010`). Nothing in this run used fixture media
or a fake provider.

| Step | Result |
| --- | --- |
| Source | Openverse `GET /v1/audio/d96f3587-c79d-4ad2-94f4-6871fd75bb05/` — “Frederic Chopin Piano Sonata No.2 in B flat minor Op35 - III Marche Funebre” by Frédéric Chopin, `cc0` 1.0, upstream `wikimedia_audio`, landing <https://commons.wikimedia.org/w/index.php?curid=46103355>, original `upload.wikimedia.org/.../Frederic_Chopin_Piano_Sonata_No.2_in_B_flat_minor_Op35_-_III_Marche_Funebre.ogg` (7,737,214 bytes, 589.04 s) |
| Import | `POST /api/v1/curator/imports` with `{"source":"openverse","provider_record_id":"d96f3587-c79d-4ad2-94f4-6871fd75bb05"}` → `201` in 5.7 s; track `4767380c-b178-43b1-b7a8-a82a2d2179bd`, status `processing`; licence gate `passed`; evidence snapshot SHA-256 `2fab632cc414c8d0478f1fad9536f43a7b7641a34449ead385d4c0fbcc3b2133`; original stored in S3 and hashed; one queued `media_pipeline` job; audit event `imported` (actor `demo-curator`) |
| Worker | `python -m app.worker --once` → job `succeeded`, attempt 1, 144.3 s wall time; audit event `processing_succeeded` (actor `media-worker`); track moved to `in_review` |
| Derivatives | `hls_master` 270 bytes with 3 renditions (64k, 128k, 256k; 148 four-second segments each), `waveform` 1,748 bytes (240 buckets, 589.021 s), `download` 14,278,240 bytes (`audio/mp4`, AAC-LC 192 kb/s stereo 44.1 kHz), `attribution_sidecar` 1,223 bytes, plus the ready `original` |
| Approval | `POST /api/v1/curator/tracks/{id}/approve` with review notes → `200`, status `published`, `published_at` set; audit event `published`; approval recorded `approved_by = demo-curator` |
| Public catalogue | `GET /api/v1/tracks?q=chopin&page_size=10` → `total: 1`; `GET /api/v1/tracks/{id}` → provenance (Openverse → Wikimedia Commons), full evidence snapshot, digest, attribution, changes notice, download notice; `/artists`, `/artists/{id}`, `/releases`, `/releases/{id}`, `/licences`, `/licences/cc0-1.0` all `200` with the track listed under artist and release |
| HLS | `master.m3u8` lists `64k/128k/256k/playlist.m3u8`; each playlist has 148 segments (`segment_00000.ts` … `segment_00147.ts`); `GET …/hls/256k/segment_00000.ts` → `302` to a presigned `127.0.0.1:5055` URL, which returned `200`, 117,688 bytes, first byte `0x47` (MPEG-TS sync); an unlisted segment name → `404 media_not_found`; a traversal-style path → `404` |
| Waveform and sidecar | `waveform.json` → `200`, 240 buckets, peaks 0.0008–0.5145; `attribution.txt` → `200`, includes creator, licence URL, source URL, evidence digest, changes notice and “Made using Openverse. Not endorsed or certified by Openverse.” |
| Download | `GET /api/v1/tracks/{id}/download` → `200` manifest with presigned `.m4a` (14,278,240 bytes, sha256 `4c1e4f20…`) and `ATTRIBUTION.txt` (1,223 bytes, sha256 `352d1c15…`), both valid for 300 s; both presigned URLs downloaded `200` with matching sizes; `ffmpeg -i` on the `.m4a` shows `title`, `artist: Frédéric Chopin`, `album`, `copyright: CC0 1.0 Universal (…)`, `description` (attribution text) and `comment` (attribution + licence + changes notice + source) |
| Negative checks | Unknown track id → `404 track_not_found`; `/api/v1/curator/tracks` without a token → `401 invalid_curator_token` |

The Wikimedia Commons file page (`curid=46103355`) was checked as part of this run: it confirms
the CC0 1.0 Universal public domain dedication and author Frédéric Chopin (performer Andreas
Xenopoulos; source Musopen), matching the stored evidence snapshot.

What this run did **not** cover: the Vercel deployment (no managed PostgreSQL/Redis/S3 attached, so
the catalogue returns `503` there), Docker Compose, and the bubblewrap sandbox prefix (Windows host).
Those remain unverified as noted below and in [roadmap.md](roadmap.md).

## Known gaps (Phase 2)

- No Curator Desk web UI yet; curation is done through the API and `/docs`. A UI is planned.
- Curator authentication is a single shared bearer token; per-curator accounts arrive with Phase 3.
- No managed PostgreSQL/Redis/S3 is attached to the Vercel deployment, so the live instance serves
  the landing shell and liveness only (`/health/ready` returns 503); the catalogue is exercised
  locally and in CI.
- The bubblewrap sandbox prefix and `docker-compose.yml` are unverified on the Phase 2 build
  machine (no Linux/Docker); see above.
