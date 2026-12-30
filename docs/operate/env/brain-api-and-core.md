[Index](README.md)

# Brain API, RAG, models and shared core

These variables are read by `eri-brain-api`, `eri-rag-api`, the shared `brain_core` package, the shared REST authentication
module, the bundled-models helper and the repository graph tooling at the repository root. In the default
`docker-compose.yml`, `eri-brain-api` and `eri-brain-ingest` receive the whole `.env` file (`env_file`), so a variable
listed here is set by adding a line to `.env` and recreating the service. Variables that are not passed to
`eri-rag-api` by compose must be added to its `environment:` block. The settings people usually change are in
[`configuration.md`](../configuration.md) and [`.env.example`](../../../.env.example).

## Retrieval and reranking

`/v1/ask` fans one query across the memory, document, journal and other layers. The memory layer is reordered by the
cross-encoder reranker (the compose `reranker` service, URL in `RERANK_URL`). These variables tune that step. `RERANK_PATH`
is also read by `eri-rag-api` for the document layer, so one value serves both.

| Variable | Default | What it does |
|---|---|---|
| `RERANK_PATH` | `/rerank` | HTTP path appended to `RERANK_URL` when calling the reranker. Infinity (the bundled reranker) uses `/rerank`; some servers use `/v1/rerank`. Read by `eri-brain-api` (`ask.py`), `eri-rag-api` (`server.py`) and `scripts/eval/rag_modes.py`. Change only if you point `RERANK_URL` at a different reranker. |
| `ASK_RERANK_MEMORIES` | `1` (on) | Safety switch for the memory-layer rerank in `/v1/ask`. Any of `0`, `false`, `no` turns it off, and memories then keep their fused order. Use it if the reranker is slow or degraded instead of rolling back. |
| `ASK_RERANK_MEM_TOPN` | `12` | How many top memory candidates are sent to the reranker (each truncated to 800 characters). The rest keep their order behind them. Cost grows linearly with this number. |
| `ASK_RERANK_K` | `60` | The `K` constant of the reciprocal-rank fusion that merges the existing order with the reranker order (float). Lower values weight the top ranks more. 60 is the usual value. |

## Embeddings and ingest jobs (eri-rag-api)

`eri-rag-api` embeds document chunks through an OpenAI-compatible `/v1/embeddings` endpoint (`EMBED_BASE_URL`, `EMBED_MODEL`).
These variables bound how long and how big those calls are, and how often a failing ingest job is retried.

| Variable | Default | What it does |
|---|---|---|
| `EMBED_BATCH` | `4` | Number of chunks embedded in one request while storing a document. Raise it on a fast GPU embedder, lower it if the embedder times out on large batches. |
| `EMBED_TIMEOUT` | `240` | Per-request timeout in seconds for one embeddings call. Generous on purpose: a cold GPU load or the CPU fallback can be slow. |
| `EMBED_TOTAL_DEADLINE_S` | `300` | Total time budget in seconds for one `embed_batch` call, covering the batch attempt plus the one-by-one fallback. When the embedder is unreachable the call fails at once instead of retrying text by text. |
| `INGEST_JOB_MAX_ATTEMPTS` | `8` | How many times a queued ingest job is tried, whether it fails cleanly or dies holding its lease (crash, out-of-memory kill). After the last attempt the job becomes `failed`. Retries wait an exponential backoff (2 to the power of attempts minutes, capped at 6 hours). |

## PostgreSQL connection limits

Both APIs open short connections with a connect timeout and a per-statement timeout, so a database in recovery or stalled
cannot leave requests hanging until the TCP timeout. Start-up DDL, index builds, pruning and migrations are exempt from
the statement timeout.

