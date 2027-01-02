[Index](README.md)

# Host scripts, guards and CI

These variables belong to the scripts that run on the host (cron jobs, installer helpers, one-off importers) and to the CI workflows, not to the compose services. Set the host-script ones in the environment of the cron job or in the env file your job wrapper reads (see [host scripts](../host-scripts.md)); they are read when the script starts, so no container restart is involved. Nothing here is a secret unless the entry says so.

## Deploy guard (memory gate of the gitops deploy)

The scheduled compose deploy runs every few minutes and skips a run when memory is tight (`scripts/host/gitops_guard.py`). One "tick" below is one run, so with a 10-minute cron a count of 12 is two hours.

| Variable | Default | What it does |
|---|---|---|
| `GUARD_MIN_AVAIL_GB` | `10` | Minimum `MemAvailable` in GB. Below it the deploy is always postponed. |
| `GUARD_AVAIL_OVERRIDE_GB` | `16` | With at least this much RAM available the swap level is ignored (a compressed swap is full by design). |
| `GUARD_MAX_SWAP_PCT` | `85` | Between the two thresholds above, the deploy is postponed when swap use is higher than this percentage. |
| `GUARD_ALERT_AFTER` | `12` | Consecutive postponements before the first alert (12 ticks of 10 minutes is about 2 h). |
| `GUARD_REALERT_EVERY` | `144` | Postponements between repeated alerts after the first (144 ticks is about 24 h). |
| `GUARD_FORCE_AFTER` | `432` | After this many consecutive postponements the guard returns "force" and the deploy runs anyway with its own safety checks (about 72 h). A successful run resets the streak. |

Keep `GUARD_MIN_AVAIL_GB` below `GUARD_AVAIL_OVERRIDE_GB`. Lower the force threshold if a deploy that waits for days would be worse for you than a deploy under memory pressure.

## Alerts and infra notifications

The host jobs post signed events to the brain-assist infra webhook (`/v1/internal/push/infra`) through `scripts/host/infra_notify.py` and the backup script.

| Variable | Default | What it does |
|---|---|---|
| `ERI_INFRA_URL` | unset: no notification is sent | Full URL of the signed infra webhook, for example `https://assist.example.org/v1/internal/push/infra`. Read by the backup script and the host notifier. |
| `HERMES_INFRA_SECRET` | unset: no notification is sent | Shared HMAC secret used to sign the body (`X-Hub-Signature-256: sha256=...`). The name is a legacy one, kept for compatibility. Keep it in the token file of the host job, never in the repository. |
| `ALERT_WARN_COOLDOWN_S` | `21600` (6 hours) | Seconds between two low-priority notifications for the same warning alert, so a flapping rule does not buzz the phone. Critical alerts are not throttled by it. |

If either of the first two is empty the backup script silently skips its notification, so a missing value looks like "no alerts" rather than an error.

## Scheduled memory jobs

The nightly insights job (`scripts/insights.py`) and the weekly consolidation (`scripts/full-consolidation.py`) cap how much they ask the model. Defaults are conservative on purpose.

| Variable | Default | What it does |
|---|---|---|
| `INSIGHTS_MAX_MEMORIES` | `160` | Memories shown to the model per person. Beyond this the prompt stops fitting the useful window and quality drops. |
| `INSIGHTS_MIN_MEMORIES` | `20` | Below this many memories nothing is asked; with a handful of memories a "contradiction" is usually the model filling a gap. |
| `INSIGHTS_MAX_PER_USER` | `5` | Maximum insights kept per person per run. |
| `REFLECT_MAX_LLM_CALLS` | `3` | Model calls the reflect step may make per run (one call per person). |
| `REFLECT_MAX_NEW` | `5` | New beliefs the reflect step may propose per run. |
| `REFLECT_RECENT` | `80` | How many of the most recent memories the reflect step looks at. |
| `SIM_THRESHOLD` | `0.85` | Cosine-similarity floor for two memories to be candidate duplicates in the full consolidation. Lower finds more candidates and more false merges. |
| `MAX_CLUSTERS` | `40` | Safety cap on model calls (one per candidate cluster) in one consolidation run. Unprocessed clusters wait for the next run. |
| `SUPERSESSION_REPORT_DAYS` | `7` | Days covered by `scripts/memory-supersession-report.py` (the `--days` option overrides it). |

The reflect step only runs when both `BRAIN_BELIEFS_ENABLED` and `BRAIN_REFLECT_ENABLED` are on, and the insights job only when `BRAIN_INSIGHTS_ENABLED` is. Set `DRY_RUN=1` to preview what these jobs would write.

The model endpoint these scripts call is set by `LLM_URL` (the full chat-completions URL, for example `http://litellm.example:4000/v1/chat/completions`). It is the older form: if it is empty the scripts use `LLM_BASE_URL` plus `/chat/completions`. There is no default, and a script without either exits with an error naming the missing setting.

