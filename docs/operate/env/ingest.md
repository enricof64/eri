[Index](README.md)

# Ingest, OCR and media pipeline

`eri-brain-ingest` pulls documents from Paperless, Nextcloud, AFFiNE, Immich, calendars and other connectors, turns them into text (OCR, audio transcription, video frame descriptions), mirrors them as Markdown and sends them to the RAG. It runs one nightly cycle plus a durable queue worker. The service is defined in the root `docker-compose.yml` with `env_file: .env`, so every variable below can be set in `.env` (see `.env.example` and [configuration](../configuration.md)) and reaches the container. The last section covers the `docs-index` service and a few variables read only by helper tools. Unset means the built-in default shown, unless stated.

## Schedule, liveness and monitoring

The cycle runs at a fixed hour, not on an interval, so it cannot drift into working hours. The hour is read first from the instance settings (System > Jobs); the environment variable is only the fallback when `eri-brain-api` does not answer.

| Variable | Default | What it does |
|---|---|---|
| `INGEST_HOUR` | `1` | Hour of day (cron `hour` field, local time of the container, for example `1` or `1,13`) at which the nightly cycle starts. Used only when the instance setting cannot be read. Prefer changing the hour in the settings page. |
| `INGEST_CATCHUP_DELAY_SECONDS` | `300` | After a restart, if the last scheduled hour passed without a cycle, the missed cycle starts this many seconds after startup (not immediately, so deploy smoke tests do not compete for the LLM). It uses the same job, so two cycles never overlap. |
| `INGEST_LIVENESS_FILE` | `/tmp/ingest-alive` | File the live process touches every minute while the scheduler and queue worker run. The image healthcheck reads it. Keep it in `/tmp`: it describes this container only. |
| `INGEST_STALE_MAX_COUNT` | `50` | Deletion breaker of the stale pass for the Nextcloud and local-folder sources: if one pass would remove more than this many documents AND more than `INGEST_STALE_MAX_RATIO` of the source at once, nothing is deleted and the source is marked failed until the value is raised. A traversal that did not complete never deletes anything. |
| `INGEST_STALE_MAX_RATIO` | `0.2` | Share (0 to 1) of a source's documents that one stale pass may remove; see `INGEST_STALE_MAX_COUNT`. |
| `HC_PING_URL` | unset: no ping | Healthchecks-style URL pinged at the start and end of each cycle (`/start`, `/fail` suffixes are appended). The compose file fills it from `HC_PING_URL_INGEST` in `.env`, so set that name, not this one. This is the real "did the nightly cycle run" alarm. |
| `RAG_QUEUE_POLL_SECONDS` | `15` | Seconds the queue worker sleeps when no `rag_ingest` job is waiting. Lower means faster pickup and more idle requests to the RAG API. |

`HC_PING_URL_INGEST` is a secret-like value (anyone who knows the URL can fake a heartbeat): keep it in `.env` or a secret store and never commit it.

## Sync windows and retention of the incremental scan

Daily-style sources (digest, Paperless, Immich links, calendars) are rescanned over a short rolling window each cycle and reconciled over the whole history now and then. These windows control scanning, not deletion of your stored data; for data expiry see [retention](../retention.md).

| Variable | Default | What it does |
|---|---|---|
| `INCREMENTAL_SYNC_DAYS` | `7` | On a normal cycle a source is rescanned only this many days back (never more than its own configured window). Integer days. |
| `FULL_RESCAN_DAYS` | `7` | A source gets a full-window scan again when its last full scan is at least this many days old. With both values at 7 every cycle is effectively a full scan of the window; raise this to scan less. |
| `DIGEST_DAYS` | `60` | Window, in days, of the digest connector (daily summaries pushed to the RAG). Subject to the two values above. |
| `PHOTO_LINK_INCREMENTAL_DAYS` | `3` | Immich-to-contacts photo linking: on a non-full cycle only photos of the last N days are re-examined. Full-scan cycles use the Immich window from the connection settings. |
| `IMMICH_SELF_NAMES` | unset: nobody is skipped | Comma-separated person names, as you labelled your own face in Immich, that are ignored when counting people per day (appearing in all your own photos carries no information). Matched case-insensitively. Example: `Alex,Alexandra`. |
| `CONN_CACHE_TTL` | `300` | Seconds the ingest caches the per-service connection settings fetched from `eri-brain-api`. On API failure the stale copy is used. Lower it only while testing connector changes. |

## File size limits and exclusions

