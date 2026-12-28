[Index](README.md)

# Configuration reference

> **Upgrading an Italian installation: set `ASSIST_LANG=it` first.** The server's
> default language is now English. Without `ASSIST_LANG=it` in `brain-assist.env`
> (see `ASSIST_LANG` below), notifications, briefings, the speech-to-text hint
> and the default reply language switch to English after the update.

**Source of truth: [`.env.example`](../../.env.example).** Every variable in this
file is listed below, grouped by the section headers of `.env.example`. If this
page and the file disagree, the file wins; fix this page.

- `docker-compose.yml` reads `.env`. The six variables marked
  *yes* (in the Core section) are required: compose refuses to start without them.
- `brain-assist` does **not** read `.env` for everything. In `docker-compose.yml`
  its `env_file` is `brain-assist.env` (path from `BRAIN_ASSIST_ENV`, default
  `./brain-assist.env`, optional). The sections titled `brain-assist: ...` in
  `.env.example` say that their variables go in that file.
- Instance settings can also be changed in the dashboard (Sistema, Istanza).
  Precedence: a variable set in the environment beats the value saved in the
  dashboard, which beats the default.
- Commented lines (`# VAR=`) are examples or defaults you can enable. A variable
  listed here as *no* is optional: an empty value means the feature is skipped
  or off.

Column *Default / example*
shows the value in `.env.example`; `(empty)` means the file leaves it blank.
Descriptions are one line each; the comments in `.env.example` have the detail.

## Complete variable list (generated)

This page and `.env.example` cover the settings you are expected to touch. The list of **every** variable the
stack reads (class, default, which service reads it, the dynamic families such as `WA_TOKEN_<ID>`) is not kept in
git, because it changed in almost every PR that added a variable. Generate it when you need it:

```bash
python3 scripts/env-audit.py --write   # writes .env.full and docs/operate/env-reference.md (both git-ignored)
python3 scripts/env-audit.py --summary # counts per class and per service, nothing written
```

CI runs `python3 scripts/env-audit.py --check` (the sources are consistent) and publishes the same two files as
the `env-reference` artifact of the Checks workflow. Never commit them.