| Variable | Default | What it does |
|---|---|---|
| `LLM_URL` | unset: falls back to `LLM_BASE_URL` | Full chat-completions URL used by the consolidation, categorisation and backfill scripts. Prefer `LLM_BASE_URL` for new setups. |

## Wiki import from SiYuan

`scripts/siyuan_to_wiki.py` imports SiYuan notebooks into the native wiki. It is a dry run unless `--apply` is passed. Tokens must be in the environment, never on the command line. Related: `SIYUAN_URL` (default `http://127.0.0.1:6806`) and `SIYUAN_TOKEN`.

| Variable | Default | What it does |
|---|---|---|
| `WIKI_API_URL` | `http://127.0.0.1:8050/v1/internal/wiki` | Base URL of the internal wiki API the pages are written through (`--wiki-url`). |
| `WIKI_API_TOKEN` | unset: the script exits | Token for the internal wiki API. Required together with `SIYUAN_TOKEN`; keep it in a secret store or a file readable only by the job user. |
| `WIKI_AS_USER` | unset: required | User id the imported pages are written as (`--as-user`); the import has that person's permissions. |
| `WIKI_IMPORT_STATE_DIR` | `./wiki-import-state` | Directory for run manifests and state; the manifests are what `rollback` uses to delete exactly the pages a run created. Keep it between runs. |
| `SIYUAN_ASSETS_DIR` | empty: assets are read through the SiYuan API | Path to the `data/assets` directory of the SiYuan workspace, to read images from disk instead of the API. |

## Installer and setup helpers

| Variable | Default | What it does |
|---|---|---|
| `ERI_KNOWN_NETWORKS` | unset: taken from `eri-discovery.json` | Comma-separated Docker network names that `install.sh --apply-changes` may attach services to. |
| `ERI_DISCOVERY_ROOTS` | unset: taken from `eri-discovery.json` | Directories (separated like `PATH`) under which a change set from the setup chat may touch files. Paths outside them are refused. |
| `CALDAV_BUNDLED_URL` | `http://caldav:5233/dav` | Address of the bundled CalDAV server used by `install/calendar_provision.py` when it creates calendars. Change it only if the calendar runs elsewhere. |
| `SB_MONICA_PORT` | `127.0.0.1:8092` | Host `address:port` the Monica CRM web port is published on (`docker-compose.contacts.yml`). Loopback by default; `install/check_exposure.py` warns when you publish it beyond loopback. Monica has its own login. |
| `CONTAINER_UPDATES_PRERELEASE` | empty | Extra comma-separated regular expressions (case-insensitive) added to the built-in list of pre-release tags in `scripts/container_updates.py`. A matching tag never counts as "newer version". |
| `PRIVACY_GUARD_VERBOSE` | unset | Any non-empty value makes the privacy guard print how many blocklist fingerprints it loaded. |
| `EVAL_BASE_URL` | unset: required | OpenAI-compatible endpoint (your LiteLLM, ending in `/v1`) for the nightly quality eval (`scripts/eval/nightly.sh`, `run.py --base-url`). The script stops if it is missing. |

## Push route secrets (test names)

Each push route of brain-assist has an HMAC secret read from `PUSH_ROUTE_SECRET_<ROUTE>` (hyphens become underscores) or from the JSON file named by `PUSH_ROUTE_SECRETS_FILE`; an empty secret keeps the route closed. Use the file form on a real server.

| Variable | Default | What it does |
|---|---|---|
| `PUSH_ROUTE_SECRET_PUSH_ERIN` | none | Test only: set by `brain-assist/tests/test_internal.py` and `test_approvals.py` for a fictional person. Real installs use `PUSH_ROUTE_SECRET_PUSH_<ID>` for the primary user. |
| `PUSH_ROUTE_SECRET_PUSH_GIULIA` | none | Test only: set by `brain-assist/tests/test_internal.py` for a second fictional person. |
| `PUSH_ROUTE_SECRET_FINANCE_NOTIFY` | none (route closed, HTTP 403) | Secret of `POST /v1/internal/finance-notify`, the notify-only route the finance agent uses for its bank-sync alarms (also `finance-notify` in `PUSH_ROUTE_SECRETS_FILE`). Sent as a bearer or as `X-Hub-Signature-256`. It opens nothing else: not jobs, status, erase or export. The finance agent reads it from the file named by `FINANCE_NOTIFY_TOKEN_FILE`. At most 10 requests a minute, body 4 KiB, notification text 500 characters. |

## CI variables set by GitHub Actions

These are provided by the GitHub Actions runner in every workflow. Do not set them yourself; the repository scripts under `.github/` only read them.