| Variable | Default | What it does |
|---|---|---|
| `INGEST_MAX_DOC_MB` | `150` | Largest file, in megabytes, read for document-type files (PDF, Office, images, media). Bigger files are skipped and listed in the cycle log. |
| `INGEST_MAX_DATA_MB` | `10` | Same limit for data-type files (`.csv`, `.json`, `.xml`, `.yaml`, `.yml`, `.html`, `.htm`, `.txt`), lower because large data dumps are usually noise that floods the index. |
| `INGEST_EXCLUDED_TAGS` | `nobrain` | Comma-separated Nextcloud system tags (case-insensitive). A folder or file carrying one is skipped, and a tagged folder prunes its whole subtree. |
| `MARKDOWN_DIR` | `/data/markdown` | Where the Markdown mirror of every ingested document is written (the compose file mounts the `markdown` volume there). It also holds the sync state and heartbeat, and the per-person folders removed on erasure. It is not fully rebuildable: back it up and do not delete it. Change it only if you also move the volume mount. |

## Distillation (memories from documents)

The weekly distillation reads the Markdown mirror and extracts memories; the model is chosen in Settings > Models > Background jobs, not here. See [memories from documents](../memories-from-documents.md).

| Variable | Default | What it does |
|---|---|---|
| `DISTILL_MAX_DOCS` | `0` | Maximum documents processed in one distillation run. `0` means no limit. Set a small number to pilot a few documents and inspect the yield before letting the whole queue run. |
| `DISTILL_FULL_DOC_MAX_CHARS` | `350000` | Safety ceiling, in characters. A document longer than this is skipped (with a warning) rather than truncated, because facts must never be invented from a prefix. It also bypasses the classifier for such documents. |

## Auto-tagging

One cheap LLM call per document (title plus the first characters) assigns a category and tags. A failure never blocks ingest. By default it reuses the main LLM endpoint. Only the endpoint overrides are listed here; the on/off switch and the model are configured elsewhere (Settings).

| Variable | Default | What it does |
|---|---|---|
| `AUTOTAG_BASE_URL` | the value of `LLM_BASE_URL` | OpenAI-compatible base URL (ending in `/v1`) used for the tagging call. Set it to send this high-volume, low-difficulty job to a smaller or cheaper endpoint. |
| `AUTOTAG_API_KEY` | the value of `LLM_API_KEY` | Bearer token for that endpoint. A secret: put it in `.env` or a secret store, never in a committed file. Only needed when `AUTOTAG_BASE_URL` points to a different provider. |
| `AUTOTAG_TIMEOUT_S` | `10` | Longest wait for the tagging call on the enqueue path, in seconds. A document that gets no answer is indexed without tags and queued for tagging later. |
| `AUTOTAG_BREAKER_FAILS` | `2` | Failed tagging calls in a row after which the model is treated as down for the rest of the cycle: the remaining documents go straight to the queue. |
| `AUTOTAG_ASYNC` | `off` | `on` = no tagging call on the enqueue path at all; every new document is tagged by the later pass. Needs the eri-rag-api tags route (below) to have any effect on the index. |
| `AUTOTAG_TAGS_ROUTE` | `/v1/documents/tags` | eri-rag-api route the later pass uses to write tags and category on chunks already indexed (no re-embedding). While the route does not exist the queue is kept, not lost. |
| `AUTOTAG_DRAIN_TIMEOUT_S` | `60` | Wait for one tagging call in the later pass (300 s when the model chosen in Settings is a thinking model). |
| `AUTOTAG_DRAIN_BUDGET_S` | `600` | Wall-clock budget of one later pass; what is left waits for the next cycle. |
| `AUTOTAG_MAX_ATTEMPTS` | `6` | Passes after which a document whose tags still cannot be written is dropped from the queue (logged). |
| `AUTOTAG_PENDING_MAX` | `5000` | Size cap of the queue (`.autotag-pending.json` next to the ingest state; it holds document identities and titles, never text). |

The later pass runs right after each cycle, once the cycle has reported its status, so a slow or absent model delays tags, never indexing.

## Memory of the resident ingest (extraction child, enrich job)

The resident ingest no longer extracts files itself, and no longer runs the LLM passes itself: whatever those allocate goes back to the system when the process that did the work exits.