## Core (required)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `POSTGRES_USER` | no | `mem0` | Database user of the bundled PostgreSQL |
| `POSTGRES_PASSWORD` | yes | `(placeholder, change it)` | Database password; docker compose refuses to start without it |
| `POSTGRES_DB` | no | `mem0` | Database name |
| `BRAIN_ADMIN_TOKEN` | yes | (empty) | Admin token for the APIs (generate with openssl rand -hex 32) |
| `BRAIN_REST_TOKEN` | yes | (empty) | Service token the containers use to talk to each other |
| `BRAIN_REST_TOKEN_RO` | no | (empty = off) | Optional second, **read-only** service token (an `sbmcp_` value, e.g. `sbmcp_$(openssl rand -hex 24)`, different from `BRAIN_REST_TOKEN`). eri-brain-api registers it as `internal-services-ro`; eri-brain-api and eri-rag-api refuse every write made with it (403 `token.read_only`); brain-assist uses it for reads and searches. See [service-token narrowing](../dev/service-token-narrowing.md) |
| `BRAIN_REST_TOKEN_ASSIST` | no | (empty = off) | Optional dedicated credential of brain-assist (an `sbmcp_` value, different from the two service tokens). eri-brain-api registers it as `internal-assist`. It is the only non-person caller that may read or edit a sensitive CRM note; a signed-in person keeps that right. With it unset, sensitive notes are filtered out for the assistant |
| `BRAIN_REST_TOKEN_MCP_BRAIN` / `_MCP_CODING` / `_MCP_COMBINED` | no | (empty = `BRAIN_REST_TOKEN`) | Dedicated least-privilege credential of the Brain MCP, the Coding MCP, or the combined `eri-core-mcp`. Minted on the host with `scripts/eri-admin mint-token --preset brain\|coding\|combined`; the compose files map it onto the MCP container's `BRAIN_REST_TOKEN`. See [MCP credentials](mcp-tokens.md) |
| `BRAIN_SERVICE_TOKEN_NAMES` | no | `internal-services` | Token names allowed on eri-brain-api /v1/internal/* besides BRAIN_REST_TOKEN |
| `REST_AUTH_MODE` | no | `enforce` (SPEC §788; an explicit value wins; `./install.sh` starts in `log` and switches after probing) | off, log (warn and let through) or enforce (answer 401). Do not set `enforce` by hand before the service token is registered: `./install.sh --harden` does it in the right order and rolls back on failure |
| `ERI_API_DOCS` | no | (empty = off) | `1` serves `/docs`, `/redoc` and `/openapi.json` on eri-brain-api, eri-rag-api, brain-assist and code-runner. Off by default: they list every route and need no login ([hardening](hardening.md)) |
| `ERI_ALLOW_WEAK_SECRETS` | no | (unset) | `1` lets `./install.sh` keep internal secrets that are examples or weak (shorter than 16 characters, `changeme`…) instead of refusing. Throw-away test stacks only |
| `BRAIN_TRUST_IDENTITY_HEADER` | no | `0` | Trust X-Forwarded-Email; keep 0 until an authenticating proxy is in front of the API |
| `CORS_ORIGINS` | no | `http://localhost:8769` | Browser origins allowed to call the APIs |

## Language model (OpenAI-compatible)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `LLM_BASE_URL` | yes | `http://litellm:4000/v1` | OpenAI-compatible endpoint, reachable from the containers |
| `LLM_MODEL` | yes | `il-tuo-modello` | Model name on that endpoint |
| `LLM_API_KEY` | no | (empty) | API key of the endpoint; empty for local servers |
| `EMBED_MODEL` | yes | `bge-m3` | Embedding model; must output 1024 dimensions and must not change later |
| `COMPOSE_PROFILES` | no | `rerank` | Compose profile to enable (here the reranker) |
| `RERANK_URL` | no | `http://reranker:7997` | Reranker endpoint; empty = no rerank |

## Authentication (optional, recommended if exposed)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `OIDC_CLIENT_ID` | no | (empty) | OIDC client id of the brain-auth login proxy |
| `OIDC_CLIENT_SECRET` | no | (empty) | OIDC client secret of the login proxy |
| `BRAIN_COOKIE_SECRET` | no | (empty) | Cookie secret of the login proxy |

## Per-user connectors

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `NEXTCLOUD_URL` | no | (empty) | Nextcloud URL (files and folders) |
| `INGEST_TLS_VERIFY` | no | `1` | TLS certificate check of the ingest towards Paperless, Nextcloud and HiNotes. `0` disables it (self-signed certificate on a trusted LAN); a file path uses that CA bundle |
| `NEXTCLOUD_USER` | no | (empty) | Nextcloud user |
| `NEXTCLOUD_PASSWORD` | no | (empty) | Nextcloud app password (not your login password) |
| `NEXTCLOUD_INGEST_PATH` | no | `/` | Folder to ingest from Nextcloud |
| `FILES_PROVIDER_ORDER` | no | `nextcloud,webdav,local` | Which file provider a person gets first when they have several (save to my cloud, project folders, agent backups, `nextcloud_*`/`file_*` tools). A person with only Nextcloud, or only a WebDAV server, is not affected. A WebDAV server on your LAN needs its network in `OUTBOUND_ALLOWED_NETWORKS` (the outbound guard is enforced for the `webdav` kind; Nextcloud is unchanged) |
| `FILES_LOCAL_ROOTS` | no | (empty) | Server folders given to people as a file provider, `alice=/srv/alice;family=/srv/family` (a bind mount of brain-assist). Read-only unless the person is in `FILES_LOCAL_RW`. Hidden: secret-looking files and symlinks pointing out |
| `FILES_LOCAL_RW` | no | (empty) | Comma-separated ids allowed to write into their `FILES_LOCAL_ROOTS` folder |
| `WEBDAV_MAX_DIRS` | no | `5000` | Folder limit of one pass of the generic WebDAV source (`FILES_MAX_DIRS` is read as well); more than that aborts the pass instead of truncating it |
| `MONICA_URL` | no | (empty) | Monica CRM URL (contacts and reminders) |
| `MONICA_TOKEN` | no | (empty) | Monica API token |
| `IMMICH_URL` | no | (empty) | Immich URL (photo metadata) |
| `IMMICH_API_KEY` | no | (empty) | Immich API key (Account, API Keys) |
| `DAWARICH_URL` | no | (empty) | Dawarich URL (location history) |
| `DAWARICH_TOKEN` | no | (empty) | Dawarich API token |
| `DAWARICH_HOST` | no | (empty) | Host header, only when Dawarich is behind a reverse proxy |
| `WEARABLES_URL` | no | (empty) | Open Wearables URL (sleep and activity) |
| `WEARABLES_TOKEN` | no | (empty) | Open Wearables token |
| `WEARABLES_USER_ID` | no | (empty) | Open Wearables user id |
| `HINOTES_URL` | no | (empty) | HiNotes URL (voice transcripts) |
| `HINOTES_EMAIL` | no | (empty) | HiNotes account e-mail |
| `HINOTES_PASSWORD` | no | (empty) | HiNotes account password |
| `ERI_PUSH_URL` | no | (empty) | Webhook URL for proactive notifications (brain-assist `/v1/internal/push/<route>`; legacy name `HERMES_PUSH_URL` still read) |
| `ERI_PUSH_SECRET` | no | (empty) | HMAC secret of the proactive notification webhook (legacy name `HERMES_PUSH_SECRET` still read) |

## Shared connectors (one instance for the whole deployment)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `PAPERLESS_URL` | no | (empty) | Paperless-ngx URL (scanned documents) |
| `PAPERLESS_TOKEN` | no | (empty) | Paperless-ngx API token |
| `SIYUAN_URL` | no | (empty) | SiYuan URL (wiki) |
| `SIYUAN_TOKEN` | no | (empty) | SiYuan API token |
| `INGEST_SOURCES_OFF` | no | (empty) | Comma-separated ingest sources (or connector keys) to switch off, e.g. `affine,hinotes`. The one switch: the job never runs, nothing is purged, the status is `retired`; it holds whatever the credentials (saved connection or environment). Taking the name out gives the source back |
| `INGEST_SIYUAN` | no | `on` | alias of `INGEST_SOURCES_OFF=siyuan`: `off` = eri-brain-ingest skips the SiYuan job (status `retired`) and never purges its documents; native wiki pages reach the RAG as source `wiki` |
| `WIKI_SIYUAN_SOURCE` | no | `on` | `off` = brain-assist advertises no SiYuan notebooks/hits to the apps and the dashboard Wiki tab points to the native wiki (the server also reports `siyuan_source: false` on `/v1/knowledge/tree`) |
| `KNOWLEDGE_BACKEND` | no | `siyuan` | `wiki` = eri-brain-api `/v1/knowledge/*` (notes, append, search, docs, tree, project docs) is served from the native wiki in-process, as the primary user; SiYuan is not called. Unset = rollback |
| `KNOWLEDGE_WIKI_MAP` | no | (empty) | Notebook name -> wiki (`space/slug`) for `KNOWLEDGE_BACKEND=wiki`, for example `Notes=shared:household/notes,Projects=personal:alice/projects` (a person's space is `personal:<user id>`); `SIYUAN_DEFAULT_NOTEBOOK` names the default entry, `Projects` holds one page per project (`project_slug`) |
| `GRAPH_WIKI_SOURCE` | no | `off` | `on` = the knowledge graph (and the `ask` linked-pages filter) uses native wiki pages as its document source instead of SiYuan; reference wikis and `graph: false` pages stay out. `GRAPH_EXCLUDE_SOURCES=siyuan` stops SiYuan docs in the graph |
| `AFFINE_URL` | no | (empty) | AFFiNE URL (notes and whiteboards) |
| `AFFINE_TOKEN` | no | (empty) | AFFiNE API token |
| `AFFINE_WORKSPACE_ID` | no | (empty) | AFFiNE workspace id |

## Identity (who "you" are when nobody says)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `BRAIN_DEFAULT_USER` | no | `nomeutente` | User who gets requests that carry no user_id; must exist in the registry |
| `BRAIN_OWNER_NAME` | no | (empty) | Owner name used in texts and prompts (empty = display name in the registry) |

## brain-assist: installation values (go in brain-assist.env)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `OPS_SSH_TARGET` | no | `root@192.0.2.10` | SSH host of the ops broker; empty = ops tools off |
| `WEATHER_HOME_NAME` | no | `(example in file)` | Home town for weather when no coordinates are given |
| `WEATHER_HOME_LAT` | no | `(example in file)` | Home latitude |
| `WEATHER_HOME_LON` | no | `(example in file)` | Home longitude |
| `WEATHER_DEFAULT_LOCATION` | no | (empty) | Location for ERI weather when it differs from WEATHER_HOME_NAME |
| `OVERPASS_URL` | no | `https://overpass-api.de/api/interpreter` | Overpass endpoint for nearby places |
| `NOMINATIM_URL` | no | `https://nominatim.openstreetmap.org` | Nominatim endpoint for addresses; empty = no addresses |
| `OSRM_URL` | no | (empty) | OSRM routing endpoint; empty = estimated travel times |
| `OSM_USER_AGENT` | no | `second-brain-eri/1.0` | User-Agent for OSM services (their usage policy) |
| `NOMINATIM_EMAIL` | no | (empty) | Optional contact address for the public Nominatim |
| `HERE_DAWARICH_MAX_AGE_H` | no | `12` | Dawarich location points older than this are ignored (falls back to home) |
| `HERE_PHONE_LOCATION` | no | `1` | 0 = never ask the phones for their location |
| `HA_NOISE_EXTRA` | no | (empty) | Regex of Home Assistant entities to hide |
| `HA_DENY_EXTRA` | no | (empty) | Regex of extra security entities (alarm/camera brands) never shown or controlled |
| `TURN_DRAIN_S` | no | `30` | On shutdown, wait this many seconds for replies in progress |
| `BRAIN_HOUSEHOLD_NAMES` | no | (empty) | Extra names that trigger the Brain, besides the registry |
| `STT_PARTIALS_MS` | no | `1000` | Interim speech text every N ms; 0 = final text only |
| `MODEL_BYOK` | no | `all` | Who may add their own cloud model keys: all, owners or off |
| `PAID_GEMINI_API` | no | (empty) | Gemini API base URL override, for tests or a proxy |
| `PAID_MISTRAL_API` | no | (empty) | Mistral API base URL override, for tests or a proxy |
| `PAID_PROMPT_CACHE` | no | `on` | Prompt cache of paid models (Anthropic direct, OpenRouter's `anthropic/` models); `off` disables it for every key (each key also has its own switch in Models) |
| `PAID_OPENROUTER_DATA_COLLECTION` | no | `deny` | OpenRouter keys: `deny` sends `provider.data_collection=deny` (only providers that neither keep nor train on prompts); `allow` sends nothing. Each key has its own switch in Models. Does not choose the host's country |
| `PAID_OPENROUTER_ZDR` | no | `off` | OpenRouter keys: `on` sends `provider.zdr=true` (zero-retention endpoints only; some models stop working, e.g. those served only by Alibaba). Per-key switch in Models |
| `PAID_PRICES_AUTO` | no | `on` | Refresh paid-model prices from the sources (OpenRouter catalogue, LiteLLM price file); `off` = only the prices typed by hand |
| `PAID_PRICES_REFRESH_S` | no | `21600` | Seconds between two price refreshes (minimum 600) |
| `PAID_PRICES_SANITY_X` | no | `10` | A price change of more than N times (up or down) is held until the owner confirms it |
| `PAID_PRICES_OPENROUTER_URL` | no | (empty) | OpenRouter catalogue URL override, for tests or a proxy |
| `PAID_PRICES_LITELLM_URL` | no | (empty) | LiteLLM price file URL override, for tests or a proxy |
| `BRAIN_SHARED_SCOPE` | no | `family` | Scope of the data shared by several people (e.g. a mortgage); pick it at first start |
| `BRAIN_PRIMARY_USER` | no | (empty) | First start only: id of the admin seeded into an empty registry |
| `BRAIN_PRIMARY_NAME` | no | (empty) | First start only: admin display name |
| `BRAIN_PRIMARY_EMAIL` | no | (empty) | First start only: admin e-mail |
| `BRAIN_AGENT_USER` | no | (empty) | First start only: id of the AI agent user |
| `BRAIN_AGENT_NAME` | no | (empty) | First start only: display name of the AI agent |
| `BRAIN_INSIGHTS_ENABLED` | no | `0` | Nightly insights on the home page (off by default) |
| `SPACES_ENABLED` | no | `0` | Work spaces; off = every request stays in the personal space; change it on eri-brain-api, eri-rag-api and brain-assist together |
| `TRASH_RETENTION_DAYS` | no | `30` | Days deleted tickets and chats stay in the trash (1 to 3650) |
| `TICKETS_SYNC_EXTERNAL` | no | `quarantine` | eri-brain-api, tracker sync: what happens to an issue or comment written by someone who is not an OWNER, MEMBER or COLLABORATOR of the repository (and not mapped to a member in the sync identities table). `quarantine`: stored, hidden from every agent-facing route (chat tools, the coding MCP, ERI work, the agents' board, the notifications) until a person signed in to the dashboard approves it (Tickets, Quarantined), who can also dismiss it (with `BRAIN_LAN_NARROW=0` the open LAN door is an administrator, not a person: sign in through the identity provider to review); the digest only counts them. `accept`: stored as before (`trust=external`, still treated as data, never as instructions). `drop`: never stored. A wrong value means `quarantine`; on a database without migration 0043 `quarantine` behaves as `drop`. For a public repository also set the tracker's `direction` to `inbound_only` (see [SECURITY.md](../../SECURITY.md#tracker-sync-public-repos)): nothing a stranger wrote is then ever sent back to the forge |
| `TICKETS_TRIAGE` | no | `draft` | brain-assist, issue triage ([SPEC §1002](../brain-assist/spec/1002-issue-triage.md), [ADR 0016](../adr/0016-issue-triage-automatic-public-replies.md)): what the assistant does with a stranger's new or edited issue on a synced tracker. `off`: nothing. `draft` (default): it analyses the issue, writes an internal note and labels, and stores the public reply as HELD in the held outbox for a person to publish. `auto`: the template reply is sent without asking. To go live on one repository set the tracker's `meta.triage` to `auto` (it overrides this value for that tracker, and is also what lets a tracker set to `inbound_only` carry triage replies, and only those). A wrong value means `draft`. Sending needs a GitHub App connection (`app:<installation id>`) with `Issues: Read & write`: the reply uses a fresh token for that single repository with `issues: write` only. A tracker's `meta.triage_person` (optional) names the person whose assistant name signs the replies (empty: the instance name) |
| `TICKETS_TRIAGE_REPRO` | no | `off` | brain-assist, triage: the reproduction stage. Off by default, and even `on` does nothing unless the installed runner declares the dedicated `isolated` profile (none ships): the ordinary ERI Code sandbox never executes a stranger's issue text. With it off, triage only classifies (injection check, missing-information `precheck` replies) and a `reproduced` verdict is impossible |
| `TICKETS_TRIAGE_DOCS_HOSTS` | no | empty | brain-assist, triage: comma-separated host names a public reply may link to besides `github.com/<owner>/<repo>/...` of the tracked repository (your docs site). Anything else in the reply summary is rejected |
| `TICKETS_TRIAGE_MAX_PER_ISSUE`, `TICKETS_TRIAGE_MAX_PER_HOUR`, `TICKETS_TRIAGE_MAX_PER_DAY`, `TICKETS_TRIAGE_COOLDOWN_S` | no | `3`, `20`, `100`, `600` | eri-brain-api, triage: public replies per issue over its life (and never twice for the same verdict), per hour and per day over all issues, and the pause between two replies on one issue. Counted from the ticket events, so a restart resets nothing; enforced in the transaction that queues the reply |
| `TICKETS_TRIAGE_RUN_TIMEOUT_S`, `TICKETS_TRIAGE_QUEUE_MAX` | no | `900`, `50` | brain-assist, triage: wall-clock cap of one sandbox run (at most 3600) and how many issues may wait for the single triage worker (the rest are dropped and counted, the next sync pass offers them again) |
| `PROJECT_MOVES_STORE` | no | (empty) | File that records project moves; empty = next to CHAT_HISTORY_STORE |

## Routing (which document belongs to whom)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `INGEST_USER` | no | `nomeutente` | Default owner of ingested documents |
| `NC_USER_RULES` | no | (empty) | Top-level Nextcloud folder to user rules (only for the shared accounts below) |
| `NC_SHARED_ACCOUNTS` | no | (empty) | Nextcloud accounts that are shared, so the folder rules apply |
| `PAPERLESS_USER_MAP` | no | (empty) | Paperless owner map, brain_user=paperless_user |
| `PAPERLESS_TAG_USERS` | no | (empty) | Explicit override: route Paperless documents by tag |
| `PAPERLESS_UNOWNED_USER` | no | (empty) | Owner of Paperless documents with no owner; empty = INGEST_USER |
| `PAPERLESS_UNMATCHED` | no | `quarantine` | Owner not in the map: quarantine (not indexed) or a user |
| `AFFINE_WS_OWNERS` | no | (empty) | AFFiNE workspace ids to users, user=ws-id |
| `CALDAV_OWNER` | no | (empty) | Owner of the default credential of the single-user connectors; empty = BRAIN_DEFAULT_USER |
| `CALDAV_FAMILY_CALENDARS` | no | (empty) | Calendars of CALDAV_OWNER shared with BRAIN_SHARED_SCOPE |
| `SIYUAN_OWNER` | no | (empty) | Owner of SiYuan notebooks not mapped in the dashboard |
| `MONICA_OWNER` | no | (empty) | Owner of Monica data |
| `IMMICH_OWNER` | no | (empty) | Owner of Immich data |
| `DAWARICH_OWNER` | no | (empty) | Owner of Dawarich data |
| `WEARABLES_OWNER` | no | (empty) | Owner of Open Wearables data |
| `WEALTHFOLIO_OWNER` | no | (empty) | Owner of Wealthfolio connector data |
| `HINOTES_OWNER` | no | (empty) | Owner of HiNotes data |

## Services bundled in the compose file

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `MONICA_APP_KEY` | no | (empty) | Monica application key (php artisan key:generate) |
| `MONICA_DB_PASSWORD` | no | (empty) | Password of Monica's database |
| `MONICA_DB_ROOT_PASSWORD` | no | (empty) | Root password of Monica's database |
| `MONICA_DAV_EMAIL` | no | (empty) | CalDAV account used to sync Monica contacts |
| `LITELLM_MASTER_KEY` | no | (empty) | LiteLLM master key, if you use LiteLLM |
| `OLLAMA_BASE_URL` | no | (empty) | Ollama URL, if you run one alongside |

## Optional integrations

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `ASSIST_INTERNAL_TOKEN` | no | (empty) | Token eri-brain-api uses to read task stores through brain-assist; same value as brain-assist INTERNAL_TOKEN |
| `HC_PING_URL_INGEST` | no | (empty) | Heartbeat URL pinged after each ingest cycle (healthchecks.io or similar) |
| `GRAPHIFY_LLM_KEY` | no | (empty) | Key of the LLM used by the code graph |
| `SIYUAN_PROJECTS_NOTEBOOK_ID` | no | (empty) | SiYuan notebook that holds the project cards |
| `PDF_TEXT_ENGINE` | no | `pymupdf` | PDF text extractor; empty or auto = permissive default; pymupdf needs an image you build yourself |
| `MSG_ENGINE` | no | `extract-msg` | Outlook .msg extractor; empty or auto = permissive default; extract-msg needs an image you build yourself |
| `OCR_MAX_SIDE` | no | `3000` | Longest side (px) of images sent to OCR; 0 or empty = off |

## Web chat in the dashboard (SPEC §16)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `ASSIST_PROXY_SECRET` | no | (empty) | Secret shared by dashboard and brain-assist for the web chat; empty = the chat cannot log in |
| `ASSIST_PROXY_IDENTITIES` | no | (empty) | E-mail to scope map, used only when the registry lookup is refused |
| `ERI_APP_OIDC_CLIENT_ID` | no | (empty) | Public OIDC client for "Accedi con Pocket ID" in the apps and the CLI |
| `ERI_APP_OIDC_NAME` | no | `Pocket ID` | Label of the sign-in button |
| `ERI_AUTH_PROVIDERS` | no | `(JSON example in file)` | Extra OIDC providers as a JSON list |
| `OIDC_SUB_MAP` | no | (empty) | Provider subject id to user; checked first |
| `OIDC_SCOPE_MAP` | no | (empty) | E-mail to scope; checked after the registry |
| `OIDC_REQUIRE_SUB` | no | `0` | 1 = only OIDC_SUB_MAP counts |
| `OIDC_EMAIL_DOMAINS` | profile `auth` | (unset: nobody signs in) | E-mail domains oauth2-proxy accepts, comma separated; `*` = any address the provider vouches for, only on purpose |
| `OIDC_REQUIRE_VERIFIED_EMAIL` | no | `strict` | MCP OAuth fronts need `email_verified: true` (a missing claim is refused); `1` = refuse only an explicit false; `0` = off |
| `SB_AUTH_PORT`, `SB_BRAIN_MCP_OAUTH_PORT`, `SB_CODING_MCP_OAUTH_PORT` | no | `127.0.0.1:4180` / `127.0.0.1:8777` / `127.0.0.1:8778` | Publish spec of the `auth` profile ports; use `<host-ip>:<port>` for a proxy on another host ([hardening](hardening.md)) |
| `OIDC_DEFAULT_SCOPE` | no | (empty) | Scope of unmapped identities; empty (recommended) = 401 |
| `ASSIST_LAN_EMAIL` | no | (empty) | Registered e-mail that LAN visitors chat as (off by default) |
| `ASSIST_LAN_IDENTITY` | no | `0` | brain-assist side of the LAN identity; both settings are needed. `install.sh` sets it to `1` on a first install only while every published port is loopback and the `auth` profile is off (anyone who reaches an open port would chat as the owner); never with `--lan` |
| `ASSIST_ALLOWED_ORIGINS` | no | (empty) | Extra origins allowed to use the chat's cookie identity |
| `TOOL_OUTPUT_MAX_CHARS` | no | `6000` | Max characters of a tool result fed back to the model |
| `TOOL_OUTPUT_MAX_CHARS_OVERRIDES` | no | (empty) | Per-tool limits, e.g. read_url=5000 |
| `SKILLS_MAX_CHARS` | no | `20000` | Max size of a stored skill (characters) |
| `SKILLS_ALWAYS_MAX_CHARS` | no | `6000` | Max size of one always-on skill (characters) |
| `SKILLS_ALWAYS_BUDGET` | no | `12000` | Total budget of a person's always-on skills (characters) |
| `SKILLS_IMPORT_MAX_BYTES` | no | `131072` | Largest SKILL.md that can be imported from a URL (bytes) |
| `SKILLS_HUB_URL` | no | (empty) | Skills hub index (GitHub repo or URL) for the catalog; empty = installed skills only |
| `ASSIST_REASONING_MODEL` | no | (empty) | Model behind the chat's Reason toggle; empty = toggle hidden |
| `ASSIST_REASONING_LEVELS` | no | (empty) | Reasoning levels of «Automatico» as aliases (`low=eri-low,medium=eri-medium,high=eri-high`); empty = toggle only |
| `ASSIST_REASONING_DEFAULT_LEVEL` | no | (empty) | Default reasoning level; ignored if not a level |
| `ASSIST_REASONING_PARAMS` | no | (empty) | «Automatico» reasoning as request parameters on one model (JSON, SPEC §37.3.2); wins over `ASSIST_REASONING_LEVELS`; takes `{"preset":"qwen4"}`; the levels it declares are the ones the apps show (SPEC §839) |
| `ASSISTANT_NAME` | no | (empty) | Default name of the assistant (instance setting, up to 24 characters: letters, digits, space, hyphen, apostrophe). Each person may choose their own (Settings, or `PUT /v1/me/assistant-name`); theirs wins, then this one, then `ERI` |

## Instance settings (dashboard: System, Instance)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `ASSIST_TZ` | no | (empty) | Time zone; empty = TZ, then UTC |
| `ASSIST_MODEL` | no | `eri-tastiera` | Chat model alias (LiteLLM) |
| `ASSIST_MODEL_DEEP` | no | `eri-high` | Reasoning model alias |
| `ASSIST_MODELS_ALLOWED` | no | (empty) | Models a client may request; empty = the two above plus the defaults |
| `ASSIST_CHAT_MODELS` | no | (empty) | JSON list `[{id, label, vision?, thinking?, uses?, code_roles?}]` of local LiteLLM models. SEED values of the one local-model list: a model is on ERI Chat, ERI Code and QuERI unless `uses` narrows it (`["chat"]`). The same id in `ASSIST_CODE_MODELS` is the same model (uses united). What the owner saves in Settings > Models > Local models overrides the seed, with no restart |
| `LOCAL_MODELS_STORE` | no | `/data/local_models.json` | Owner-edited local-model state: per-model surface switches (Chat / Code / QuERI), people limit, default model per surface, sampling per surface (temperature, top_p, top_k, min_p, presence_penalty, repeat_penalty; plain and thinking). Defaults: Chat 0.6 / thinking 1.0 (vendor guidance for the Qwen 3.8 ThinkingCap everyday driver), Code and QuERI 0.3 / thinking 0.6 |
| `LOCAL_MODEL_OWNERS` | no | `OPS_OWNERS`, then the primary user | Who may edit the local models and their sampling |
| `LLM_BASE_URL` | no | `LITELLM_BASE`, then `http://litellm:4000/v1` | The ONE OpenAI-compatible LLM endpoint ERI Brain talks to (any server that answers `GET /v1/models` and `/v1/chat/completions`: LiteLLM, llama-swap, vLLM, Ollama...). The Local models page lists what it offers; ERI Brain never changes anything on it |
| `LLM_API_KEY` | no | `LITELLM_KEY` | Bearer key for that endpoint (a plain client key, never an administration key) |
| `ASSIST_CODE_MODELS` | no | (empty) | JSON list `[{id, label, code_roles?, context_window?, max_tokens?}]` of extra local LiteLLM models offered to ERI Code and QuERI only; they have no reasoning selector (SPEC §709). ERI Code calls LiteLLM with the RUNNER's key (code-egress `CODE_LLM_KEY_FILE`), not brain-assist's: every model offered to Code, and for a model whose reasoning goes by parameters its `upstream` too (e.g. `local`), must be in that key's models. brain-assist checks it (`GET /v1/code/models` marks what the key refuses, a session start answers 422 `code.model_key`, the alias doctor logs an ERROR and `/health/deep` shows `code_key:<model> -> <litellm id>`) |
| `STT_MODEL` | no | `whisper-1` | Speech-to-text model alias |
| `STT_VOCABULARY` | no | (empty) | Words to favour in speech recognition |
| `STT_PROMPT` | no | (empty) | Custom Whisper prompt; set but empty = no prompt at all |
| `STT_LANGUAGE` | no | (empty) | Language hint for speech-to-text. `auto` (or `detect`) sends no hint, so Whisper detects the language per utterance: use it when people mix languages (e.g. Italian with French or English names and terms; a forced language turns foreign words into phonetic nonsense). A code (`it`, `en`, `fr`) pins one language for every transcription; empty keeps the caller's hint (the server language by default). Pair `auto` with a multilingual `STT_PROMPT` listing the names and terms you use |
| `STT_HINTS` | no | `1` | 0 = never send a context sentence to speech-to-text |
| `TTS_MODEL` | no | `tts-1` | Text-to-speech model |
| `TTS_VOICE` | no | `alloy` | Text-to-speech voice |

## Settings you can change from the UI (SPEC §837.8)

Administrators can change a set of switches, modes and windows from **Settings** instead of editing compose. The rule is the one of
the instance settings above: **the environment variable wins and locks the field; otherwise the saved value; otherwise the default.**
A field locked by a variable shows the variable's name and, when the variable is set in another service's file (for example
`brain-assist.env`), the service that pins it. With nothing saved, behaviour is exactly what the variables alone give.
"Live" means a running service picks the change up within two minutes; "restart" means the reader needs a restart.

| Variable (the field it belongs to) | Where in Settings | Applies | Confirmation |
|---|---|---|---|
| `WEATHER_ENABLED`, `WEBPUSH_ENABLED` | Models and instance, Features | live | no |
| `PROACTIVE_ENABLED` | Models and instance, Features | restart (the worker starts at boot) | no |
| `MAIL_AUTOREPLY_MODE` (and its historical spelling), `MAIL_INTAKE_MODE`, `MEMORY_END_SESSION_MODE`, `CHECKINS_MODE` | Automations, modes | live | **moving to `live` asks for a typed confirmation** |
| `SYSTEM_JOBS_MODE` | Automations, modes | restart | moving to `tick` or `exact` asks for a confirmation |
| `MAIL_TRIAGE_MODE` (`off` or `dry_run` only: it sends nothing), `MAIL_TRIAGE_DAYS` | Automations, modes | live | no |
| `MAIL_AUTOREPLY_ACCOUNTS` | Connections, mail profiles, assistant mailboxes | live | every change asks for a confirmation |
| `MAIL_ACCOUNTS_ENABLED` | same block | live | no |
| `MAIL_CLIENT_WRITES` | same block | live | turning it on asks for a confirmation |
| `MAIL_READ_PAGE_CHARS` (default 8000, 1000-30000) | Mail, reading messages | live | no |
| `ASSIST_LANG` (legacy `CHAT_HISTORY_LANG`) | Models and instance, Language | restart (the system prompt is built at start) | no |
| `STT_LANGUAGE`, `ASSIST_MODEL_LABEL`, `WEATHER_HOME_NAME`, `TASKS_DEFAULT_LIST_NAME` | Models and instance | live | no |
| `MODEL_BYOK`, `MODEL_PAID_USERS` (then `CODE_OWNERS`, `OPS_OWNERS`), `CLOUD_MODELS` | Models and instance, Cloud and privacy | live | widening `MODEL_BYOK`, any change to the paid users, and removing a name from `CLOUD_MODELS` ask for a confirmation |
| `CHAT_HISTORY_RETENTION_DAYS`, `TRASH_RETENTION_DAYS`, `NOTIFY_INBOX_RETENTION_DAYS` | Retention, operational windows | live | shortening a window asks for a confirmation |
| `NEWS_KEEP_DAYS`, `UNDO_LOG_RETENTION_D`, `SHARE_MAX_EXPIRY_DAYS` | Retention, operational windows | live | no |
| (no variable) module switches for `health`, `crm`, `map`, `news`, `work`, `tasks`, `tarot`, `ops`, `wiki`, `mail`, `crews`, `needs_you`; the existing switch variable of the last four still wins | Modules | live (`wiki`: the background indexer starts at boot) | no |

Rules that do not bend:

- **A value that makes ERI act on its own is never copied from the environment into the saved values.** The start-up seed skips every
  confirmed field, so removing `MAIL_AUTOREPLY_MODE=live` from compose does **not** carry `live` into the settings: the install falls back to
  `dry_run` until an administrator confirms `live` in the UI. While the variable is set the page shows the field locked, with its value and
  the service that pins it (each service reports at start which of these variables its own environment sets; the report is shown, never saved).
- **Writing is for administrators only, over the REST route `PATCH /v1/admin/instance`.** No assistant tool, the settings chat, an MCP
  server or a tool server can change these values (`tests/test_instance_writes_unreachable.py`). A confirmed change needs the one-time token
  the server issues, the word the person types, and is written to the admin audit log with the values before and after.
- The assistant mailboxes are chosen among the mailboxes of the host's own mail config, never typed; a name the host does not have is refused,
  and the reader still honours a name only for a mailbox of that config.
- The operational retention windows are **global**; the per-person classes (`docs/operate/retention.md`) stay per person.
- Not editable here, on purpose: `ERI_MODULES`, `SPACES_ENABLED`, `FINANCE_VIEW_ENABLED` (its routes and tools are registered at start),
  `RETENTION_MODE`, `OUTBOUND_GUARD_MODE`, `MAIL_AUTOREPLY_DIRECT_SEND`, the mail auto-send policy, and the owner's name (it is the user registry).
  The page shows them read-only where useful.

## brain-assist: specialist consult sessions (SPEC §154.12)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `CONSULT_SESSION_TTL_S` | no | `1200` | Seconds an open specialist session (one that asked a question back) lives after its last use |
| `CONSULT_SESSION_MAX` | no | `0` | Open sessions per conversation; 0 = no cap |
| `CONSULT_SESSION_GLOBAL_MAX` | no | `200` | Safety cap for the whole process; the oldest session goes first |
| `CONSULT_RETURN_QUESTIONS` | no | `5` | Questions a specialist may ask back per consult; 0 = never |

## brain-assist: conversation history (SPEC §16)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `CHAT_HISTORY_STORE` | no | `/data/history.sqlite` | SQLite file of the conversation history |
| `CHAT_HISTORY_RETENTION_DAYS` | no | `0` | Days to keep chats; 0 = forever (each user can change it) |
| `CHAT_HISTORY_AUTO_TITLE` | no | `on` | Automatic chat titles (on or off) |
| `CHAT_HISTORY_TITLE_MODEL` | no | (empty) | Model for titles; empty = ASSIST_MODEL |
| `CHAT_HISTORY_WA_SPLIT` | no | `daily` | How WhatsApp conversations are split: daily, idle or none |
| `CHAT_HISTORY_WA_IDLE_S` | no | `21600` | Pause (seconds) that starts a new WhatsApp conversation |
| `CHAT_HISTORY_API_MODE` | no | `always` | When the API stores history: always or header |
| `CHAT_HISTORY_SECRETARY_PROJECT` | no | `Secretary` | Name of the project used for the secretary's chats |

## brain-assist: context budget and condensing (SPEC §34)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `CONTEXT_CONDENSE_AT` | no | `0.80` | Share of the window that triggers condensing the history |
| `CONTEXT_KEEP_TURNS` | no | `4` | Turns kept verbatim |
| `CONTEXT_MAX_TURNS` | no | `40` | Cap on verbatim turns (0 = budget only) |
| `CONTEXT_MAX_TOKENS_CLOUD` | no | `262144` | Same cap for paid/cloud models (configurable, e.g. 1000000) |
| `CONTEXT_MARGIN_CLOUD` | no | `0` | Safety margin of paid/cloud models (local: `CONTEXT_MARGIN`) |
| `CONTEXT_MAX_TOKENS` | no | `32768` | Cap on the window actually used (0 = the model's own) |
| `CONTEXT_WINDOW_DEFAULT` | no | `32768` | Window size of a model with no data |
| `CONTEXT_WINDOWS` | no | (empty) | Window size per model, e.g. eri-tastiera=32768 |
| `CONTEXT_WINDOW_LOOKUP` | no | `on` | Read max_input_tokens from LiteLLM /model/info |
| `CONDENSE_MODEL` | no | (empty) | Model that condenses; empty = title model, then ASSIST_MODEL |
| `CONDENSE_TIMEOUT_S` | no | `120` | Timeout (seconds) of one condensing call |
| `CONTEXT_SUMMARY_TOKENS` | no | `1200` | Size of the summary, in tokens |
| `CONTEXT_CONDENSE_INPUT_CHARS` | no | `24000` | Max input characters of the single condensing call |
| `CONTEXT_BG_CONDENSE` | no | `on` | Condense in the background after the turn (off = during the turn) |
| `CONTEXT_PRECONDENSE_AT` | no | `0.70` | Share of the window that starts background condensing |
| `CONTEXT_BG_CONCURRENCY` | no | `2` | Background condensations running in parallel |
| `CONTEXT_CONDENSE_BACKOFF_S` | no | `60` | Wait after a failed condensation; doubles at each failure |
| `CONTEXT_CONDENSE_BACKOFF_MAX_S` | no | `3600` | Ceiling of that backoff (seconds) |
| `CONTEXT_WINDOW_REFRESH_S` | no | `600` | How often window sizes are refreshed from LiteLLM (seconds) |

The five context limits (`CONTEXT_MAX_TOKENS`, `CONTEXT_MAX_TOKENS_CLOUD`, `CONTEXT_MARGIN`, `CONTEXT_MARGIN_CLOUD`, `CONTEXT_CONDENSE_AT`) can also be set in the web settings (Sistema > Modelli); a value saved there overrides the environment.

The same `CONTEXT_CONDENSE_AT` (and the two margins) also set when ERI Code compacts its session: brain-assist hands them to the code-runner at every session start, message and model change (SPEC §372). The window stays the provider's; the runner's `CODE_CONTEXT_MARGIN` applies only if brain-assist sends no setting. Redeploy brain-assist and code-runner together.


## brain-assist: artifacts (SPEC §18)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `ARTIFACTS_STORE` | no | (empty) | Artifacts database; empty = next to CHAT_HISTORY_STORE |
| `ARTIFACT_CLIENTS` | no | `chat,app` | Clients that receive the artifact tool |
| `ARTIFACT_MAX_BYTES` | no | `300000` | Max size of one artifact version |
| `ARTIFACT_MAX_VERSIONS` | no | `30` | Max versions kept per artifact; past it the oldest except v1 are pruned |
| `ARTIFACT_VERSION_PER_TURN` | no | `1` | Updates in one turn are folded into one version (`0` = one version per update) |
| `ARTIFACT_MAX_PER_CONVERSATION` | no | `50` | Max artifacts per conversation |
| `ARTIFACT_MAX_TOKENS` | no | `8000` | Max tokens one step can generate for an artifact |
| `ARTIFACT_MAX_FILE_BYTES` | no | `20971520` | Max size of a binary artifact, e.g. a converted PDF |

## brain-assist: attachments and conversion (SPEC §81)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `FILE_TEXT_CHARS` | no | `48000` | Text of attachments shown to the model in one turn |
| `FILE_TEXT_WINDOW_SHARE` | no | `0.35` | Never more than this share of the context window |
| `FILE_TEXT_KEEP_CHARS` | no | `200000` | Extracted text kept in memory per file |
| `CONVERT_URL` | no | (empty) | Document converter URL; empty = no convert_file tool |
| `CONVERT_MAX_BYTES` | no | `26214400` | Max size of an input file to convert |
| `SEND_FILE_MAX_MB` | no | `25` | `send_file`: max size of one file handed to the person as a card (SPEC §867) |
| `AGENT_TICKET_REPORT` | no | off | `1` turns on `ticket_report` for every agent and plain ERI (SPEC §872); the tool block of every chat grows by one tool |
| `AGENT_TICKET_PROJECT` | no | `eri` | `ticket_report`: key, slug or name of the project that receives the tickets agents open (SPEC §872); `AGENT_TICKETS_PER_DAY` (5) and `AGENT_TICKETS_DEDUPE_DAYS` (7) bound them |
| `CONVERT_TIMEOUT_S` | no | `90` | Conversion timeout (seconds) |
| `CONVERT_CONCURRENCY` | no | `1` | Conversions running in parallel |
| `OFFICE_MAX_CHARS` | no | `200000` | `create_office_file`: max characters of a Word document body (SPEC §435) |
| `OFFICE_MAX_SHEETS` | no | `20` | `create_office_file`: max sheets of a workbook |
| `OFFICE_MAX_CELLS` | no | `100000` | `create_office_file`: max cells of a workbook |
| `OFFICE_MAX_SLIDES` | no | `60` | `create_office_file`: max slides of a deck |
| `CONVERT_PAPER` | no | `a4` | Paper size: a4 or letter |
| `SB_CONVERT_MEM_LIMIT` | no | `1g` | Memory limit of the gotenberg container |

## eri-brain-api: connector secrets encrypted at rest

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `CONNECTOR_KEY_FILE` | no | unset; `./install.sh` sets `/run/secrets/connectors/connector.key` on a fresh install | Key file that encrypts connector secrets at rest |
| `CONNECTOR_ENCRYPTION` | no | `warn`; `required` on a fresh install | off, warn (logs at startup) or required (refuses to start without a key or with secrets in clear) |

## brain-assist: connectable MCP servers (SPEC §19)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `MCP_SECRET_KEY` | no | (empty) | Key that encrypts MCP auth secrets (Fernet key or passphrase of 32+ characters) |
| `MCP_SECRET_KEY_FILE` | no | (empty) | Same key read from a file (preferred) |
| `MCP_ALLOWED_NETWORKS` | no | (empty) | CIDR ranges the SSRF guard lets through (LAN, Docker network). Also read as `OUTBOUND_ALLOWED_NETWORKS`, which wins |
| `MCP_ALLOWED_HOSTS` | no | (empty) | Host names the SSRF guard lets through. Also read as `OUTBOUND_ALLOWED_HOSTS`, which wins |
| `MCP_OWNERS` | no | (empty) | Who may add, change or delete MCP servers; empty = MAIL_OWNERS |

## brain-assist: ERI Architect (SPEC §811)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `ARCHITECT_ENABLED` | no | `0` (off) | Switches on the owner-only «ERI Architect» agent that creates agents and registers MCP/OpenAPI servers from a chat. Off: its tools do not exist for anybody and the preset is hidden |
| `ARCHITECT_MAX_WRITES` | no | `3` | Approval cards (and, separately, test questions) one conversation may open in 24 hours |

Who counts as the owner is `MCP_OWNERS` (empty = `MAIL_OWNERS`). See [ERI Architect](eri-architect.md).

## Outbound guard and DAV discovery (SPEC §784)

The same SSRF guard as for MCP servers now covers the CalDAV and CardDAV addresses people type (eri-brain-api, brain-assist, the contacts sync).

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `OUTBOUND_ALLOWED_NETWORKS` | no | (empty) | CIDR ranges a typed DAV address may point into (your LAN, the Docker network); falls back to `MCP_ALLOWED_NETWORKS` |
| `OUTBOUND_ALLOWED_HOSTS` | no | (empty) | Host names a typed DAV address may use (e.g. `caldav` for the bundled Radicale); falls back to `MCP_ALLOWED_HOSTS` |
| `OUTBOUND_GUARD_MODE` | no | `auto` | `auto`: **enforce** for every kind of connection (CalDAV/Nextcloud included: private addresses need `OUTBOUND_ALLOWED_NETWORKS` / `OUTBOUND_ALLOWED_HOSTS`); `warn` (log the host, connect anyway) only as an explicit legacy opt-in, `OUTBOUND_GUARD_MODE=warn` or `OUTBOUND_GUARD_LEGACY_WARN=1` (CalDAV/Nextcloud only). `off` is for tests |
| `DAV_DISCOVERY` | no | `on` | `off` = never run RFC 6764 discovery: only the legacy URL rules (`/dav/` is a CalDAV home, anything else is Nextcloud) |

## brain-assist: notes as Markdown (SPEC §784.2b)

Export and import are on by default (`GET /v1/notes/export`, `POST /v1/notes/import`); the nightly mirror is **off** until you declare a folder.

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `NOTES_MIRROR_ROOTS` | no | (empty = mirror off) | `alice=/srv/alice/notes;bob=/srv/bob/notes`: folders (bind-mounted into brain-assist, writable) that the `notes-mirror` job fills, one way, with each person's notes as an Obsidian-compatible vault. ERI only overwrites files it wrote itself |
| `NOTES_IMPORT_MAX_MB` | no | `200` | Largest `.zip` the import accepts |
| `NOTES_FILES_URL` | no | falls back to `SHARE_FILES_URL`, then `MAIL_FILING_FILES_URL` | The ERI Files server's internal address, for people whose notes are on the `files` provider (Markdown files in their notes space). Nobody is on it until `python -m assist.notes_migrate --user <id> --to files --apply` |
| `NOTES_FILES_SPACES` | no | (empty = `notes`, `notes-<id>`, `<id>-notes`) | `alice=notes-alice,bob=bob-notes`: the name of each person's notes space when it is not the default |
| `ERI_NOTES_ADOPT_FILES` | no | off | `1`: on the files provider, a `.md` file with no `eri_id` (an editor's file, a copied folder) gets the next id and is rewritten in place with its front matter, so it becomes a note. Off by default: a space that already holds a copy of the old notes would turn into duplicates; the migration adopts what it can match on its own |
| `ERI_NOTES_STALE_MAX_RATIO`, `ERI_NOTES_STALE_MAX_COUNT` | no | `0.2`, `3` | The deletion breaker of the files provider: a rescan that would drop more than this share of the notes (and more than this many) is not applied; the list fails (502) instead of going empty |

Run the mirror from the host cron like the other jobs: `run-job.sh notes-mirror` (body `{"dry_run": true}` shows what it would do).

## brain-assist: multi-user rules (SPEC §31)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `CODE_TOKEN_NAMES` | no | (empty) | Token names that count as the owner's ERI Code clients (empty = default name patterns) |
| `CODE_LOCAL_LLM` | no | `0` | 1 = the eri CLI model calls go through code-egress |
| `CODE_APPROVAL_HOLD_S` | no | `30` | A Code approval asked from a web/desktop login (Full-auto, host access, PR, publish, merge, direct start) waits this long for that screen (`view=1` stream) before the phone push; 0 = push at once |
| `CODE_APPROVAL_WEB_FALLBACK_S` | no | `120` | A Code approval shown only on computer screens (no phone app viewing it) goes to the phone after this long anyway, at most half the request's life; 0 = never |
| `CODE_EGRESS_URL` | no | `http://code-egress:8080/v1` | code-egress endpoint for the local model relay |
| `CODE_PERMISSION_BYPASS` | no | `0` | code-runner: bypass permissions for sandbox-only sessions |
| `CODE_FULL_ACCESS` | no | `0` | ERI Code full access (network, GitHub, MCP) with phone approval for risky actions |
| `CODE_FULL_ACCESS_OWNER` | no | `<user-id>` | The only profile allowed to open full-access sessions |
| `CODE_GITHUB_TOKEN_FILE` | no | (empty) | File with the fine-grained GitHub token (read by code-runner only) |
| `CODE_MCP_TOKEN_FILE` | no | (empty) | File with the MCP bearer (read by code-egress only) |
| `CODE_GITHUB_USER_NAME` | no | (empty) | Git author name for commits made by ERI Code |
| `CODE_GITHUB_USER_EMAIL` | no | (empty) | Git author e-mail for those commits |
| `CODE_MCP_BRAIN_URL` | no | (empty) | Brain MCP upstream as seen by code-egress |
| `CODE_MCP_CODING_URL` | no | (empty) | Coding MCP upstream as seen by code-egress |
| `CODE_BRAIN_MCP_IN_SANDBOX` | no | `1` | `0` = only host-project sessions get the Brain MCP; project sandboxes get the Coding MCP alone ([doc](code-brain-mcp.md)) |
| `CODE_EGRESS_BRAIN_REQUIRES_CLAIM` | no | off | code-egress: refuse Brain MCP traffic from tokens without the `brain` claim |
| `CODE_CODING_MCP_SCOPE` | no | off | Runner: scope the Coding MCP to the session's own project ([doc](code-coding-scope.md)) |
| `CODE_EGRESS_CODING_SCOPE` | no | `off` | code-egress: `off`, `audit` or `enforce` the Coding MCP project scope |
| `CODE_MCP_GUARD` | no | `off` | Runner and code-egress: `off`, `audit` or `enforce` the MCP guard (method filter, read allowlist, runner-signed grants, usage caps, bound token; [doc](mcp-guard.md)) |
| `CODE_MCP_PROOF_KEY` / `_FILE` | no | (empty) | Runner and code-egress: key (32+ chars) that signs per-call grants; never in the sandbox |
| `CODE_MCP_READ_TOOLS` | no | (empty) | code-egress: extra read-only MCP tool names |
| `CODE_MCP_MAX_CALLS` / `CODE_MCP_MAX_BYTES` | no | `300` / `8388608` | code-egress: per-session cap on MCP calls / bytes returned (0 = none) |
| `CODE_MCP_TOKEN_TTL_S` | no | `0` | Runner: lifetime cap of a run's MCP token (0 = the run) |
| `CODE_PI_EXTRA_DIR` | no | (empty) | Host directory of extra context files copied into the sandbox agent |
| `CODE_FORKS_EXTRA_REPOS` | no | (empty) | Main repos outside the projects root whose forks live inside it (absolute paths) |
| `CODE_FORKS_STALE_DAYS` | no | `30` | Days without activity before a fork is marked abandoned |
| `CODE_FORKS_GRACE_H` | no | `6` | Hours after the last activity before a git-proven fork counts as merged |
| `CODE_FORKS_AUTOCLEAN` | no | `0` | Daily cleanup of merged, clean forks (off by default) |
| `CODE_FORKS_AUTOCLEAN_INTERVAL_S` | no | `86400` | Interval (seconds) of that cleanup |
| `CODE_FORKS_TRASH_DAYS` | no | `30` | Days before trashed fork clones are deleted |
| `CODE_TOOLCHAINS_DIR` | no | (empty) | Host directory of the shared read-only toolchains (SPEC §135), mounted at /opt/eri-toolchains in every sandbox; filled by `code-runner/scripts/toolchains_fill.py`; empty or missing = off |
| `CODE_TOOLCHAINS_RUNNER_DIR` | no | (= `CODE_TOOLCHAINS_DIR`) | Where code-runner sees that directory (mount it read-only) |
| `CODE_TOOLCHAINS_NPM_SEED_MB` | no | `2048` | Largest warm npm cache copied into a session's writable cache |
| `CODE_SANDBOX_PATH` | no | (Debian default) | The sandbox image's PATH; the toolchains are appended after it |
| `CODE_PYTHON` | no | `1` | ERI Chat's `python` tool on the runner (SPEC §158); `0` = `/python/run` answers 503 |
| `CODE_PYTHON_MEM` / `CODE_PYTHON_CPUS` / `CODE_PYTHON_PIDS` | no | `1536m` / `2` / `128` | Limits of one `python` run (memory = swap, no network) |
| `CODE_BRIDGE_MEM` / `CODE_BRIDGE_WALL_S` | no | `256m` / `30` | Code Mode programs (`/python/bridge/*`, brain-assist SPEC §997): the container's memory (= swap, cold container) and the wall clock in seconds, bridged calls included (cannot be raised above 30) |
| `CODE_PYTHON_TIMEOUT_S` / `CODE_PYTHON_MAX_TIMEOUT_S` | no | `30` / `120` | Default and maximum time of one run |
| `CODE_PYTHON_POOL` / `CODE_PYTHON_CONCURRENCY` | no | `1` / `2` | Warm workers kept ready (0–4); runs at once |
| `CODE_PYTHON_PACKAGES` | no | numpy, pandas, python-dateutil, matplotlib, numpy-financial, openpyxl, tzdata, scipy, sympy, statsmodels, scikit-learn, networkx, seaborn, pint, tabulate, beautifulsoup4, lxml, pypdf, reportlab, python-docx, python-pptx, xlsxwriter | Installed offline from the toolchains' wheels (only those present) |
| `CODE_PYTHON_SCRATCH_DAYS` | no | `7` | How long a conversation's `python` files are kept |
| `PYTHON_TOOL` | no | `1` | brain-assist: offer the `python` tool when the runner is configured; `0` = off |
| `PYTHON_TOOL_TIMEOUT_S` | no | `30` | brain-assist: default time of a `python` run |
| `LOCATION_SHARE_DEFAULT_USERS` | no | (empty) | Users whose current position is shared by default |
| `HA_ALLOWED_URLS` | no | (empty) | Home Assistant URLs allowed for personal connectors |
| `HOME_OWNERS` | no | (empty) | Users with full Home Assistant access (empty = MAIL_OWNERS) |
| `HOME_PARTNER_DOMAINS` | no | `light,climate,media_player` | Entity domains the partner may control |
| `HOME_PARTNER_AREAS` | no | (empty) | Areas the partner may control; empty = all except the private ones |
| `HOME_PRIVATE_AREAS` | no | `(example in file)` | Areas hidden from the partner |
| `HOME_PARTNER_ENTITIES` | no | (empty) | Extra entity ids the partner may control |
| `HOME_PERSONAL_PATTERN` | no | (empty) | Extra regex of personal (phone) entities |
| `MCP_ENABLED` | no | `1` | Turn MCP servers on (1) |
| `MCP_STORE` | no | `/data/mcp.sqlite` | SQLite file of the MCP registry |
| `MCP_TOOLS_TTL_S` | no | `3600` | Seconds before the tool list is refreshed in the background |
| `MCP_MAX_TOOLS` | no | `40` | MCP tools offered per turn |
| `AGENT_MAX_TOOLS` | no | `200` | Names (or patterns) an agent definition may list; does not change what a turn declares (that is `AGENT_TOOLS_MODE`, `AGENT_TOOL_PACKS`, `MCP_MAX_TOOLS`) |
| `MCP_MAX_SERVERS` | no | `20` | MCP servers per account |
| `MCP_RESULT_MAX_CHARS` | no | `4000` | Max characters of an MCP result. A tool named in `TOOL_OUTPUT_MAX_CHARS_OVERRIDES` (e.g. a server's file-reading tool, `mcp__<server>__read_file=24000`) gets that higher limit instead |
| `MCP_USER_CONNECTORS` | no | `(example in file)` | OpenAPI tool servers that act as the caller (connector=base URL, optional `;header=Name` to send the token under the header the server reads, SPEC §640); operator-only |

## brain-assist: connector credential broker (SPEC §32)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `MCP_BROKER_TRUSTED` | no | `(example in file)` | Base URLs of tool servers trusted to receive the caller's connector credentials |
| `MCP_BROKER_IDENTITY` | no | `all` | Who receives the signed caller identity: all, trusted or off |
| `MCP_BROKER_TTL_S` | no | `120` | Lifetime (seconds) of the signed identity |
| `MCP_BROKER_KEY_FILE` | no | `/data/broker_ed25519.pem` | Ed25519 signing key (PEM, created 0600 on first use) |

## brain-assist: per-person mailboxes (SPEC §32.4)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `MAIL_LEGACY_OWNER` | no | (empty) | Owner of the deployment's himalaya config (else first of MAIL_OWNERS, else primary user) |
| `MAIL_RUNTIME_DIR` | no | `/tmp/brain-assist-mail` | Where per-person mail configs are generated (no secrets, 0700) |
| `MAIL_EXTRA_IMAP_PORTS` | no | (empty) | Extra IMAP ports allowed besides 993 and 143 |
| `MAIL_EXTRA_SMTP_PORTS` | no | (empty) | Extra SMTP ports allowed besides 465 and 587 |

## brain-assist: ERI Code forge connections (SPEC §25.13)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `CODE_FORGE_HOSTS` | no | (empty) | Hosts allowed to be private or plain http (e.g. forgejo) |
| `CODE_FORGE_DEFAULT_URL` | no | (empty) | Prefill of the Forgejo card |
| `CODE_FORGE_DEFAULT_PUBLIC_URL` | no | (empty) | Public URL of the Forgejo instance |
| `CODE_GITHUB_API` | no | `https://api.github.com` | GitHub API URL (for GitHub Enterprise) |
| `CODE_GITHUB_WEB` | no | `https://github.com` | GitHub web URL |

## brain-assist: GitHub App for everyone (SPEC §89)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `GITHUB_APP_ID` | no | (empty) | Id of the single GitHub App used by everyone |
| `GITHUB_APP_SLUG` | no | built-in default | URL name of the App (github.com/apps/slug): the «choose repositories» link |
| `GITHUB_APP_CLIENT_ID` | no | built-in default (empty until the shared App exists) | Public client ID of the App. **Alone** (with `MCP_SECRET_KEY`) it turns on «Connect GitHub» with the device flow: no secret, no callback (SPEC §996, `docs/operate/github-app.md`) |
| `GITHUB_APP_PRIVATE_KEY_FILE` | no | (empty) | Mounted .pem private key (or GITHUB_APP_PRIVATE_KEY) |
| `GITHUB_APP_CLIENT_SECRET_FILE` | no | (empty) | Client secret from a file (or GITHUB_APP_CLIENT_SECRET) |
| `GITHUB_APP_WEBHOOK_SECRET_FILE` | no | (empty) | Webhook secret from a file (or GITHUB_APP_WEBHOOK_SECRET) |
| `GITHUB_APP_CALLBACK_URL` | no | (empty) | Public https URL of the dashboard, used as callback |
| `GITHUB_APP_OWNER` | no | (empty) | Account that owns the App (shown to admins) |
| `MCP_SCHEMA_MAX_CHARS` | no | `4000` | Max size of an MCP tool schema (characters) |
| `MCP_DESCRIPTION_MAX_CHARS` | no | `500` | Max length of an MCP tool description |
| `MCP_MAX_RESPONSE_BYTES` | no | `2000000` | Max size of an MCP response (bytes) |
| `MCP_SESSION_TTL_S` | no | `600` | Lifetime (seconds) of an MCP session |

## brain-assist: scheduled tasks (SPEC §20)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `SCHEDULES_ENABLED` | no | `1` | Turn scheduled tasks on (1) |
| `SCHEDULES_STORE` | no | `/data/schedules.sqlite` | SQLite file of scheduled tasks |
| `SCHEDULES_TZ` | no | (empty) | Time zone of schedules; empty = ASSIST_TZ |
| `SCHEDULES_MODEL` | no | (empty) | Model for scheduled runs; empty = BG_MODEL, then ASSIST_MODEL_DEEP |
| `SCHEDULES_MAX_STEPS` | no | `10` | Max steps per run |
| `SCHEDULES_DEFAULT_RUNTIME_S` | no | `300` | Default time limit of a run (seconds) |
| `SCHEDULES_MAX_RUNTIME_S` | no | `1800` | Maximum time limit of a run (seconds) |
| `SCHEDULES_MISFIRE_GRACE_S` | no | `3600` | A slot found later than this is recorded as missed |
| `SCHEDULES_INBOX` | no | off | `1` turns on the per-job capability class (`read` / `inbox` / `propose`) and the agent level `inbox` (SPEC §880): an `inbox` job may, unattended, create a task, write a journal note and open a ticket for an agent, nothing else |
| `SCHEDULES_INBOX_TASKS` · `SCHEDULES_INBOX_NOTES` · `SCHEDULES_INBOX_TICKETS` | no | `5` · `3` · `2` | Per-run cap of `task_add`, `journal_note` and `ticket_open` for an `inbox` job (`0` turns the tool off) |
| `SCHEDULES_INBOX_TICKETS_PER_DAY` · `SCHEDULES_INBOX_TICKETS_DEDUPE_DAYS` | no | `4` · `14` | `ticket_open`: tickets one job may open in 24 h (`0` = off), and how long an open title gets a comment instead of a new ticket |
| `SCHEDULES_INBOX_TICKET_PROJECT` | no | `AGENT_TICKET_PROJECT` | `ticket_open`: key, slug or name of the project that receives the tickets (default: the one of `ticket_report`, else `eri`) |
| `INBOX_TICKETS_STORE` | no | `<data dir>/inbox_tickets.sqlite` | `ticket_open` ledger (daily cap, duplicates): person, job, title hash, ticket key |
| `SCHEDULES_MIN_INTERVAL_S` | no | `900` | Minimum interval between runs (seconds) |
| `SCHEDULES_MAX_PER_USER` | no | `20` | Max scheduled tasks per person |
| `SCHEDULES_WORKER` | no | `1` | 0 = no scheduler loop (tests) |
| `AUTOMATIONS_LIST_ENABLED` | no | (off) | 1 = `GET /v1/automations`, the read-only list of every recurring job of a person, with where each is edited (SPEC §876) |
| `AUTOMATIONS_DELIVERY_ENABLED` | no | (off) | 1 = a scheduled task can choose where its result goes (push, chat, WhatsApp) with `delivery`; off = every task behaves as before (SPEC §876) |
| `AUTOMATIONS_MAIL_ENABLED` | no | (off) | 1 = a scheduled task can mail its result (`delivery: mail`) to recipients the person typed and confirmed, from the assistant mailbox (`MAIL_AUTOREPLY_ACCOUNT`, required), with a PDF when `CONVERT_URL` is set; needs `AUTOMATIONS_DELIVERY_ENABLED` (SPEC §899) |
| `AUTOMATIONS_MAIL_PER_JOB_DAY` | no | `3` | mails one job may send per rolling 24 h; beyond it the mail sink is skipped (SPEC §899) |
| `AUTOMATIONS_MAIL_PER_PERSON_DAY` | no | `10` | mails all of a person's jobs may send per rolling 24 h (SPEC §899) |
| `AUTOMATIONS_MAIL_RETRY_S` | no | `20` | seconds before the one retry of a failed scheduled mail (SPEC §899) |
| `ASSIST_LANG` | no | `en` | The server's default language: it, en or fr. Used for notifications, briefings, the speech-to-text hint, the title of the daily chat and the default of the system prompt. Empty = `CHAT_HISTORY_LANG`, then `en`. **An installation that was Italian before the default changed to English must set `ASSIST_LANG=it` in `brain-assist.env` before updating.** |

## brain-assist: follow-ups (SPEC §48)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `FOLLOWUPS_ENABLED` | no | `1` | Turn follow-up checks on (1) |
| `FOLLOWUPS_CLIENTS` | no | `chat,app` | Clients offered the follow_up tool |
| `FOLLOWUPS_STORE` | no | (empty) | SQLite file; empty = next to CHAT_HISTORY_STORE |
| `FOLLOWUPS_MAX_ACTIVE` | no | `5` | Max active follow-ups per person |
| `FOLLOWUPS_MIN_DELAY_S` | no | `60` | Minimum delay before a follow-up (seconds) |
| `FOLLOWUPS_MAX_DELAY_S` | no | `604800` | Maximum delay before a follow-up (seconds) |
| `FOLLOWUPS_MIN_INTERVAL_S` | no | `300` | Minimum gap between two checks of a repeat (seconds) |
| `FOLLOWUPS_MAX_RUNS` | no | `24` | Max checks of one repeat |
| `FOLLOWUPS_MAX_SPAN_S` | no | `86400` | A repeat ends this many seconds after its first check |
| `FOLLOWUPS_USER_LIMITS` | no | (empty) | JSON per-person overrides, e.g. max_active |
| `FOLLOWUPS_RUN_TIMEOUT_S` | no | `300` | Timeout of one follow-up run (seconds) |
| `FOLLOWUPS_TICK_S` | no | `5` | Loop tick (seconds) |
| `FOLLOWUPS_WORKER` | no | `1` | 0 = no loop (tests) |

## brain-assist: image generation (SPEC §711)

Off by default; see [image-generation.md](image-generation.md).

| Variable | Required | Default | What it does |
|---|---|---|---|
| `IMAGE_GEN` | no | `off` | `on` offers the `generate_image` tool (`IMAGE_MODEL` is needed too) |
| `IMAGE_MODEL` | with `IMAGE_GEN` | (empty) | LiteLLM model alias of the Images API (e.g. `local-image`) |
| `IMAGE_GEN_USERS` | no | (empty = the owner) | CSV of user ids who get the tool |
| `IMAGE_BASE_URL` / `IMAGE_API_KEY` | no | LiteLLM | another OpenAI-compatible base; LiteLLM's key is never sent to it |
| `IMAGE_GEN_PAID` | no | `0` | treat the alias as paid (confirmation + budget) even if it is not in the registry |
| `IMAGE_GEN_TIMEOUT_S` | no | `300` | wait for the backend (10-900) |
| `IMAGE_GEN_MAX_PER_HOUR` | no | `0` | images per person per hour; 0 = no limit (also editable in System → Instance) |
| `IMAGE_MODELS` / `IMAGE_MODELS_PAID` | no | empty | extra image aliases for the composer's image mode / which of them are paid. `IMAGE_MODEL`, `IMAGE_MODELS` and `IMAGE_MODELS_PAID` can also be set in System → Instance (SPEC §717); the environment wins |
| `IMAGE_GEN_MAX_BYTES` | no | `8388608` | largest accepted image |
| `IMAGE_GEN_FORMATS` | no | `png,jpeg,webp` | allowed formats, checked on the bytes |
| `IMAGE_GEN_URL_HOSTS` | no | (empty) | extra hosts a `url` answer may be fetched from (the backend's own is always allowed) |
| `IMAGE_GEN_RESPONSE_FORMAT` | no | `b64_json` | `b64_json`, `url` or `none` (sends no `response_format`) |

## brain-assist: ERI Agenda, morning brief (SPEC §35)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `AGENDA_PHONE_TTL_S` | no | `43200` | Life (seconds) of the work calendar uploaded from the phone, kept in memory |
| `AGENDA_CHEF_SLUG` | no | `chef` | Slug of the ERI Chef tool server (dinner, shopping list) |

## brain-assist: earcons, voice cues (SPEC §41)

How to build a pack with your own voice, in any language, and put it on the server: [voices.md](voices.md).

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `EARCONS_DIR` | no | `/earcons` | Directory of the voice-cue pack; unset = feature off |
| `EARCONS_USERS` | no | (empty) | Users allowed to use the pack; empty = the owner |
| `EARCONS_PREFS_STORE` | no | `/data/earcons_prefs.json` | Per-person on/off store (default off) |
| `SEARXNG_URL` | no | (empty) | Search endpoint for `web_search` and deep research. **Unset/empty = web search is off** and the web tools are not offered. `http://searxng:8080` with the `search` profile (`./install.sh --with-search`) |
| `WEB_SEARCH_FALLBACK` | no | (empty) | Comma-separated providers (`searxng`, `brave`, `tavily`, `exa`, `eri-search`) tried **in order** when the primary returns nothing or fails (unavailable, rate limited, quota). Empty = no fallback. Needs a primary: a fallback alone never turns web search on. See [Web search fallback](#web-search-fallback) |
| `ERI_SEARCH_URL` | no | (empty) | Base URL of the [ERI Search](eri-search.md) gateway (e.g. `http://eri-search:8811`). Used only when `WEB_SEARCH_PROVIDER=eri-search` (or it is named in `WEB_SEARCH_FALLBACK`); web search stays **off** otherwise, even with this set. Also the address the settings page talks to |
| `ERI_SEARCH_TOKEN` | no | (empty) | Client token of the gateway (`ers_...`), sent in a header only. Not needed when brain-assist's network is in the gateway's `allow_cidrs` |
| `ERI_SEARCH_ADMIN_TOKEN` | no | (empty) | Admin token of the gateway: opens Settings → Services → ERI Search for administrators. Empty = no such page. Never returned or logged |
| `WEB_SEARCH_CHAIN` | no | (empty) | Ordered providers, `brave,tavily,exa,searxng`: the first is the primary, the next ones are asked when it has no key, is at its cap in `WEB_SEARCH_CAPS`, failed in the last minute, returns nothing or fails. `searxng` can stand anywhere (usually last, as the unlimited last resort). When set it **replaces** `WEB_SEARCH_PROVIDER` and `WEB_SEARCH_FALLBACK` (they are ignored, with one warning); `WEB_SEARCH_FALLBACK_MONTHLY_CAP` then is the default cap of every hosted provider. Empty = the old primary + fallback behaviour, unchanged. See [Web search chain](#web-search-chain) |
| `WEB_SEARCH_CAPS` | no | (empty) | Most calls per calendar month (UTC) **per provider**, `brave:1000,tavily:900,exa:900`. Counts the primary too; `searxng` is never capped; a provider with no entry falls back to `WEB_SEARCH_FALLBACK_MONTHLY_CAP` (fallbacks only). When a provider reaches its cap it is skipped and logged once. Counts are in `GET /health/deep` (`web_search`, names and numbers only). Check your provider dashboard for what your plan allows |
| `WEB_SEARCH_CACHE_TTL_S` | no | `86400` | Seconds a search answer is reused, **default class** (24 h); `0` turns the whole cache off. The cache is shared by every person (the key holds no user, the file only a hash plus public results). Only answers with results are kept, never errors; a hit uses no provider call and no cap budget. Equivalent queries share an entry: case, accents, punctuation, spacing, common IT/EN stopwords, word order (unless the query has `from`/`to`/`vs`/`da`/`prima`...) and tracking parameters are ignored in the key only. Stored in `WEB_SEARCH_CACHE_STORE` (default: next to the counter file, `web_search_cache.json`, written atomically) |
| `WEB_SEARCH_CACHE_TTL_NEWS_S` | no | `1200` | Reuse time of weather, forecast, snow, news and "today" queries |
| `WEB_SEARCH_CACHE_TTL_VOLATILE_S` | no | `1800` | Reuse time of prices, quotes, scores, traffic and availability queries |
| `WEB_SEARCH_CACHE_TTL_EVERGREEN_S` | no | `172800` | Reuse time of how-to, reference and academic queries (48 h) |
| `WEB_SEARCH_CACHE_MAX` | no | `500` | Most entries kept (10-5000), oldest first |
| `PUBLIC_SEARCH_SUBAGENT` | no | `0` | Kill switch of `public_web_search`, the gated way to search the public web in a turn that already read private data (`web_search` stays refused there). `0`/unset: the tool is not offered and the old behaviour is unchanged. See [Web search](../install/web-search.md#public-search-after-a-private-read) |
| `PUBLIC_SEARCH_PER_TURN` | no | `3` | Most `public_web_search` calls that actually search in one turn (`0` = no limit) |
| `PUBLIC_SEARCH_PER_DAY` | no | `30` | Most such searches per person per day (UTC; `0` = no limit). Counted in `PUBLIC_SEARCH_STORE` (default `/data/public_search_daily.json`) |
| `WEB_SEARCH_FALLBACK_MONTHLY_CAP` | no | `0` | Default most calls **per fallback provider** per calendar month (UTC), for providers with no entry in `WEB_SEARCH_CAPS`; `0` = no cap. Counted in a small file, `WEB_SEARCH_FALLBACK_STORE` (default `/data/web_search_fallback.json`) |
| `FIRECRAWL_URL` | no | (empty) | Web reader for research; empty = the built-in public reader |
| `CRAWL4AI_URL` | no | (empty) | Base URL of a Crawl4AI server (e.g. `http://crawl4ai:11235`), an alternative web reader for research (SPEC §929). Empty = off |
| `CRAWL4AI_API_TOKEN` | no | (empty) | Bearer token, sent only when set. Crawl4AI 0.9+ refuses to listen without a token on its side, so set the same value on both |
| `CRAWL4AI_FILTER` | no | `raw` | Crawl4AI `/md` content filter: `raw` (full page markdown; recovered every page the pruned filter cut in our tests) or `fit` (readability-pruned, shorter, sometimes empty) |
| `WEB_READER` | no | `auto` | `auto` = every configured reader, Firecrawl first, Crawl4AI as the next link; `firecrawl` or `crawl4ai` = only that one; the other stays configured but is switched off completely (for Firecrawl that includes the `/v1/search` fallback), so you can keep `FIRECRAWL_URL` set and still run without it |
| `FIRECRAWL_API_KEY` | no | (empty) | Key of a paid scraping API, one link of the page-read chain after the self-hosted readers. Off without it. Public addresses only, metered by the daily budget below. See [ERI Search](eri-search.md#the-paid-link-and-its-daily-budget) |
| `SEARCH_FIRECRAWL_MONTHLY_CREDITS` | no | `0` | Credits of the plan per billing cycle; `0` keeps the paid link off |
| `SEARCH_FIRECRAWL_RENEWAL_DAY` | no | `25` | Day of the month the credits renew; the daily budget is the credits left divided by the days until then |
| `SEARCH_FIRECRAWL_CREDITS_PER_READ` | no | `1` | Credits counted for one read |
| `SEARCH_FIRECRAWL_API_URL` | no | the provider's public API | Endpoint of the paid scraping API |
| `READ_PAID_STORE` | no | `/data/read_paid_budget.json` | Where the credit counters are kept |
| `REDDIT_ARCHIVE` | no | `off` | Optional Reddit reader for research (SPEC §930): `arctic_shift` reads a Reddit thread from the Arctic Shift public archive instead of Reddit. Anything else = off, nothing is sent. **Read [Reddit through an archive](#reddit-through-an-archive-optional-off-by-default) first** |
| `ARCTIC_SHIFT_URL` | no | (empty = `https://arctic-shift.photon-reddit.com`) | Base URL of the archive API, only read when `REDDIT_ARCHIVE=arctic_shift`. Set it to a mirror or a self-hosted instance |
| `SEARXNG_SECRET` | no | generated by `install.sh --with-search`; set it by hand otherwise | Cookie signing key of the `searxng` container (`search` profile; internal only) |
| `SB_SEARCH_MEM_LIMIT` | no | `512m` | Memory limit of the `searxng` container |
| `SB_SEARCH_GATEWAY_MEM_LIMIT` | no | `128m` | Memory limit of the `eri-search` container (`search-gateway` profile; see [ERI Search](eri-search.md)) |
| `ERI_SEARCH_CONFIG` | no | `./install/eri-search.toml` | Path of the ERI Search configuration file mounted into the gateway |
| `SB_CALENDAR_PORT` | no | `127.0.0.1:5233` | Where the bundled CalDAV server (`calendar` profile) is published, for phones: `5233` = all interfaces. Read the reverse-proxy guide first: it is the people's calendars |
| `SB_CALENDAR_MEM_LIMIT` | no | `256m` | Memory limit of the `radicale` container |
| `KIWIX_URL` | no | (empty) | Optional local kiwix-serve (e.g. `http://kiwix:8080`) for the offline knowledge tools `cerca_wiki`/`leggi_wiki`; empty = tools not registered |
| `VALHALLA_URL` | no | (empty) | Optional local Valhalla server (e.g. `http://valhalla:8002`) for the offline routing tools `percorso`/`isocrona` (SPEC §102); empty = tools not registered. Place names are geocoded through `NOMINATIM_URL`; `"lat,lon"` stops need no geocoder |
| `GITHUB_REPO_TOOL` | no | `1` | ERI Chat's `github_repo` tool (whole-repository reads, SPEC §110). `0`/`false`/`off` = not registered (e.g. an install without internet). It uses `CODE_GITHUB_API` / `CODE_GITHUB_WEB`, the person's «Connetti GitHub» or saved forge connections; without them the unauthenticated public API |
| `MAP_TILES_URL` | no | (empty) | Optional upstream vector-tile template (Protomaps basemap, e.g. `http://pmtiles:8080/<tileset>/{z}/{x}/{y}.mvt` from `pmtiles serve`), proxied without auth at `/v1/map/tiles/{z}/{x}/{y}.mvt` for the route maps and, through an identity-free dashboard location, for the Map tab's default basemap (see [map.md](map.md)); empty = maps drawn on a plain background |
| `MAP_BASEMAP_STORE` | no | `/data/map_basemap.json` | Where the Map tab's basemap settings live (the external provider, its sealed key, each person's choice; SPEC §825). The key is encrypted with the same key as the MCP secrets (`MCP_SECRET_KEY` / `MCP_SECRET_KEY_FILE`); without one an external provider's key cannot be saved |
| `MAP_BASEMAP_PUBLIC_PREFIX` | no | `/assist` | Path under which the dashboard serves brain-assist; the rewritten MapLibre style points the browser at `<prefix>/v1/map/basemap/p/...` |
| `BG_MODEL` | no | `eri-high` | Model for background jobs (research) |
| `BG_BUDGET_S` | no | `600` | Time budget of a background job (seconds) |
| `RESEARCH_LIVE` | no | `1` | 0 = report only, no live steps in the chat |
| `RESEARCH_PRESET` | no | `deep` | deep or standard; every limit below uses preset values when not overridden (SPEC §76.6) |
| `RESEARCH_ROUNDS` | no | `3` (deep) | Up to N rounds, with gap-driven re-planning between them |
| `RESEARCH_MAX_SOURCES` | no | `30` (deep) | Sources kept (read or snippet-only) |
| `RESEARCH_READ_PER_QUERY` | no | `4` (deep) | Pages actually read per query |
| `RESEARCH_PAGE_CHARS` | no | `12000` (deep) | Characters kept per page (relevant sections, not truncation) |
| `RESEARCH_SEARCH_RESULTS` | no | `20` (deep) | Results asked of the search engine per query |
| `RESEARCH_PER_DOMAIN` | no | `2` (deep) | Sources kept from the same registrable domain |
| `RESEARCH_EXTRACT` | no | `1` (deep) | 1 = cheap-model notes on pages ≥ extract_min_chars; 0 = off |
| `RESEARCH_EXTRACT_MODEL` | no | (empty) | Model for cheap-model notes; empty = the instance default model |
| `RESEARCH_BUDGET_S` | no | `1200` (deep) | Wall-clock budget of the whole research (seconds) |
| `RESEARCH_READER_URL` | no | (empty) | Optional reader service URL template with {url}; empty = direct fetch + Firecrawl only. Privacy note: sends URLs to the reader. |
| Other `RESEARCH_*` env | no | — | Individual overrides: `RESEARCH_QUERIES_PER_ROUND`, `RESEARCH_MAX_QUERIES`, `RESEARCH_TRY_PER_QUERY`, `RESEARCH_EXTRACT_MIN_CHARS`, `RESEARCH_NOTE_CHARS`, `RESEARCH_REPORT_CHARS`, etc. (see SPEC §76.6) |

### Choosing a web reader: Firecrawl or Crawl4AI (SPEC §929)

Deep research reads pages in a chain: a plain fetch first, then a browser-grade reader
for pages that need JavaScript or block plain clients, then the optional
`RESEARCH_READER_URL`. You choose which browser-grade reader to run, or none:

| | Firecrawl | Crawl4AI |
|---|---|---|
| Configure with | `FIRECRAWL_URL` | `CRAWL4AI_URL` (+ `CRAWL4AI_API_TOKEN`) |
| Reads pages | yes (`/v1/scrape`) | yes (`/md`, readability-pruned markdown) |
| Search fallback | yes (`/v1/search`, after SearXNG) | **no**: it has no search endpoint, so that fallback stays Firecrawl-only |
| Footprint | several containers (API, workers, queue, browser) | one container with a bundled browser |

Neither is required: with both empty, research still works with the plain fetch.
Crawl4AI cannot search, so deep research still needs a search provider (SearXNG,
Brave, Tavily, Exa) or Firecrawl for the search side. With `WEB_READER=auto` and both
readers configured, Firecrawl is tried first and Crawl4AI is the fallback. Run the
reader on an internal network only; ERI blocks private destinations before calling it,
but the reader itself has no business being reachable from the internet.

A minimal Crawl4AI service (add it to your own compose file; no published ports):

```yaml
  crawl4ai:
    image: unclecode/crawl4ai:0.9.6   # exact tag, never `latest`; written against the 0.9.x API
    restart: unless-stopped
    environment:
      CRAWL4AI_API_TOKEN: ${CRAWL4AI_API_TOKEN:?set a long random token}
    shm_size: 1g              # Chromium needs more than Docker's 64 MB default
    mem_limit: 2g             # always set a limit: long-running browsers can leak memory
    healthcheck:
      test: ["CMD", "curl", "-fsS", "http://localhost:11235/health"]
      interval: 30s
      timeout: 5s
      retries: 3
    networks: [default]       # internal only: no `ports:` entry
```

Keep the service **internal-only** and on a pinned, current 0.9.x tag: older releases
had serious advisories (unauthenticated API, remote code execution, a hardcoded JWT
secret in 0.8.7), and 0.9.0 made the API authenticated by default (`Authorization:
Bearer`, required on every call except `GET /health`; without `CRAWL4AI_API_TOKEN` it
listens on loopback only, which other containers cannot reach). Do not copy request
examples from pre-0.9 guides. Its own SSRF check refuses private targets unless
`CRAWL4AI_ALLOW_INTERNAL_URLS` is set: leave it unset.

ERI does not bundle Crawl4AI: you run it yourself. If you expose it publicly, follow the
attribution terms of its licence (Apache-2.0 plus an attribution clause).

Then, in `brain-assist.env`: `CRAWL4AI_URL=http://crawl4ai:11235` and the same
`CRAWL4AI_API_TOKEN`.

## Reddit through an archive (optional, off by default)

Reddit blocks the page readers research can use (plain fetch, Firecrawl, Crawl4AI), so by default a Reddit thread comes back unread. If you
want those threads anyway, ERI can read them from **Arctic Shift**, a public archive of Reddit data (SPEC §930). It is not enabled by
any install profile; you opt in with one line in `brain-assist.env`:

```
REDDIT_ARCHIVE=arctic_shift
# ARCTIC_SHIFT_URL=https://your-mirror.example   # optional: a mirror or a self-hosted instance
```

Before you do, know what it means:

- **Privacy.** For every Reddit thread the assistant reads, the **post id** is sent to a third-party service run by someone else, from
  your server's address. Nothing is sent while the add-on is off. Do not enable it if that is not acceptable for what you research.
- **Unofficial.** It is not Reddit. The archive gives no uptime or performance guarantee, may rate-limit you, change or disappear. The text
  ERI returns is labelled as an archive snapshot with its capture date: scores may be stale and recent comments missing.
- **Legal standing.** Such archives redistribute Reddit content outside Reddit's own terms, and the legal position is not settled. This is
  your decision and your responsibility; ERI does not make it for you.
- **What it does not do.** It never contacts Reddit, uses no Reddit login, API key or cookie, and does not try to get around Reddit's blocks.
  If the archive fails for any reason, the normal readers are tried exactly as before.
- **Politeness.** At most two requests at a time, a descriptive `User-Agent` without personal data, a single retry. For heavy use, run your
  own mirror or use the archive's data dumps rather than its public API.

## Agent memory (retired: agentmemory and its gateway are gone, SPEC §810)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `AGENTMEMORY_GATEWAY_SECRET` | no | (empty) | Shared by dashboard and gateway; empty = the AgentMem tab gets 403 |
| `AGENTMEMORY_SECRET` | no | (empty) | agentmemory's own bearer, held only by the gateway |
| `SB_AGENTMEM_BIND` | no | `100.x.y.z` | Address the gateway listens on (default loopback) |
| `SB_AGENTMEM_PORT` | no | `3110` | Gateway port |

## eri-coding-mcp: offline programming docs (optional, SPEC §103)

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `KIWIX_URL` | no | (empty) | Optional local kiwix-serve (e.g. `http://kiwix:8080`) for `search_offline_docs` / `read_offline_doc` (Stack Exchange programming sites, Arch Wiki, DevDocs) and ERI Code's `docs_search` / `docs_read`; empty = tools not registered. Set it in the `environment` of the `eri-mcp` service (e.g. a compose overlay): that service does not read `.env` wholesale |
| `DOCS_INDEX_URL` | no | (empty) | The local docs index service (SPEC §781, e.g. `http://docs-index:8780`). When set, the Coding MCP (in `eri-mcp`) registers `docs_search` / `docs_open` / `docs_sources` (and keeps `search_offline_docs` / `read_offline_doc` as deprecated aliases of them); `KIWIX_URL` then only serves old Kiwix paths. Budget per turn: 4 searches, 3 opens, ~4k tokens; 60 calls per session |
| `DOCS_INDEX_TOKEN` | no | (empty) | Bearer token the docs-index service requires (`DOCS_INDEX_TOKEN` there too); empty = no token (private network only) |

### docs-index service and nightly build (SPEC §781, optional, off unless you deploy it)

Compose overlay: `docs-index/deploy/docker-compose.docs.yml`. Index files live in a folder on fast local storage, never on a FUSE share.

| Variable | Default | What it does |
|---|---|---|
| `DOCS_INDEX_DIR` | `/index` | Folder with the shards (`*.sqlite`, `*.vec`, `*.scale`, `*.manifest.json`, `manifest.json`) |
| `EMBED_BASE_URL` / `EMBED_MODEL` / `EMBED_API_KEY` | (empty) | OpenAI-compatible embeddings endpoint (bge-m3, 1024 dim). Empty = keyword-only search. The shard's manifest records the embedder: a different one disables the dense leg for that shard |
| `RERANK_URL` / `RERANK_MODEL` | (empty) / `local-rerank` | Optional cross-encoder (Infinity `/rerank`); any failure silently keeps the fused order |
| `DOCS_ZIM_DIR`, `DOCS_SRC_DIR` | (build only) | Folder with the Kiwix ZIM files, and with the downloaded source trees (`tldr.zip`, doc repositories) |
| `DOCS_XCODE_DIR` (build only, macOS) | (empty) | Folder with Xcode's DocC render JSON (a `.doccarchive`, or a folder holding some). Builds the **local-only** shard `swiftui-xcode` on the machine that has Xcode: Apple's documentation is proprietary, so every unit is `copy: no`, the manifest says `local_only`, and the server side never lists, serves, syncs or exports it. Run `python -m docs_index.build --shards swiftui-xcode --xcode-dir <folder> --out ~/.eri/docs` on the Mac |
| `DOCS_SO_POSTS`, `DOCS_SO_USERS`, `DOCS_SO_STAGING` (build only) | (empty) | The Stack Exchange dump `Posts` and `Users` files (`.7z` needs the 7-zip CLI, `.gz` or plain XML also work) and a staging folder on a local fast disk (a few GB, never a FUSE share): builds the `so` shard from the dump instead of the ZIM. Options: `--so-tier full|hot`, `--so-langs python,kotlin,...` |
| `--max-gpu-minutes`, `--load-max`, `--gpu-min-free-mib` (build only) | none / 40 / 2048 | The build stops cleanly (exit 75, resume next time) when it has used that much embedding time in this run, when the 1-minute load average is above the limit, or when GPU 0 has less free memory than that |

Build: `python -m docs_index.build --out <index dir> --zim-dir <zims> --src-dir <sources> --shards devdocs,so --embed-url <url> --rate 90 --window-end 06:30`. It checkpoints every 2000 units and resumes where it stopped (exit 75 = stopped early, run again), re-embeds only units whose hash changed, and swaps the new shard in atomically keeping the old one as `.prev`. `docs-index/deploy/build-night.sh` is the cron wrapper (not installed by anything). The build host also needs `python-libzim` (GPL-3.0-or-later, so it is not in `docs-index/requirements.txt` nor in any image) to read the Kiwix archives of documentation.

## Install-specific hosts, names and paths

| Variable | Required? | Default / example | What it does |
|---|---|---|---|
| `NTFY_PUBLIC_BASE` | no | `https://ntfy.example.com` | UnifiedPush/ntfy server the phone apps register with; empty = push off |
| `PUSH_ALLOWED_PREFIXES` | no | (empty) | Allowed push endpoint prefixes; empty = NTFY_PUBLIC_BASE |
| `NOTIFY_APPROVALS_APP` / `NOTIFY_OWNERSHIP` / `NOTIFY_LOCKSCREEN` | no | `chat` / `table` / `generic` | Which app owns approvals (`chat` or `brain`); `legacy` restores the pre-§769 routing by deep link; `full` shows the full text on the Android lock screen (default: generic until unlocked). SPEC §769, [notifications.md](notifications.md) |
| `NOTIFY_DIGEST` / `NOTIFY_TZ` / `NOTIFY_DEDUPE_S` / `NOTIFY_DEDUPE_KEY_S` | no | `1` / `TZ`, else `UTC` / `120` / `21600` | Digest of non-urgent automatic notes (2 a day, quiet 22:00–07:00), its time zone, and the dedup windows. SPEC §775, [notifications.md](notifications.md) |
| `WEBPUSH_ENABLED` | no | `0` | Web Push for the web chat (browsers, iPhone/iPad PWA, Mac): off unless `1` (SPEC §434) |
| `WEBPUSH_VAPID_PRIVATE_KEY_FILE` / `WEBPUSH_VAPID_PRIVATE_KEY` | with Web Push | (empty) | VAPID private key (file preferred, mounted read-only into `brain-assist`); generate with `python3 brain-assist/scripts/webpush_vapid.py --out <dir>`. Never commit it |
| `WEBPUSH_VAPID_PUBLIC_KEY` | no | derived | Public half; if set it must match the private key |
| `WEBPUSH_SUBJECT` | with Web Push | (empty) | `mailto:` or `https://` contact for the browser vendors' push services |
| `WEBPUSH_ALLOWED_HOSTS` | no | (empty) | Extra push-service hosts allowed besides FCM, Mozilla, Apple and Windows (comma-separated; `.suffix` allowed) |
| `WEBPUSH_STORE` / `WEBPUSH_TTL_S` / `WEBPUSH_MAX_PER_USER` / `WEBPUSH_MAX_AGE_DAYS` | no | `/data/webpush.json` / `86400` / `10` / `90` | Subscription file, delivery TTL, subscriptions per person, days without refresh before one is dropped |
| `APNS_KEY_FILE` / `APNS_KEY_ID` / `APNS_TEAM_ID` | with iOS push | (empty) | Apple push (APNs) for the iPhone apps, off unless all three are set (SPEC §460). The `.p8` key only as a file (mode 600, mounted read-only); never in the repository. See [apns-setup.md](apns-setup.md) |
| `APNS_TOPIC_PREFIX` | no | `io.github.enricof64.eri.` | Bundle ids the server accepts for registration; change only if you changed the apps' bundle ids |
| `APNS_STORE` / `APNS_TTL_S` / `APNS_MAX_PER_USER` / `APNS_MAX_AGE_DAYS` | no | `/data/apns.db` / `86400` / `10` / `180` | Device-token database, delivery TTL, devices per person, days without refresh before one is dropped |
| `MAIL_AUTOREPLY_ACCOUNT` | no | `assistant` | Himalaya account name of the assistant's own mailbox; empty = none |
| `MAIL_AUTOREPLY_ALIASES` | no | (none) | Comma-separated extra addresses of the assistant's mailbox (server-side aliases of the same inbox, not himalaya accounts), for example `assistant-2@example.org`. A reply goes out FROM the address the person wrote to (Delivered-To, X-Original-To, To, Cc) when it is the primary or a listed alias, otherwise from the primary; mail from any of them is never answered (loop guard). Limits and cooldowns count per sender, not per address. The mail server must let the primary login send as the alias |
| `BRAIN_DISPLAY_NAME` | no | `ERI Brain` | Name the install presents itself with (OpenAPI, /v1/about) |
| `ERI_SOURCE_URL` | no | `https://github.com/enricof64/eri` | Where this install offers its corresponding source (a courtesy link under MPL-2.0): `/v1/about` of eri-brain-api and the RAG API. Set it to your fork if you modify ERI |
| `MCP_SERVER_NAME` | no | `second-brain` | MCP server name that clients prefix tool names with (on the coding MCP: default `eri-coding`) |
| `CODING_DISPLAY_NAME` | no | `ERI Coding` | Name the coding MCP presents itself with (OAuth metadata) |
| `RAG_API_URL` | no | `http://eri-rag-api:8771` | Where eri-brain-api, eri-mcp, eri-brain-ingest and brain-assist reach the RAG service |
| `RAG_UPSTREAM` | no | `http://eri-rag-api:8771` | The same, for the dashboard's nginx (`/rag/`) |
| `OPS_RAG_CONTAINER` | no | `eri-rag-api` | brain-assist: container name of the RAG service for the ops tools (status, logs, restart) |
| `OPS_CONTAINERS`, `OPS_LOG_KEYS`, `OPS_SCRIPT_KEYS`, `OPS_HEALTH_KEYS` | no | empty | brain-assist, `stato_server` (read-only ops): comma lists copied from the host broker's whitelists (containers, log keys, readable scripts, health keys). Empty = the tool accepts none of that kind and says so |
| `OPS_STOPPED_BY_DESIGN` | no | empty | brain-assist: containers that are stopped on purpose; a result naming one carries a note so the stop is not reported as a fault |
| `OPS_RESTARTABLE`, `OPS_MODELS` | no | empty | brain-assist, `azione_server`: containers the owner may approve a restart of, and llama-swap models they may approve loading/unloading. Empty = no restart / model verb is accepted (a compose project is still a free name the broker checks) |
| `BRAIN_AGENT_USER` | no | `assistant` | eri-brain-api: id of the agent scope created on a new install; brain-assist: agent ids hidden from the app's personal views (comma-separated) |
| `MAIL_AUTOREPLY_<X>` | no | see SPEC §9 | Auto-reply job (`mail-autoreply`); an unset variable falls back to its historical name `MAIL_JARVIS_<X>` |
| `LLM_MODEL` (host scripts) | yes, for them | (none) | Model of the host-cron scripts in `scripts/` (consolidation, digest, hygiene…); set it in the environment or in the host file, see [host-scripts.md](host-scripts.md) |
| `SB_HOST_ENV` | no | `/boot/config/second-brain-host.env` | Host configuration file read by the host-cron scripts (paths, container and model names, owner, mail prefix, backups); template `second-brain-host.env.example`, see [host-scripts.md](host-scripts.md) | <!-- privacy-guard: allow -->
| `SB_MAIL_PREFIX` | no | `ERI` | Subject prefix of the notifications of the host-cron scripts |
| `CRON_METRICS_JOB` | no | `cron_eri` | Pushgateway job the host-cron scripts push their exit code to |
| `HYGIENE_ARCHIVE` | no | (empty) | Host script `memory-hygiene.py`: `1` lets the monthly decay pass really soft-archive obsolete memories (tag `archived`, never deleted, undo at `POST /v1/memories/<id>/unarchive`); unset = it only reports. `MAX_ARCHIVE` (10) caps a run, `ARCHIVE_MONTHS` (6) is the age floor (SPEC §244) |
| `FULL_MAX_SUPERSEDED` | no | `200` | Host script `full-consolidation.py`: cap on rows marked superseded per weekly run; when hit it stops cleanly and reports «cap reached, N pending» (SPEC §244) |
| `CONSOLIDATE_EMPTY_ALARM_DAYS` / `CONSOLIDATE_STATE_FILE` | no | `7` / `scripts/.consolidate-empty.json` | Host script `consolidate.py`: it exits 1 and notifies when the nightly input was empty for more than this many consecutive days (SPEC §244) |
| `GRAPHIFY_IMAGE` / `GRAPHIFY_IMAGE_CONTAINERS` | no | (empty) / `eri-mcp-coding eri-mcp eri-coding-mcp` | Image `update-graphs.sh` runs graphify in: the exact image, or else the image of the first running container listed; no image = the job fails |
| `SIYUAN_DEFAULT_NOTEBOOK` | no | (empty) | SiYuan notebook (by name) for notes written without one; empty = HTTP 422 |
| `BRAIN_INSTALL_DIR` | no | `/srv/second-brain` | Install directory shown in Sistema, Automazioni |
| `BRAIN_COMPOSE_DIR` | no | `/srv/second-brain` | Compose directory shown in Sistema, Automazioni |
| `BRAIN_MARKDOWN_DIR` | no | (empty) | Markdown mirror directory; default is <BRAIN_INSTALL_DIR>/markdown/ |

## finance-agent: your own tax profile

The packaged «ERI Finance» preset (`integrations/portfolio-tracker/agent/eri-finance.json`) is
generic: it asks for, or looks up, the user's country of tax residence and the
wrappers they use, and never assumes one country's rules. To ship your own
profile without putting it in the repository, keep a local copy of the preset
outside it and point the services at it:

| Where | Variable | What it does |
|---|---|---|
| brain-assist | `AGENT_PRESETS_DIR` | `:`-separated preset folders, first match wins: e.g. `/app/presets-local:/app/presets`, with your `eri-finance.json` mounted read-only in `/app/presets-local` |
| `integrations/portfolio-tracker/scripts/register.py` | `FINANCE_AGENT_FILE` | Path of the preset the script registers (default: the generic one) |
| finance-agent | `FINANCE_FIRE_NOTE` | Note appended to `simula_fire` (default: generic, about public pension and taxation where you live) |
| finance-agent | `FINANCE_REBALANCE_NOTE` | Note appended to `simula_ribilanciamento` (default: generic, about taxes and wrappers) |

An agent already installed from the preset keeps the instructions it was
installed with: these variables only change what is offered or registered next.
Bank categories (`finance_agent/data/categorie.json`) are generic; personal
rules go in `FINANCE_CATEGORIES_FILE`.

## finance-agent: Wealthfolio's native MCP server (SPEC §878)

Optional. Wealthfolio 3.13+ has its own MCP server; ERI Finance can use it for the generic reads. Full guide:
[`integrations/portfolio-tracker/docs/NATIVE_MCP.md`](../../integrations/portfolio-tracker/docs/NATIVE_MCP.md). Nothing here is
on by default: without the connector the agent works exactly as before.

| Where | Variable | What it does |
|---|---|---|
| Wealthfolio | `WF_MCP_ENABLED`, `WF_MCP_AUDIT_ENABLED`, `WF_MCP_ALLOWED_HOSTS` | turn the endpoint and its audit log on; list the `Host` names clients use (`wealthfolio:8088`). Needs `WF_AUTH_PASSWORD_HASH` unless it listens on loopback |
| `integrations/portfolio-tracker/scripts/mcp_token.py` | `WF_URL`, `WF_PASSWORD_FILE` (or `WF_PASSWORD`) | Wealthfolio's address and password: the helper makes, narrows and revokes access tokens (`read`, `advisor`, `bookkeeper`) and writes the token to a 0600 file |
| `integrations/portfolio-tracker/scripts/register.py` | `WF_MCP_URL`, `WF_MCP_TOKEN_FILE` (or `WF_MCP_TOKEN`) | base URL as brain-assist sees it and the token file: also registers the agent-only tool server `wealthfolio` (`<base>/mcp`) |
| `integrations/portfolio-tracker/scripts/mcp_conformance.py` | `WF_MCP_URL` (the full `/mcp` URL), `WF_MCP_TOKEN_FILE`, `WF_MCP_HOST` | read-only check of the server's tool list against the verified catalogue (never calls a tool); `WF_MCP_HOST` overrides the `Host` header |
| brain-assist | `MCP_ALLOWED_HOSTS` or `MCP_ALLOWED_NETWORKS`, `MCP_SECRET_KEY(_FILE)`, `OPS_APPROVER_TOKENS` | let it reach Wealthfolio, store the token encrypted, and offer the write tools (each one asks for approval on the phone) |

## finance-agent: market data

The market and advisory tools of ERI Finance (prices, ETF profiles, rates, inflation, risk,
stress tests, goal probability) read public providers. Everything is keyless except
where noted; see [finance-market-data.md](finance-market-data.md) for providers, keys,
network and privacy.

| Variable | Required | Default | What it does |
|---|---|---|---|
| `FINANCE_MARKET_ENABLED` | no | `1` | `0` switches every market provider off (the tools answer «not configured») |
| `FINANCE_MARKET_CACHE` | no | `/tmp/finance-market-cache.sqlite` | Cache file (kept in memory when not writable); mount a volume to keep it across restarts |
| `FINANCE_BASE_CURRENCY` | no | `EUR` | Currency prices are converted to for risk, stress and benchmark tools |
| `FINANCE_DEFAULT_BENCHMARK` | no | `IWDA.AS` | Yahoo ticker used as benchmark when the model names none |
| `FINANCE_JUSTETF` | no | `1` | `0` disables the justETF page reader (TER, holdings of ETFs) |
| `FINANCE_FRED_KEY` / `_FILE` | no | (empty) | FRED API key (US rates, CPI, unemployment, spreads) |
| `FINANCE_FINNHUB_KEY` / `_FILE` | no | (empty) | Finnhub key (company news, earnings calendar) |
| `FINANCE_SEC_USER_AGENT` / `_FILE` | no | (empty) | `Name contact@email` identifying you to the SEC (required by EDGAR) |
| `FINANCE_MARKET_BACKOFF` | no | `0.6` | Base seconds of the retry back-off |

### Web search chain

An API-first chain with a budget per provider, and your own SearXNG as the last resort that never runs out:

```
WEB_SEARCH_CHAIN=brave,tavily,exa,searxng
BRAVE_API_KEY=...    # keys from your providers' dashboards
TAVILY_API_KEY=...
EXA_API_KEY=...
SEARXNG_URL=http://searxng:8080
WEB_SEARCH_CAPS=brave:1000,tavily:900,exa:900   # calls per calendar month (UTC), counted per provider
```

Each cap is a number of calls, not credits: check your provider dashboard for what your plan allows and set the cap a little
below it. Providers are tried in order and skipped, without a call, when they have no key, are at their cap, or failed in the last
minute; a result ends the walk, an empty answer or a failure moves on to the next one. One user turn spends at most three calls beyond
the first. Equivalent searches inside their reuse time (`WEB_SEARCH_CACHE_TTL_*`) are answered from the cache and cost nothing. If nobody answers, the
assistant is told which providers were skipped and why (budget reached, no key, failed), by name only. Usage per provider and
the cache hit rate are in `GET /health/deep` under `web_search`.

**Privacy.** Every hosted provider in the chain can receive the clipped search query and nothing else; keep a provider out of the
chain to keep queries away from it.

### Web search fallback

Example: SearXNG as the primary, Tavily as the safety net:

```
SEARXNG_URL=http://searxng:8080
WEB_SEARCH_FALLBACK=tavily,exa   # tried in this order
TAVILY_API_KEY=...            # from your provider's dashboard
EXA_API_KEY=...
WEB_SEARCH_FALLBACK_MONTHLY_CAP=500   # each of the two gets its own 500
```

The fallback is tried only when the primary answers with no results or fails with a retryable error. It covers both the
`web_search` tool and deep research. Unknown names, the primary itself and providers without their key are ignored (one
warning in the log). A fallback that failed is not asked again for 60 seconds, and one user turn spends at most three fallback
calls. The cap is counted separately for each fallback: with Tavily at its cap, Exa is still tried (logged once per provider and month).
Hosted tiers are limited and change: check your provider dashboard and set the cap below your quota. Use `WEB_SEARCH_CAPS=tavily:900,exa:900` to give each provider its own cap and to count the primary as well.

**Privacy.** A hosted fallback receives the search query (and nothing else: no history, no memory, no URL). Queries leave your
server only when the primary returned nothing and a fallback is configured. Leave `WEB_SEARCH_FALLBACK` empty to keep every
query on your own SearXNG.

## PIM service: separate secret for the administrative routes

`eri-pim` verifies the signed actor of every internal call with `ERI_PIM_ACTOR_SECRET` (or `_FILE`), a value the Brain API and
the assistant's task client also hold. The administrative routes (`/v1/pim/admin/*` and `/v1/pim/export.zip`: erase a scope,
forget a person, export a scope or the whole mirror) can destroy or read everything, so they can be given their own secret:

| Variable | Default | Meaning |
|----------|---------|---------|
| `ERI_PIM_ADMIN_SECRET` (or `_FILE`) | unset | On `eri-pim`: the secret (at least 32 bytes, different from `ERI_PIM_ACTOR_SECRET`) that an administrative call must be signed with. When set, an administrative call signed with the ordinary secret is refused and the ordinary routes refuse the admin secret. |
| `ERI_PIM_ADMIN_SECRET` (or `_FILE`) | unset | On the caller that runs erase, forget and export (the Brain API's orchestrator): the same value, used to sign only those calls. Do NOT give it to the assistant's task client. |

Unset, the administrative routes keep verifying with the ordinary secret and `eri-pim` logs a warning at startup. Rollout order:
deploy the new `eri-pim` first (behaviour unchanged), then give the orchestrator its signing secret, then set the value on
`eri-pim`; unsetting it on `eri-pim` is the rollback.

The trash purge calls `forget-person` with `only_if_trashed_days` (the retention in days): the service then deletes the person only
if they are still in the trash for at least that long when the delete runs, and answers `skipped: true` otherwise.
