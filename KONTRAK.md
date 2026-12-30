# Vt3D (Video to 3D): shared contract

The product name is Vt3D. The folder, package id, container and image names keep `abadi3d`.

Personal app: film an object with an Android phone, get a textured 3D model (GLB) back on the phone.
This file overrides `docs/arsitektur-awal.md` wherever they differ. Only the lead edits this file.

## Parts and ownership
| Dir | What | Runs on |
|---|---|---|
| `pipeline/` | CLI: video or photos -> `model.glb` + `metrics.json` | worker machine, in Docker |
| `server/` | HTTPS job server + `worker.py` that pulls jobs and calls the pipeline | server: Jetson; worker: Jetson or laptop |
| `android/` | Kotlin app: capture, upload, list, offline GLB viewer | Samsung Galaxy A14 4G |

Each agent edits only its own directory and its own report `.laporan/<part>.md`.

## Decisions already made (simplifications of the first design)
- The phone client is the native app, so there is no web UI, cookie session or CSRF.
- Python standard library only on the server (http.server + ssl + sqlite3). One phone, two workers, home LAN or VPN.
- No printed markers and no metric scale in v1. Model units are arbitrary; `metrics.json` says `"scale": "unknown"`.
- No ARCore. A rotation sensor may guide recording if the phone has one; the app must work without it.
- The owner wants everything rendered on the Jetson Nano (arm64, 4 GB); the laptop (amd64) is only an optional fallback worker. The pipeline must therefore run from the same code on both. pycolmap 4.2.1 has no Linux arm64 wheels and bpy/Blender must not be a runtime dependency.
- Geometry engine (decided after measuring both on real videos): silhouette carving, not dense stereo. COLMAP poses, object masks from isnet-general-use (ONNX Runtime, CPU), soft-vote visual hull, smoothing, decimation, blended texture bake. OpenMVS is dropped: rough surface, floating pieces, slow, 4 GB is tight. Prototype: `data/percobaan-awal/siluet/`.
- Quality target set by the owner: a smooth, clean, low-poly model that represents the filmed shape. One closed piece, nothing floating. Fine detail is secondary.
- Known limits to report, not hide: hollows cannot be carved (a cup is solid), very thin parts can vanish, unseen sides are a guess.
- Capture target: one full slow circle, about 40 to 60 s. The app guides it; the pipeline reports the covered arc.
- Gaussian splats and Depth Anything are out of scope for v1.
- Remote access (owner's choice): a Tailscale container on the Jetson forwards raw TCP to port 8443. The server and TLS pinning do not change. The app only needs two server addresses, tried in order: LAN, then VPN. The lead deploys Tailscale.
- Uploads use any unmetered network by default; a setting (default off) allows mobile data.
- The Jetson worker claims `preview` and `detail`. A laptop worker is optional and off by default.
- Low poly, fewer frames or downscaled video are acceptable to fit the hardware, as long as each one is listed in `metrics.json` `compromises[]` (short Indonesian sentences) and shown in the app.

## Pipeline CLI
`run.sh --type video|photos --input <file|dir> --out <dir> --preset preview|detail`
- Exit 0: `<out>/model.glb` and `<out>/metrics.json` both exist and the GLB was re-opened and validated.
- Exit 2: permanent failure (bad capture). Exit 1: anything else. On both, `<out>/error.json` = `{"code": "...", "message": "..."}`.
- Permanent codes: `bad_input`, `too_blurry`, `too_few_views`, `no_poses`, `no_object`. `message` is one short Indonesian sentence telling the user how to re-record.
- Stage changes are printed to stdout as `STAGE <name>`: `frames`, `poses`, `masks`, `mesh`, `texture`, `export`.
- GLB limits: preview 4 MiB, detail 10 MiB. One mesh, one JPEG atlas, Y up, object centred with its base on y=0.
- `metrics.json`: at least `frames_used, frames_registered, reproj_error_px, triangles, glb_bytes, seconds{stage}, peak_rss_mb, scale, arc_deg, silhouette_iou, warnings[], compromises[]`.

## HTTP API, prefix `/v1`, HTTPS port 8443
`Authorization: Bearer <token>` on every request; separate phone and worker tokens. JSON unless binary.
Errors: `{"error": "<code>", "message": "<text>"}` with 400, 401, 403, 404, 409, 413, 416, 507.
| Who | Request | Behaviour |
|---|---|---|
| any | `GET /health` | 200 `{"ok": true}` |
| phone | `POST /jobs` `{key, name, type, sizes[], preset}` | 201 `{id, offset, chunk_bytes}`. Same `key` + same body returns the same job (200); different body 409. `sizes` = byte length of each file in order; video has one. |
| phone | `GET /jobs`, `GET /jobs/{id}` | job objects, newest first |
| phone | `PUT /jobs/{id}/source` | sequential chunk of 4 MiB (last may be shorter), `Content-Range: bytes a-b/total`, `X-Chunk-SHA256`. 200 `{offset}`; wrong start 409 `{offset}`; bad hash 400, offset unchanged. After the last byte the job becomes `queued` atomically. |
| phone | `DELETE /jobs/{id}` | removes job and files; 409 while `running` |
| phone | `GET /jobs/{id}/model.glb` | only when `ready`; Content-Length and ETag |
| worker | `POST /claim` `{presets: [...]}` | oldest due job with one of these presets: 204, or 200 `{id, type, sizes, preset, attempt, lease}` |
| worker | `GET /jobs/{id}/source` | full byte stream |
| worker | `POST /jobs/{id}/heartbeat` `{stage}` | every 30 s, extends the 5 min lease |
| worker | `PUT /jobs/{id}/results/model.glb`, `.../metrics.json` | body + `X-Content-SHA256` |
| worker | `POST /jobs/{id}/finish`, `POST /jobs/{id}/fail` `{permanent, code, message}` | terminal, idempotent for the same attempt |
Worker calls on a job carry `X-Lease`; a stale lease gets 409.
Job object: `{id, name, type, preset, state, stage, bytes, offset, attempts, error, message, metrics, created, updated}`; times are Unix seconds.
States: `uploading -> queued -> running -> ready | failed`; `running -> queued` on lease expiry or temporary failure, at most 3 attempts.
Limits: 2 GiB per job, 120 photos, 12 GiB total store, keep 10 GiB of disk free (507 otherwise). Source is deleted 48 h after a terminal state, results are kept until deleted by the phone.

## TLS
Self-signed certificate. The app pins its SHA-256 fingerprint and does not check the host name, since the LAN address may change. Personal defaults (URL, phone token, fingerprint) come from gitignored `android/local.properties`; an in-app settings screen can change them. Never disable certificate checks generally.

## Rules for every agent
- Plan before building: write `.laporan/<part>-rencana.md` (one page) with the full workflow, official docs consulted (links), assumptions with the test for each, a fallback for each risky step, and expected compromises. If you have already started, write it now, check your code against it, then continue. If the plan fails, switch to the fallback and record why.
- Do not commit, push, delegate, or touch `~/tpt-rfid`, `~/Backup`, `~/.config`, `~/.ssh`, `~/.t3`, or anything in `/home/ahmad/ngobrol` outside `abadi3d/`. Do not contact the Jetson or change Cloudflare.
- Never put secrets, personal names or local addresses in web requests, code, logs or reports.
- Code, comments and commit text in English; app UI text in Indonesian without em/en dashes or emoji. No ASCII separator comments.
- Smallest solution that fully works; standard library or platform first; pin every dependency.
- An assumption is settled by a test on a matching environment, not by argument. Never weaken a check to make it pass.
- Report in `.laporan/<part>.md`: what works with the command that proves it, measured numbers, failed attempts, unverified items. Final message: `selesai|parsial|gagal`, key results, open problems, at most 15 lines.