| Variable | Default | What it does |
|---|---|---|
| `INGEST_EXTRACT_ISOLATION` | `child` | `child` = Nextcloud files are extracted in a child process with the limits below (the content hash is streamed from the downloaded file); `inline` = in the ingest process, as before (rollback). |
| `INGEST_EXTRACT_MAX_MB` | `2048` | Address-space limit of the extraction child (`RLIMIT_AS`), inherited by LibreOffice and ffmpeg. A file that needs more kills the child, not the ingest. `0` = no limit. |
| `INGEST_EXTRACT_CPU_S` | `7200` | CPU-seconds limit of one extraction child (`RLIMIT_CPU`). |
| `INGEST_EXTRACT_TIMEOUT_S` | `1800` (or `MEDIA_TRANSCRIBE_TIMEOUT` + 300 if larger) | Wall-clock limit for one file; past it the child's whole process group is killed. |
| `INGEST_EXTRACT_CHILD_FILES` | `1` | Files one child extracts before it exits. `1` = memory back after every file (about 0.1 s more per file). |
| `INGEST_EXTRACT_RECYCLE_MB` | `300` | A child whose peak RSS passed this is replaced after its current file. |
| `INGEST_EXTRACT_MAX_ATTEMPTS` | `3` | A file that killed the child this many times is left alone until its ETag changes (state `extract-failed`). |
| `INGEST_ENRICH_MODE` | `subprocess` | Where tagging of new documents and the weekly distillation run: `subprocess` = the one-shot `python enrich.py` job in the same container, started by the scheduler; `external` = not by the ingest at all (a host cron runs `docker compose run --rm eri-brain-ingest python enrich.py all`); `inline` = inside the resident process, as before. |
| `ENRICH_DISTILL_TIMEOUT_S` | `21600` | Longest run of the weekly distillation job before it is stopped. |

## OCR, vision and speech endpoints

PDF and image text comes from the OCR proxy (`OCR_PROXY_URL`; without it files with no text layer are skipped with a warning). The variables below cover the vision model, which describes images and video frames, and the speech-to-text service for audio.

| Variable | Default | What it does |
|---|---|---|
| `VISION_URL` | the value of `LLM_BASE_URL` | OpenAI-compatible base URL (`/chat/completions` is appended) of a vision-capable model, used to describe video frames. Unset (not defined at all), it falls back to `LLM_BASE_URL`. Caution: the compose file passes `VISION_URL: ${VISION_URL:-}`, so when it is not set in `.env` the container receives an empty string, the fallback does not apply and video frame descriptions fail. Set it explicitly (usually to the same value as `LLM_BASE_URL`). |
| `SPEACHES_URL` | unset: audio is not transcribed | Base URL of an OpenAI-compatible speech service (Speaches or similar) exposing `/v1/audio/transcriptions`; a trailing slash is stripped. Unset, audio and the sound track of videos are indexed without a transcript and a warning is logged per file. |
| `ASR_MODEL` | `deepdml/faster-whisper-large-v3-turbo-ct2` | Model name sent to the speech service with each transcription request. Must be a model the service at `SPEACHES_URL` serves. |

URLs may carry internal hostnames; keep them in `.env`. If the speech or vision service needs authentication it is the one in `LLM_API_KEY`, not a separate secret.

## Audio and video

Media files are converted with `ffmpeg` to 16 kHz mono audio for transcription; videos also get a few still frames described by the vision model.

| Variable | Default | What it does |
|---|---|---|
| `MEDIA_MAX_SECONDS` | `1800` | Seconds of audio kept from a media file before transcription (ffmpeg `-t`). Longer recordings are cut, not skipped. |
| `MEDIA_TRANSCRIBE_TIMEOUT` | `900` | Seconds allowed for the ffmpeg conversion and, separately, for the transcription HTTP request. Raise it for slow CPU speech services; a timeout drops that file's transcript with a warning. |
| `VIDEO_FRAME_COUNT` | `6` | Number of frames sampled from each video for description (minimum 1). Frames are spread evenly across the duration. |
| `VIDEO_FRAME_INTERVAL_SECONDS` | `30` | Spacing between frames, in seconds, used only when the video duration cannot be read (ffprobe fails or reports under 1 s). Otherwise the frames are evenly spread and this is ignored. |

## Handing a source to another engine (parity tools)

All off by default. Used to run a second ingest engine on one source at a time and compare it with this one before switching (eri-rust plan, connectors P0). The log and the recordings hold real document identities: they are written `0600` in `0700` folders, refused inside a git checkout, and stay on the server.