| Variable | Default | What it does |
|---|---|---|
| `GITHUB_EVENT_NAME` | set by GitHub Actions | Event that triggered the run (`pull_request`, `push`, ...); scripts branch on it. |
| `GITHUB_EVENT_PATH` | set by GitHub Actions | Path of the JSON payload of the event; read by the commit check and the build-once script. |
| `GITHUB_OUTPUT` | set by GitHub Actions | File a step appends `key=value` lines to, to pass outputs to later steps. |
| `GITHUB_REF` | set by GitHub Actions | Full ref of the run, for example `refs/heads/main`. |
| `GITHUB_REPOSITORY` | set by GitHub Actions | `owner/name` of the repository; used for API calls and image names. |
| `GITHUB_REPOSITORY_OWNER` | set by GitHub Actions | Owner of the repository; used by the commit hygiene check and the publish workflow. |
| `GITHUB_RUN_ID` | set by GitHub Actions | Id of the workflow run; used to list its jobs, cancel or re-run it, and to derive test ports. |
| `GITHUB_SHA` | set by GitHub Actions | Commit the run is for; used for image tags and release targets. |
| `GITHUB_STEP_SUMMARY` | set by GitHub Actions | File whose Markdown is shown as the job summary. |

`PLAN_MATRIX` is not set by GitHub but by the iOS workflow itself: it carries the `matrix` output of the plan job (a JSON list of `{app, version}`) to `.github/scripts/ios-retry-decide.py`, which keeps only the apps to rebuild. Do not set it by hand.

| Variable | Default | What it does |
|---|---|---|
| `PLAN_MATRIX` | `[]` | Set in `.github/workflows/ios-testflight.yml` from the plan job output; empty means no entries to retry. |
| `ERI_OCR_FONT` | unset | Path of a TrueType font for `scripts/eval/ocr_check/` (the OCR no-invention benchmark page generator); unset means the first font found on the system. |

## `scripts/bench/` (the rust-bench harness)

Measurement harness for the Rust migration gates (`scripts/bench/run_all.sh`, `compare.py`; the header of `run_all.sh` explains the steps). Nothing measured and nothing personal lives in the repository: the addresses and paths of the machine under test go in a private file named by `BENCH_CONF`. All of these are optional.

| Variable | Default | What it does |
|---|---|---|
| `BENCH_CONF` | unset | Private shell file sourced by `run_all.sh` with the settings of the machine under test (addresses, public hostnames, token file, log paths). |
| `BENCH_RESULTS` | `./results` | Where `run_all.sh` writes `<step>-<tag>.json` and where `compare.py` reads them. |
| `BENCH_SB_TAG` | `sha-f2655f9` | Image tag of every ERI image of the shadow stack. Pin it when comparing phases; `latest` has to be asked for explicitly. |
| `BENCH_COMPOSE_REF` | the commit of `SB_TAG=sha-<commit>` | Git ref whose `docker-compose.yml` and `docker-compose.core.yml` the shadow stack uses. |
| `BENCH_STUB_NAGLE` | `0` | `1` brings back the model stub without `TCP_NODELAY` (about 40 ms of delayed-ACK artefact), only to reproduce an old measurement. |
| `BENCH_STUB_IMAGE` | a pinned `eri-rag-api` image | Image that runs the model stub and the load generator of the shadow stack. |
| `BENCH_ASSIST_IMAGE` | unset | Image of brain-assist only, for A/B runs (`docker-compose.assist-image.yml`). |
| `BENCH_SEED_CHUNKS` | `50000` | Size of the synthetic corpus loaded into the shadow database (`seed_corpus.py`); `0` leaves the database empty. |
| `BENCH_AXUM_BIN` | `axum-floor/eri-bench-floor` | Binary of the axum floor, built from `scripts/bench/axum-floor/`. |
| `FLOOR_AXUM_BIN` | `/floor/eri-bench-floor` | Same binary, as seen from inside the container that runs `framework_floor.py`. |
| `BENCH_HEAVY_LOCK` | `/tmp/eri-bench-heavy.lock` | Lock file `run_all.sh` takes for the whole run. Set it to the lock your other heavy jobs use. |
| `BENCH_HEAVY_LOCK_HELD` | unset | Set to `1` by a caller that already holds the lock, so `run_all.sh` does not wait on itself. |
| `BENCH_LAN` | `http://localhost` | Base address of the live services for the `app` and `mcp` steps. |
| `BENCH_PUBLIC_ASSIST` | unset | Public URL of brain-assist for the `app` step; unset skips that leg. |
| `BENCH_PUBLIC_MCP` | unset | Public URL of the Brain MCP endpoint for the `mcp` step; unset skips that leg. |
| `BENCH_CLAUDE_JSON` | `~/.claude.json` | File the `app` and `mcp` steps read the bearer token from (`BENCH_TOKEN_VALUE` overrides it). |
| `BENCH_CLAUDE_PROJECT` | `/root` | Project key inside that file. |
| `BENCH_TOKEN_VALUE` | unset | Bearer token itself, instead of reading `BENCH_CLAUDE_JSON`. |
| `BENCH_TOKEN` | unset | Bearer token as passed by `run_all.sh` to `http_bench.py`. |
| `MCP_TOKEN` | unset | Bearer token as passed by `run_all.sh` to `mcp_bench.py`. |
| `BENCH_CADDY_HOST` | `app.example.org` | Host name whose Caddy access log the `caddy` step summarises; unset skips the step. |
| `BENCH_CADDY_LOGDIR` | `/var/log/caddy` | Directory of the Caddy access logs. |
| `BENCH_ASSIST_DB` | unset | brain-assist history database read (as a copy) by the `turns` step; unset skips the step. |
| `BENCH_INGEST_SINCE` | `30h` | Log window the `ingest_cycle` step reads. |
| `BENCH_EMBED_DIRECT` | `http://llama-swap:8080/v1/embeddings` | Embedding backend the `rag_phases.py` step also measures directly. |
| `BENCH_EMBED_DIRECT_MODEL` | `bge-m3` | Model name used for that direct call. |
| `DIRECT_URL` | `http://llama-swap:8080/v1` | Backend address `litellm_overhead.py` measures directly, to subtract from the proxy figure. |
| `DIRECT_CHAT` | `qwen4-35b-a3b` | Chat model name used for that direct call. |
| `LITELLM_URL` | unset | LiteLLM base address read by `litellm_overhead.py` (set by `run_all.sh`). |
| `LL_CHAT` | `local-nothink` | Chat model alias `litellm_overhead.py` calls. |
| `LL_EMBED` | `embed` | Embedding model alias `litellm_overhead.py` calls. |
| `STUB_PORT` | `4000` | Port of the model stub of the shadow stack. |
| `STUB_DIM` | `1024` | Dimension of the stub embeddings. |
| `STUB_EMBED_MS` | `0` | Artificial delay of the stub embeddings, in milliseconds. |
| `STUB_CHAT_MS` | `0` | Artificial delay of the stub chat answers, in milliseconds. |