| Variable | Default | What it does |
|---|---|---|
| `PG_CONNECT_TIMEOUT_S` | `5` | Seconds to wait when opening a database connection. Same default in `eri-brain-api` and `eri-rag-api`. |
| `PG_STATEMENT_TIMEOUT_MS` | `120000` in `eri-brain-api`, `60000` in `eri-rag-api` | Server-side `statement_timeout` in milliseconds for request-time queries. `0` or less disables it. The two services have different defaults. |
| `MEMORY_READS` | `sql` | `eri-brain-api`: who answers the three memory reads (get, list, search). `sql` = its own SQL on `mem0_memories`, same results as mem0 2.2.1, without importing mem0 (mem0 then loads only on the first write). `mem0` = through mem0, as before (rollback switch). |
| `MEMORY_EXTRACT` | `ours` | (default since step C, DRAFT until the owner's go) `ours` = fact extraction of `POST /v1/memories` (`infer: true`) runs on our own prompt and the SQL writes instead of mem0's pipeline (the extractor writes through the SQL layer on its own; with `MEMORY_READS` and `MEMORY_WRITES=sql` too, nothing loads mem0). `mem0` = back to mem0's own extraction (rollback, removed at step D). The evaluation of `docs/dev/mem0-replacement.md` section 4 has run: the numbers are in that file. |
| `BRAIN_PG_POOL_MAX` | `6` | `eri-brain-api`: idle Postgres connections kept for reuse by request-time code (a new connection cost ~4-10 ms per request). It never waits: with none idle a request opens a new one, as before. `0` turns the pool off. `BRAIN_PG_POOL_PING_S` (default `30`): an idle connection older than this is checked before reuse. |
| `RAG_PG_POOL_MAX` | `8` | `eri-rag-api`: Postgres connections kept in its pool (request-time queries). When all are busy a request opens a plain connection, as without the pool. `0` turns the pool off (a new connection per request). |
| `RAG_PG_POOL_WAIT_S` | `0.25` | `eri-rag-api`: seconds a request waits for a pooled connection before opening its own. |
| `RAG_PG_POOL_PING_S` | `30` | `eri-rag-api`: a pooled connection idle for longer than this is checked with `SELECT 1` before use (a database restart kills it silently). `0` never checks. |
| `ERI_AUTH_CACHE_TTL_S` | `60` | `eri-rag-api` and the token middleware (`rest_auth`): seconds a registry snapshot and a token verdict are reused before the database is read again (a revoked token keeps working at most this long). `0` = no cache, for tests against a running server. |
| `MEMORY_EXTRACT_QUEUE` | `on` | `eri-brain-api`: with `MEMORY_EXTRACT=ours`, a failed extraction is parked in `memory_extract_queue` (migration 0032) and retried by the drain; `off` parks nothing. The table holds the person's messages: deleted on success, after 5 attempts or after 7 days; covered by erase and export. |
| `MEMORY_QUEUE_DRAIN_MIN` | `15` | `eri-brain-ingest`: minutes between two calls of `POST /v1/internal/memory-extract-queue/drain` (the retry runs inside eri-brain-api; `0` = never call it). A no-op while `MEMORY_EXTRACT` is not `ours`. |
| `MEMORY_WRITES` | `sql` | `eri-brain-api`: who stores memories. `sql` (default since step C, DRAFT until the owner's go) = verbatim adds (`infer:false`), updates and deletes with its own SQL, the same payload as mem0 2.2.1. `mem0` = through mem0, as before (rollback, removed at step D). Extraction (`infer:true`) follows `MEMORY_EXTRACT`. |
| `MEM0_DIR` | `~/.mem0` | `eri-brain-api`: directory of mem0's own data. The change log is `$MEM0_DIR/history.db`; when mem0 is not loaded (`MEMORY_WRITES=sql`), deleting a memory and the retention purge open that file directly, and report it as unreachable when it is missing. |

## Shared REST authentication

`shared/rest_auth.py` is the front door of the REST APIs (`eri-brain-api`, `eri-rag-api`). Tokens that the cache does not
know must be checked in the database; these limits stop a flood of invalid tokens from exhausting it.

| Variable | Default | What it does |
|---|---|---|
| `REST_AUTH_FAIL_LIMIT` | `60` | Denied lookups per client address per minute. Past this, unknown tokens from that address get HTTP 429 without touching the database. Tokens already cached keep working. Behind a reverse proxy the address is the proxy's. |
| `REST_AUTH_MAX_DB_VERIFY` | `6` | Maximum number of token lookups against the database at the same time. When all slots are taken the request is refused with HTTP 503 instead of queueing or opening more connections. Also sizes the gate in `eri-brain-api` token verification. |
| `VERIFY_FAIL_LIMIT` | `120` | Same idea for the public `POST /v1/mcp-tokens/verify` endpoint of `eri-brain-api`: failed verifications per address per minute before further unknown hashes are answered as invalid without a database lookup. |

These are security limits. Lowering them can lock out a legitimate client behind a shared address; raising them weakens
the flood protection described in [`hardening.md`](../hardening.md).

## Token lifetime (MCP tokens, `sbmcp_`)

How long a token lives, when it dies unused, who is told when it first connects, and when a wide token asks for a fresh
authentication. Design: [`docs/dev/mcp-token-model.md`](../../dev/mcp-token-model.md). All of them are read by `eri-brain-api`;
the two idle switches are also read by every service that looks a token up (`eri-rag-api`, the REST front door).

| Variable | Default | What it does |
|---|---|---|
| `ERI_TOKEN_DEFAULT_DAYS` | `90` | Lifetime of a token whose creation request names no `expires_days`. `0` = never. A request may still ask for another value (`0` = never, at most 36500). |
| `ERI_TOKEN_IDLE_DAYS` | `90` | Idle timeout given to a NEW token: it stops working when it has not been used for that many days (a token never used counts from its creation). `0` = new tokens get none. A request may set its own `idle_days`. Tokens that existed before migration 0037, and the stack's own `internal-services*` tokens, have none and never idle. |
| `TOKEN_POLICY_STRICT` | off | `1` turns on the stricter token lifecycle, for every service that looks a token up. Tokens with no idle timeout (those that predate migration 0037) idle out after `ERI_TOKEN_IDLE_DAYS` like new ones; a token of scope `all` needs an owner and stops working while that owner is deactivated (the row is kept); a non-administrator cannot mint a token that never expires or has no idle timeout. The stack's own `internal-services*` tokens are exempt. Run the dry run first: `scripts/token-policy-report.py` (or `GET /v1/mcp-tokens/policy-report`, administrator only) lists, by name and last use, what it would refuse. `ERI_TOKEN_IDLE_CHECK=0` switches the idle part off again. |
| `ERI_TOKEN_IDLE_CHECK` | `1` | **Break-glass.** `0` makes every service ignore idle timeouts at lookup, so a token that idled out works again (the rows are untouched; set it back to `1` once you have re-issued or reset them). Does not affect `expires_at`. |
| `ERI_TOKEN_FIRST_USE_NOTIFY` | `all` | One push to the token's owner the first time it is used ("token X connected", never its content). `agents` skips the phone apps' own `app-*` tokens; `off` sends nothing. Never sent for `internal-*` or system-created tokens. |
| `ERI_TOKEN_REAUTH` | `log` | Minting a token wider than a person's default (today: scope `all`) needs a fresh, person-only authentication. `log` only writes a warning when it is missing, `enforce` answers 403 `token.reauth_required`, `off` does not check. Move to `enforce` once your identity proxy forwards the authentication time (below). |
| `ERI_TOKEN_REAUTH_WINDOW_S` | `300` | How recent the authentication must be (30 to 86400 seconds). It is read from the header `X-Forwarded-Auth-Time` (epoch seconds), which the identity proxy must set on an OIDC session; a missing, stale or future value counts as not fresh. The admin secret (`X-Admin-Token`) counts as fresh (break-glass) only while `ERI_REQUIRE_2FA` is `off`. |
| `ERI_TRUST_AUTH_TIME_HEADER` | off | `1` makes `eri-brain-api` believe `X-Forwarded-Auth-Time` (and with it `X-Forwarded-Amr`) for the re-authentication and second-factor checks. Off by default: a client can send that header itself unless the edge strips it, so it is ignored and those checks count the authentication as unknown. Turn it on only when your identity proxy sets both headers from the verified token **and** removes any value sent by the client. |
| `BRAIN_ADMIN_TOKEN_ALLOW_PUBLIC` | `0` | The admin secret is refused (403) when the request comes from a public address: the TCP peer or any hop in `X-Forwarded-For`, `X-Real-IP`, `CF-Connecting-IP`, `True-Client-IP`. Private, loopback, link-local, unique-local and 100.64.0.0/10 sources pass; so does a caller whose address is unknown. `1` lifts the refusal (not recommended on a public host). Each use is logged as one INFO line per minute: path and source class, never the secret. |
| `ERI_REQUIRE_2FA` | unset | `off`, `admins` or `all`. When set it pins the second-factor policy and wins over the value stored by the administrator (`docs/operate/second-factor.md`). Unset: the stored policy (default `off`). It also decides that the admin secret no longer counts as a fresh strong authentication. |
| `ERI_2FA_ENFORCE` | unset | `0` forces the second-factor policy off whatever is stored or pinned: the break-glass switch (restart `eri-brain-api` and `brain-assist`). |
| `ERI_2FA_STEPUP_S` | `300` | How long a verified second-factor code counts as a recent strong authentication (30 to 3600 seconds). |
| `ERI_2FA_TRUSTED_AMR` | `mfa,otp,hwk,fido,pop,sc` | `amr` values of the identity provider that count as a proven second factor at the app / CLI sign-in (comma separated). A missing claim never counts. |
| `ERI_2FA_TRUSTED_ACR` | unset | `acr` values that count as a proven second factor at the app / CLI sign-in (comma separated). |

**Rollout without locking anyone out.** The migration adds two nullable columns and gives no existing token an idle timeout;
`first_used_at` is backfilled so nothing announces itself on the day of the upgrade; re-authentication starts in `log`. If a
token you need is refused after the upgrade: set `ERI_TOKEN_IDLE_CHECK=0` and restart the services (the owner's own access
never depends on a token: the admin secret and the OIDC login keep working), then
`UPDATE mcp_tokens SET idle_days = NULL WHERE name = '<name>';` and set the switch back. Rolling the schema back is
`packages/brain_core/db/rollback/0037_token_idle.sql`.

## Connector secrets, Google client and wiki

| Variable | Default | What it does |
|---|---|---|
| `CONNECTOR_KEY` | unset: no inline key | Inline form of the connector-encryption keyring: one `kid:base64key` line per key (32 bytes, standard or URL-safe base64; commas or literal `\n` also separate keys). The first key encrypts, every key decrypts. Meant for tests; real installs use `CONNECTOR_KEY_FILE` (a mode 600 file mounted read-only). Without any key, and unless `CONNECTOR_ENCRYPTION=required`, connector secrets stay in clear text. See `docs/deploy/backup-restore.md`. |
| `GOOGLE_OAUTH_CLIENT_SECRET` | unset | OAuth client secret of your own Google Cloud project, used by the Google connectors in `eri-brain-api`. `GOOGLE_OAUTH_CLIENT_SECRET_FILE` is read first when set, and the compose file only passes the `_FILE` form. See [`google-calendar-mirror.md`](../google-calendar-mirror.md). |
| `MICROSOFT_MAIL_ENABLED` | unset: off | `1` switches on «Connect Microsoft» for ERI Mail (Outlook.com / Microsoft 365) in `eri-brain-api`. Needs the three variables below and an Azure app registration: see [`microsoft-mail.md`](../microsoft-mail.md). |
| `MICROSOFT_MAIL_OAUTH_CLIENT_ID` | unset | Application (client) id of your own Azure app registration. No default and none in the repository. |
| `MICROSOFT_MAIL_OAUTH_CLIENT_SECRET` | unset | Client secret of that app, needed only for the browser sign-in (the code sign-in works with the client id alone). `MICROSOFT_MAIL_OAUTH_CLIENT_SECRET_FILE` is read first when set, and the compose file only passes the `_FILE` form. |
| `MICROSOFT_MAIL_OAUTH_TENANT` | `common` | Which Microsoft directory signs people in: `common` (personal and work), `consumers` (Outlook.com only), `organizations` (work only) or one tenant id/domain. Device sign-in can need a specific value: see [`microsoft-mail.md`](../microsoft-mail.md). |
| `WIKI_SCAN_S` | `300` | Seconds between scans of the wiki vault for files edited outside ERI (an editor, a `git pull`). Values below 60 are raised to 60. The scan runs only when the wiki is enabled. |
| `WIKI_NIGHT_HOUR` | `03` | Hour of day, two digits `00` to `23`, in the container's local time (`TZ`), at which the scan also does a full resync and the optional mirror. The value is compared as text, so write `03`, not `3`. |
| `WIKI_MIRROR_DIR` | unset: mirror off | Folder (inside the container, on a real filesystem, never a FUSE share) that a wiki is mirrored with, two-way and conservatively. Unset means the mirror is not configured and the mirror route answers 404. Mount the folder into `eri-brain-api` yourself. |
| `WIKI_MIRROR_APPLY` | `0` | Set to `1` to let the nightly pass actually write to `WIKI_MIRROR_DIR`. With `0` the mirror is a dry run that you trigger on demand. Needs `WIKI_MIRROR_DIR`. |
| `WIKI_FILES_URL` | unset | Base URL of the ERI Files server that the wiki move tool (`wikilib/move_to_files.py`) copies a wiki into. Unset: the tool refuses to run. |
| `WIKI_FILES_TOKEN` | unset | The owner's ERI Files session token used by the wiki move tool. A secret: pass it in the environment of the one run, never in a file of the repository. |
| `WIKI_FILES_SPACE` | `wiki` | Name of the ERI Files space the wiki move tool writes into. |

Never commit `CONNECTOR_KEY` or `GOOGLE_OAUTH_CLIENT_SECRET`: use a `*_FILE` mount or a secret store, keep the key
outside the database dump, and back it up separately. A lost connector key makes the stored connector secrets unreadable.

## System updates, graph reference rules and coding sessions

| Variable | Default | What it does |
|---|---|---|
| `SYSTEM_UPDATES_FILE` | `/data/updates/containers.json` | Path inside `eri-brain-api` of the container-update snapshot that the host collector (`scripts/container_updates.py`) writes. Read-only; the API never touches the Docker socket. Without the file the System page shows "snapshot not yet available". |
| `SYSTEM_UPDATES_STALE_H` | `13` | Age in hours after which the snapshot is flagged `stale` (13 hours is two missed 6-hour runs). Float; an unparsable value falls back to 13. |
| `GRAPH_REFERENCE_PAGES` | `100` | A wiki notebook with more than this many pages under one top-level folder is treated as reference material (a manual) and kept out of the knowledge graph. It stays searchable. A page flag `graph: true` forces a page back in. |
| `GRAPH_REFERENCE_PDF_PAGES` | `40` | A PDF import with more pages than this is treated as reference material and kept out of the graph. |
| `NON_CODING_PROJECTS` | `hermes_chat` | Comma-separated project names (case-insensitive) whose sessions are chat conversations, not development work. Such sessions are skipped by coding-session recall. Read by `eri-brain-api` and `eri-coding-mcp`. See also `NON_CODING_SOURCE_UIS` in the same code. |
| `PYTEST_CURRENT_TEST` | unset | Set by pytest, never by an operator. `eri-brain-api` uses it only to avoid starting the wiki scan thread during tests. |

`GRAPH_EXCLUDE_SOURCES` (not covered here) is the companion switch that excludes whole sources from the graph.

## Memory facts, beliefs and ingest windows

The beliefs feature stores inferences with a confidence and their evidence, never as facts. Both switches default to off.

| Variable | Default | What it does |
|---|---|---|
| `BRAIN_BELIEFS_ENABLED` | `0` (off) | Feature flag. Any value other than empty, `0`, `false`, `no`, `off` turns it on: recall then shows beliefs (labelled as inferences) and the beliefs routes work. Off, beliefs are invisible to search. |
| `BRAIN_REFLECT_ENABLED` | `0` (off) | Second flag, effective only when `BRAIN_BELIEFS_ENABLED` is also on: enables the nightly reflect step (`scripts/insights.py`) and `reflect: true` in `/v1/ask`. Budgeted by `REFLECT_MAX_LLM_CALLS` and `REFLECT_MAX_NEW` in that script. |
| `AGENT_LEDGER_ENABLED` | `0` (off) | Feature flag of the agent ledger (what agents tried on a project and how it ended, `/v1/ledger/*` and the `ledger_*` tools of the coding MCP). Any value other than empty, `0`, `false`, `no`, `off` turns it on. Off, every ledger route answers 503 `ledger.disabled` and runs no SQL. Needs migration `0047_agent_ledger`. Read on every request, but a container sees a changed environment only when it is recreated. See [`agent-ledger.md`](../../dev/agent-ledger.md). |
| `AGENT_LEDGER_AUTO_ENABLED` | `0` (off) | Second flag of the agent ledger, effective only when `AGENT_LEDGER_ENABLED` is on: opens `POST /v1/ledger/machine`, the door platform code uses to record outcomes it observed (a check's exit code, a CI conclusion, a pull request merged or closed, a failed crew step) as `machine_verified`. Service credential only. Off, the route answers 503 `ledger.auto_disabled`. Same on/off values as the first flag. |
| `AGENT_LEDGER_CLAIMS_ENABLED` | `0` (off) | Third flag of the agent ledger, effective only when `AGENT_LEDGER_ENABLED` is on: advisory, short-lived claims ("I am working on X") between parallel agents on a project, `/v1/ledger/claims`. Needs migration `0048_agent_ledger_claims`. Off, the routes answer 501 `ledger.claims_disabled`. |
| `BRAIN_FACT_DATED_YEARS` | `5` | Years of gap between a memory's `valid_from` and its creation date above which (for the majority of the candidates) `valid_from` is taken as the date of the fact itself (a birth date) instead of the document date. It switches single-valued fact supersession from "most recent wins" to "consensus wins". |
| `DAWARICH_DAYS` | `60` | Days of GPS timeline imported by the Dawarich connector. It is the environment fallback of the connector's "days to import" setting; a value saved in the connector settings wins. Read by `eri-brain-api`, `eri-brain-ingest` and `brain_core`. See [`retention.md`](../retention.md). |
| `WEARABLES_DAYS` | `21` | Same for the Open Wearables health connector: days of data imported on each pass. |

## Models catalogue (compose profile `models`)

The bundled-models helper `models/eri_models.py` runs as the one-shot `models-init` service (and on the host) to download
the models of the chosen tier from the catalogue, verify their SHA-256 and write the llama-swap configuration.

| Variable | Default | What it does |
|---|---|---|
| `ERI_MODELS_CATALOG` | `models/catalog.json` next to the script | Path of the catalogue JSON. The compose file sets it to `/opt/eri-models/catalog.json`. Only entries from this file can be downloaded: arbitrary URLs are refused on purpose. |
| `MODELS_DIR` | `/models` | Mount point of the models volume inside the container, where the GGUF files and the generated `config.yaml` are written. The compose file sets it to `/models`. |
| `ERI_MODELS_BUDGET_GB` | `0` (no budget) | Memory budget in GB used only by `eri_models.py list` to mark each catalogue entry as "fits" or "too big" against its `min_mem_gb`. It does not limit downloads. The tier and extras variables (`ERI_MODELS_TIER`, `ERI_MODELS_EXTRA`) choose what is installed. |

## Model aliases (legacy names)

Since the instance settings, the default models are chosen under Settings > Models or with `ASSIST_MODEL`,
`ASSIST_MODEL_DEEP` and `FAST_MODEL` (see [`model-names.md`](../model-names.md)). The older names below are still read as
fallbacks, and the default `docker-compose.yml` still passes them to `eri-brain-api`.

| Variable | Default | What it does |
|---|---|---|
| `ERI_STACK_MODEL` | built-in `eri-tastiera` | Legacy name of `ASSIST_MODEL`. Compose sets it from `ASSIST_MODEL`, then `LLM_MODEL`. Read as the second name of the default-model setting. |
| `ERI_STACK_MODEL_DEEP` | built-in `eri-high` | Legacy name of `ASSIST_MODEL_DEEP`. Compose sets it from `ASSIST_MODEL_DEEP`, then `LLM_MODEL_DEEP`. |
| `ERI_STACK_MODEL_FAST` | unset (empty) | Legacy name of `FAST_MODEL` and `LLM_MODEL_FAST`. Compose sets it from `LLM_MODEL_FAST`. Empty means the fast role follows the default model. |

Use the newer names in new installs; the `ERI_STACK_*` names exist so that a by-hand install, where compose passes only
those, keeps working.

## ERI Code agent (eri-pi)

`eri-pi` is the terminal agent and the in-sandbox agent core built on the Pi coding agent. Operators rarely set these.

| Variable | Default | What it does |
|---|---|---|
| `AI_AGENT` | set by the program | The `eri` executable sets it to `eri` at start-up so that tools running under the agent can detect that an AI agent is driving them. Internal: do not change. |
| `PI_CODING_AGENT` | set by the program | The `eri` executable sets it to `true` at start-up, as Pi's own launcher does for the `pi` binary. Internal: do not change. |
| `ERI_PROJECT_SECRETS` | unset | `1` makes the in-sandbox gate send every tool result through the runner's scrubber, which replaces project secret values with `[REDACTED]`. Set by `code-runner` (to `1`) when the session has project secrets enabled, which is controlled by `CODE_PROJECT_SECRETS`. Internal: do not set it by hand. |
| `ERI_UPDATE_SIGNING_KEY` | required | Release-time only (`apps/eri-cli/scripts/pack.mjs`): path of the PEM Ed25519 private key that signs `latest.json` for `eri update`. `pack` refuses to build without it, and `eri update` refuses any release not signed by a pinned key ([update-signing.md](../update-signing.md)). Keep the key outside the repository, never commit it. |

## Repository graph tooling

The scripts in `scripts/graphify/` (`update-graphs.sh`, `graphify_guard.py`, `build-index.py`, `graphify-refresh-queue.sh`) rebuild the code knowledge
graphs for the coding MCP at night, inside a container, with a budgeted model. They run on the host, not in the compose stack.

| Variable | Default | What it does |
|---|---|---|
| `GIT_FORGE_BASE` | unset: no link | Base URL of your git forge (for example `https://git.example.org/team`) used by `build-index.py` to add an "open the repo" link to each graph in `index.json`. A trailing slash is removed. |
| `PROJECT_META_JSON` | unset: `{}` | JSON object read by `build-index.py` that customises the label, colour and group per project, so local preferences and customer names stay out of the source. Invalid JSON is ignored. |
| `OLLAMA_MODEL` | `local-nothink` from `update-graphs.sh` | Model name that Graphify sends to the OpenAI-compatible endpoint (`OLLAMA_BASE_URL`, from `GRAPHIFY_LLM_BASE_URL` or `LLM_BASE_URL`). `update-graphs.sh` sets it from `GRAPHIFY_MODEL`; set `GRAPHIFY_MODEL` rather than this one. It is also part of the guard's cache key, so changing it re-extracts. |
| `GRAPHIFY_GUARD_STATE` | set by `update-graphs.sh` | Directory where `graphify_guard.py` keeps its persistent state (fragment cache, failure counters, run budget). Required by the guard; `update-graphs.sh` sets it to `<base>/graphify-state`. Internal: do not change. |
| `GRAPHIFY_RUN_ID` | set by `update-graphs.sh` | Identifier of one nightly run (UTC timestamp plus process id), used for the log folder and the run budget. Falls back to a nanosecond timestamp when unset. Internal. |
| `GRAPHIFY_MAX_RETRIES` | forced to `0` by the guard | The guard sets it to `0` so that all retries go through its own persistent failure counter. Internal: do not set. |
| `GRAPHIFY_MAX_RETRY_DEPTH` | forced to `0` by the guard | The guard sets it to `0` to disable Graphify's adaptive recursion for the same reason. Internal: do not set. |

The nightly budgets are tuned with other `GRAPHIFY_*` variables that `update-graphs.sh` passes to the guard (for example
`GRAPHIFY_CALL_BUDGET`, `GRAPHIFY_TOKEN_BUDGET`, `GRAPHIFY_JOB_SECONDS`).

## Unused

| Variable | Default | What it does |
|---|---|---|
| none | | Every variable in this page has a reader in the code. |

## The native contacts and calendar service (eri-pim)

`/v1/crm` and `/v1/calendar` can be served by the native service instead of the external contacts and calendar connectors. Both
switches are off by default and are read at every call, so setting one back to `external` is the rollback. Design and rollout:
[`eri-pim.md`](../../dev/eri-pim.md).

| Variable | Default | What it does |
|---|---|---|
| `CRM_BACKEND` | `external` | `external` or `pim`: where `/v1/crm/*` reads and writes, and where `/v1/ask` looks up contacts. A request goes to exactly one of them. |
| `CALENDAR_BACKEND` | `external` | `external` or `pim`: the same for `/v1/calendar/*`, `/v1/today`, the timeline and the calendar layer of `/v1/ask`. |
| `BIRTHDAY_CALENDAR_EVENTS` | off | `1` makes each contact whose birthday switch is on a yearly all-day event (one per contact, UID `eri-birthday-<id>`, free time, no alarm) in the person's own calendar, kept in step with the switch and the card's date. Needs both backends on `pim`. Off: nothing is written to any calendar. |
| `BIRTHDAY_CALENDAR_NAME` | `Personale` | Display name of the calendar those events go to (it must exist and be writable). |
| `BRAIN_RELINK_DIR` | `/data/kuzu/relink` | Where `admin_cli rag-relink-source` writes its private report and backup files (mode 0600, ids and keys only, never text). The folder is created with mode 0700. See [`rag-relink-source.md`](../rag-relink-source.md). |
| `PIM_API` | `off` | `on` opens `/v1/pim/{people,relations,aliases,interactions,commitments,sched}/...`: a direct pass-through to the service (relations, the heatmap, interactions, commitments), signed like `/v1/crm`. Off, the routes answer 404 `pim.api_off`. The service keeps its own switches (`pim.relations`, `pim.interactions`). |
| `PEOPLE_INGEST` | `off` | `on` opens `POST /v1/people/ingest` (day counts of messages and mail per contact, written as interactions; ambiguous addresses are returned as candidates, never guessed) and `POST /v1/people/photos/sync-all`. Needs `CRM_BACKEND=pim` and the service's `pim.interactions` switch. See `docs/dev/eri-pim-roadmap.md`, "C2 ingest". |
| `PEOPLE_INGEST_CALLS` | `off` | `on` opens `POST /v1/people/call-entry` (and `/remove`): a recorded call or an after-call note becomes ONE entry of the contact's timeline (`call_note` row, kind `call`, idempotent by a hash of the call id): the call's short summary as text and its commitments and dates as description, cleaned and cut to 300 characters; never the transcript. Needs `PEOPLE_INGEST=on`, `CRM_BACKEND=pim` and the service's `pim.interactions` switch. |
| `PEOPLE_INGEST_SUMMARIES` | `off` | `on` lets `POST /v1/people/ingest` store a short summary (`note`, at most 300 characters, cleaned again here) of a day's exchange in the `description` of the contact's interaction row, for an item that matches one contact exactly. Needs `PEOPLE_INGEST=on`. Off: a note is ignored and the rows stay counts-only. A summary the person edited or cleared is never overwritten. See `docs/dev/eri-pim-roadmap.md`, "C2 ingest". |
| `PIM_TRASH_PURGE` | `off` | `on` lets the nightly retention run forget, for good, the contacts that were moved to the trash more than `PIM_TRASH_RETENTION_DAYS` ago (notes, timeline, commitments, photo links, special dates, the indexed document, the short summary, the assistant's address decisions and the copies of the contacts). Counts only until `RETENTION_MODE=live` on both containers. Needs `CRM_BACKEND=pim`. See `docs/privacy/retention-and-erasure.md`. |
| `PIM_TRASH_RETENTION_DAYS` | `30` | Days a contact stays in the trash before it is forgotten for good, when `PIM_TRASH_PURGE=on`. `0` keeps them for ever. Garbage or a negative number reads as 30. |
| `ERI_PIM_URL` | `http://eri-pim:8800` | Address of the service's internal API (never publish it). Used only when a backend is `pim`. |
| `ERI_PIM_ACTOR_SECRET` | none | The secret the Brain signs the caller with (at least 32 bytes), the same value as the service's `ERI_PIM_ACTOR_SECRET`. With a backend on `pim` and no secret, calls answer 503. |
| `PEOPLE_SUMMARY_ENABLED` | `off` | `on` opens `GET/PUT/DELETE /v1/people/{id}/summary`, `POST /v1/people/{id}/summary/regenerate` and `POST /v1/people/summary/run`, and lets `GET /v1/people/{id}/card` carry the stored summary. The text is written by the local model from CRM data only (never a message body, never a sensitive or `to_review` note), kept in `people_summary` (migration 0045) with `generated_at` and `inputs_hash`, and never overwritten once the owner edited or pinned it. `PEOPLE_SUMMARY_MODEL` picks the model (default: the batch role); the privacy policy for private data applies. Needs `CRM_BACKEND=pim`. Off, the routes answer 404 `people.summary_off`. |
| `PROJECT_STORAGE_REFS` | `0` | `1` lets a project link where its files, notes and wiki live in ERI Files (link kinds `files_ref`, `notes_ref`, `wiki_ref`, SPEC 1001). Off, adding such a link answers 422 `project.storage_refs_off`; existing links and everything else are untouched. |
| `PROJECT_STORAGE_FILES_TOKEN_FILE` | empty | Path of a file with the Files credential used by the project-grants reconciler (read-only mount); wins over `PROJECT_STORAGE_FILES_TOKEN`. Use the narrow `projects-service` credential. An unreadable or empty file means no token and the feature stays off. |
| `JOURNAL_AUDIO_MAX_BYTES` | `26214400` (25 MB) | Largest diary audio (decoded) the journal route accepts; judged on the base64 text before decoding. |
| `HEALTH_URL_<ID>` | unset | Address the health card probes for the service `<ID>` (upper-case, `-` written `_`, e.g. `HEALTH_URL_ERI_FILES`). Also enables the entry. Server-side only, never sent to the browser. See [service-health.md](../service-health.md). |
| `HEALTH_FRESHNESS_FILE` | unset | JSON file written by a host job with `items` of `id`, `label`, `last_ok_at`, `max_age_s`; each becomes an Infrastructure row on the health card. Unset: no rows. |
| `DASHBOARD_URL` | `http://eri-brain-dashboard:8769` | Internal address the health card probes for the dashboard. |
| `BRAIN_AUTH_URL` | unset | Internal address of the sign-in proxy (`/ping`); set it to list the proxy on the health card. |
| `ERI_MAIL_URL` | `http://eri-mail:8799` | Internal address of the mail core for the health card (listed when `ERI_MAIL_ENABLED` is on). |
| `WA_BRIDGE_URL` | unset | Address of the WhatsApp bridge for the health card; with `WHATSAPP_ENABLED` on and no address the row shows «no address». |
| `WHATSAPP_ENABLED` | unset | Lists the WhatsApp bridge on the health card (`off` when false). Health display only. |
| `ERI_SHARE_URL` | unset | Address of the public-links gateway for the health card (listed with `ERI_FILES_PUBLIC_LINKS`). |
| `FINANCE_AGENT_URL` | unset | Address of the finance agent for the health card. |