| Variable | Default | What it does |
|---|---|---|
| `INGEST_SOURCES_OFF` | unset | Comma-separated source ids or connector keys to switch off (`affine,hinotes`). The job body never runs (no listing, no fetch, no purge) and the status is `retired`. `INGEST_SIYUAN=off` is the same thing for `siyuan`. Not to be confused with the next one, where the source stays on and another engine runs it. |
| `INGEST_PIM` | `off` | `on` turns on the `pim` source: each contact of the address book kept by eri-pim (names, nickname, job, birthday, relationships, description), its **confirmed** notes (never a `to_review`, sensitive or fact-marked sensitive note) and the one-line summaries of its timeline, one document per person, per scope (each person's own book and the shared one; `chiara` never lands in another scope), read through the Brain's `/v1/crm` routes, never from the database. No phone number and no e-mail address are indexed. Incremental by content hash; a person who left the book is deleted from the index, but only after a pass that read everything. Needs `CRM_BACKEND=pim` on eri-brain-api: against an external CRM the pass stops by itself. Off, the job never runs and the status is `retired`. Turn `monica` (and `monica-photo-link`) off in `INGEST_SOURCES_OFF` once the contacts live in eri-pim, so a person is not indexed twice. `INGEST_SOURCES_OFF=pim` wins over `on`. |
| `INGEST_EXTERNAL_SOURCES` | unset | Comma-separated source names (`paperless,monica`) that another engine runs. This service does not run them at all (no listing, no state write, no stale deletion) and publishes their status as `delegated`. Remove a name to give the source back. |
| `INGEST_DECISION_LOG` | unset | Path of a JSON-lines file: one line per decision of the pass (`enqueue` per part, `delete` stale, `evict` on owner change, `distill` candidate) with user, source, doc_id, content_hash, pipeline_version and part index. |
| `INGEST_DECISION_INPUTS` | unset | `1` = next to the decision log, save per cycle the inputs of those decisions (the known-documents map read from eri-rag-api for each source, and the state at cycle start), so a dry run can replay the same snapshot. |
| `INGEST_RECORD_DIR` | unset | Folder where the raw WebDAV PROPFIND answers of each cycle are saved (`<cycle>/<source>-<account>/NNNNN.body` + `index.jsonl`), to replay a listing byte for byte. |

The connector catalogue a non-Python engine reads is `shared/ingest-golden/connectors.catalog.json` (`cd packages && python -m brain_core.connectors.export_catalog --write`), and the golden vectors of the re-embedding traps are `shared/ingest-golden/vectors.json` (`python3 shared/ingest-golden/gen.py`); both are checked by the test suites.

## Connector endpoints and one-off tools

| Variable | Default | What it does |
|---|---|---|
| `AFFINE_MCP_URL` | unset: derived from `AFFINE_URL` | Template of the AFFiNE MCP endpoint, containing `/workspaces/<id>/mcp`; the workspace id is replaced per workspace. Unset, it is built as `<AFFINE_URL>/api/workspaces/<AFFINE_WORKSPACE_ID>/mcp`. Set it only for a non-standard path or reverse proxy. May include a host on your network: do not commit real hosts. |
| `BACKFILL_PAGES_STATE` | `/tmp/backfill-pages.json` | State file of the one-off `eri-brain-ingest/backfill_pages.py` tool (documents already tried without result). It is the default of its `--state` option; the nightly cycle does not read it. Point it at a persistent path to resume across container restarts. |

## docs-index and helper tools

`DOCS_EMBED_ID` belongs to the optional `docs-index` service (`docs-index/deploy/docker-compose.docs.yml`). The other three variables are read only by benchmark scripts under `docs/benchmarks/tools/`, not by a running service.

| Variable | Default | What it does |
|---|---|---|
| `DOCS_EMBED_ID` | `bge-m3-fp16` | Label of the vector space recorded in the index manifest. The index build and the service must use the same value, or the service refuses to mix query vectors with the stored ones. Change it (in both places) only when you switch to a different embedding model; it does not select the model, `EMBED_MODEL` does. |
| `INGEST_ONLY` | all benchmark variants | Benchmark helper: comma-separated variant names to ingest in `docs/benchmarks/tools/retrieval.py`. Test only. |
| `PER_DOC` | `3` | Benchmark helper: number of generated questions per document in `docs/benchmarks/tools/retrieval.py`. Test only. |
| `OCR_THREADS` | `8` | Benchmark helper: CPU threads for PaddleOCR in `docs/benchmarks/tools/ocr_max_side.py` (see [OCR max side](../../benchmarks/ocr-max-side.md)). Test only. |

## Unused

| Variable | Default | What it does |
|---|---|---|
| `OCR_URL` | the value of `VISION_URL` | No reader in the code (it is parsed in `eri-brain-ingest/ingest_core/config.py` and imported by `ingest.py`, but never used). Real OCR goes through `OCR_PROXY_URL`. Setting it has no effect. |