## ERI export (`scripts/eri-export.py`)

Guide: [docs/dev/eri-export.md](../../dev/eri-export.md). Nothing here is a secret.

| Variable | Default | What it does |
|---|---|---|
| `ERI_EXPORT_CONFIG` | unset | Path of the export config file, used when `--config` is not given. |
| `ERI_EXPORT_OUT` | set by the script | Folder a `command` exporter writes its files into. |
| `ERI_EXPORT_MODULE_DIR` | set by the script | Folder of the module in the verified generation, given to a restore hook. |
| `ERI_EXPORT_APPLY` | set by the script | `0` = the restore hook must only describe what it would do; `1` = it applies. |
| `AGE_BIN` | unset | Tests only (`tests/test_eri_export_modules.py`): path of the `age` binary for the encryption tests; they are skipped when it is not set and `age` is not on the PATH. |

## Container smoke test (`scripts/smoke-files-share-search.sh`)

Guide: [docs/dev/smoke-test.md](../../dev/smoke-test.md). Throwaway stack with invented data; the script sets all of these itself, nothing here is a setting to choose and nothing is a secret you keep.

| Variable | Default | What it does |
|---|---|---|
| `SMOKE_RAND` | random per run | Suffix that names the project, the network, the containers and the image (`tmp-eri-smoke-<rand>`). |
| `SMOKE_PROJECT` | `tmp-eri-smoke-<rand>` | Compose project name; also what `--keep` prints so you can remove the stack by hand. |
| `SMOKE_CFG_DIR` | temporary folder | Folder with the one generated `search.toml`, mounted read-only into the search container. |
| `SMOKE_PY_IMAGE` | `python:3.14-slim` | Image of the three small Python helpers (prep, fake providers, driver). |
| `FILES_URL` / `SHARE_URL` / `SEARCH_URL` | in-network names | Where the driver finds the three services inside the throwaway network. |
| `FILES_TOKEN` / `SEARCH_TOKEN` | generated per run | Device token and client token the script creates for the driver (a throwaway token of the throwaway stack). |
| `FETCH_EXPECTED` | `1` when this source has page fetch | Tells the driver to also check that a fetch of a private address is refused. |

## Folder manifest (`apps/eri-finder/scripts/folder-manifest.py`)

| Variable | Default | What it does |
|---|---|---|
| `ERI_FILES_TOKEN` | unset | A device token for the `compare` step of the folder manifest tool (read-only `GET` requests to the space's `tree`). Created in the Files app as a device token of the person who runs the check. Use this variable or `--token-file` (a file only its owner can read, mode 0600, which the tool enforces). It is never printed or logged. See `docs/dev/eri-files-finder.md`, section 14. |
