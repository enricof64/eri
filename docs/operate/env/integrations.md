[Index](README.md)

# Integrations: finance, health, chef, capture and bridges

This page covers the optional services that sit next to brain-assist: the finance, health and chef tool servers (compose profiles `finance`, `health` and `chef` in `docker-compose.yml`), the coding-session capture CLI, the WhatsApp bridge, the NOOP bridge, the Matrix login proxy (`docker-compose.matrix.yml`), the contacts sync (`docker-compose.contacts.yml`) and the browser agent (profile `browser`). Secrets go in the env file the service reads (for the three agents `finance-agent.env`, `health-agent.env` and `chef-agent.env`, or the path set by `FINANCE_AGENT_ENV`, `HEALTH_AGENT_ENV` and `CHEF_AGENT_ENV`) or in a secret file mounted read-only; never commit them. See also [`.env.example`](../../../.env.example) and [hardening](../hardening.md).

## Finance agent (Wealthfolio)

`finance-agent` is an OpenAPI tool server for the "ERI Finance" agent. brain-assist calls it by name on the internal network and sends a signed identity header; the service verifies it with the broker keys.

| Variable | Default | What it does |
|---|---|---|
| `FINANCE_API_KEY` | unset: no bearer check | Service key. When set, every request must carry `Authorization: Bearer <key>`. Read from `FINANCE_API_KEY_FILE` when that is set (the compose file mounts `/run/secrets/finance/api_key`). If the file is set but unreadable the key is treated as empty and the check is skipped, so keep the mount in place. The registration script sends the same key as the tool server's auth header. |
| `FINANCE_ASSETS_PAPERLESS_AMOUNT_FIELD` | `amount` | Name of the document-store custom field read as the amount of an asset document (only when `FINANCE_ASSETS_PAPERLESS_URL` is set). |
| `FINANCE_ASSETS_PAPERLESS_DUE_FIELD` | `due_date` | Name of the custom field read as a document's due date. |
| `FINANCE_EB_BASE_URL` | the provider's public API | Base URL of the open-banking provider; change it only to point the service at a test double. |
| `FINANCE_PG_DSN` | unset | DSN (a URL) of the read-only role on the legacy bank-feed table; `FINANCE_PG_DSN_FILE` is the usual way and wins when both are set. Unset = the wrapper's bank feed is unavailable. |
| `FINANCE_PG_MAX_CONNS` | 3 | Most Postgres connections the finance service holds at once to one database (1 to 20). The stores open one connection per query and the login roles are limited to 5, so a screen that fires many reads at once would otherwise be refused (`too many connections for role`) and show empty sections; extra callers wait for a free slot. |
| `FINANCE_ENGINE_URL` | empty: no engine | On finance-agent: the numeric engine sidecar, `http://127.0.0.1:8802` (a non-local URL is ignored). Empty = the cash forecast has no bands (`bands: false`) and the tax estimate says it is unavailable. See [finance-engine](../finance-engine.md). |
| `FINANCE_ENGINE_LISTEN` | `127.0.0.1:8802` | On the `finance-engine` sidecar: the address it listens on. Only loopback is accepted; anything else makes it refuse to start. |
| `SB_FINANCE_ENGINE_MEM_LIMIT` | `1g` | Memory limit of the `finance-engine` sidecar container. |
| `FINANCE_ENGINE_THREADS` | `4` | Sidecar: worker threads of one run. |
| `FINANCE_ENGINE_CONCURRENCY` | `2` | Sidecar: runs at the same time; a third gets 429. |
| `FINANCE_ENGINE_TIMEOUT_SECS` | `20` | Sidecar: the longest a run may take. |
| `FINANCE_URL` | required by the registration script | Base URL of finance-agent as brain-assist sees it, for example `http://finance-agent:8000`. Read only by `integrations/portfolio-tracker/scripts/register.py`, not by the service. Add exactly the same URL to `MCP_BROKER_TRUSTED` in brain-assist. |
| `FINANCE_BROKER_JWKS` | `http://brain-assist:8000/v1/broker/jwks` (compose) \| unset in the code | Where the service gets the public keys that verify the signed identity: a URL, or an inline JSON key set (a value starting with `{`). Unset: every request is refused with 503 unless `FINANCE_ALLOW_UNSIGNED_IDENTITY` is true. |
| `FINANCE_BROKER_AUDIENCE` | `http://finance-agent:8000` | Audience the identity token must name. Comma-separated list accepted. Change it only if the service is reached under another internal URL. |
| `WEALTHFOLIO_ALLOWED_URLS` | empty (compose passes `FINANCE_WEALTHFOLIO_ALLOWED_URLS`) | Extra Wealthfolio base URLs, comma-separated, that a person's connector may point to. `WEALTHFOLIO_URL` is always allowed. A connector URL outside the list is refused with 400, so a connector cannot turn the service into a proxy to arbitrary hosts. |
| `FINANCE_ASSETS_PAPERLESS_TOKEN_FILE` | unset: Paperless references off | Path of a host file holding a Paperless API token. The Paperless reader is enabled only when this and `FINANCE_ASSETS_PAPERLESS_URL` are both set and the file is readable; it reads document metadata only, never the files. |
| `FINANCE_TODAY` | unset: today in the `TZ` zone | Fixed date (`YYYY-MM-DD`) the service uses as "today". For tests and reproducible demos only. |
| `FINANCE_PRICE_ALPHAVANTAGE_MAX_CALLS_DAY` | 20 | Daily call cap for the Alpha Vantage price provider. Non-negative integer; invalid or empty values are ignored. |
| `FINANCE_PRICE_CUSTOM_MAX_CALLS_DAY` | 50 | Daily call cap for custom price providers (all `custom_*` providers share it). |
| `FINANCE_PRICE_FINNHUB_MAX_CALLS_DAY` | 300 | Daily call cap for the Finnhub provider. |
| `FINANCE_PRICE_MARKETDATA_MAX_CALLS_DAY` | 80 | Daily call cap for the MarketData provider. |
| `FINANCE_PRICE_METALPRICE_MAX_CALLS_DAY` | 3 | Daily call cap for the metal price provider (it also has a built-in monthly cap of 60). |
| `FINANCE_PRICE_USTREASURY_MAX_CALLS_DAY` | 10 | Daily call cap for the US Treasury provider. |
| `FINANCE_PRICE_YAHOO_MAX_CALLS_DAY` | 300 | Daily call cap for the Yahoo provider. |
| `FINANCE_CASHFLOW_AGENT_ENABLED` | unset: off | Read by brain-assist, not by the finance service. Turns on the agent's cash-flow surface (`finance_cashflow_write`: reserves, earmarks, expected payments, recurring items, a goal contribution and the snooze of an alert, always as an approval card; plus the read tools and the Allocation card ops). The service still needs the plan flags and the person's own cash-flow switch. See `docs/dev/eri-finance-cashflow.md` 19.8 |

The per-provider caps keep free tiers from being burnt by a loop. Without an override the cap is the smaller of the provider's own default (the numbers above) and `FINANCE_PORTFOLIO_MAX_CALLS_PER_PROVIDER_DAY` (default 300). The service refuses to call a provider at all if its call ledger cannot be read or written. See [finance market data](../finance-market-data.md).

## Health agent (Open Wearables)

`health-agent` is the tool server of the "ERI Health" agent. It stores labs, medicines and the health card encrypted at rest and reads wearable data from Open Wearables.

| Variable | Default | What it does |
|---|---|---|
| `HEALTH_API_KEY` | unset: no bearer check | Service key, checked as `Authorization: Bearer <key>`. `HEALTH_API_KEY_FILE` takes precedence (compose mounts `/run/secrets/health/api_key`); an unreadable file means an empty key and no check. The registration script sends it as the tool server's auth header. |
| `HEALTH_MASTER_KEY` | unset: the store refuses to read or write | Master key that encrypts the health data. At least 32 bytes: URL-safe base64 of 32 random bytes, or a raw string of 32 or more characters. `HEALTH_MASTER_KEY_FILE` takes precedence (compose mounts `/run/secrets/health/master_key`). Losing it makes the stored data unreadable: back it up apart from the data. |
| `HEALTH_EMBED_KEY` | empty | Bearer key sent to the embeddings endpoint of the optional knowledge-manual search. Used only when `HEALTH_EMBED_URL` and `HEALTH_EMBED_MODEL` are both set (compose passes both). Plain variable only, no `_FILE` form. |
| `HEALTH_NOOP_MAP` | unset: use `HEALTH_NOOP_ROOT` | JSON object mapping a Brain user to a NOOP database, for example `{"alice": "/noop/alice/noop_sync.sqlite3"}`. When set it replaces the folder convention completely; a user not in the map has no NOOP data. Operator setting on purpose: a per-person setting would let anyone point at another person's file. |
| `HEALTH_NOOP_ROOT` | `/noop` | Folder holding one sub-folder per Brain user, each with `noop_sync.sqlite3`; the folder name is the user. Compose sets it to `/noop` and mounts `HEALTH_NOOP_DIR` there. The database is opened read-only. |
| `HEALTH_AGENT_FILE` | unset: `integrations/open-wearables/agent/eri-health.json` | Path of a local copy of the agent preset for the registration script, kept outside the repository (for example with the household's own context). |
| `HEALTH_TODAY` | unset: today in the `TZ` zone | Fixed date (`YYYY-MM-DD`) used as "today". Tests and reproducible demos only. |

Health data is sensitive: keep `HEALTH_MASTER_KEY` in a secret file mounted read-only (`HEALTH_SECRETS_DIR` in compose), never in a committed file. Identity verification uses the `HEALTH_BROKER_JWKS` and `HEALTH_BROKER_AUDIENCE` settings that compose passes to the service. See the [Open Wearables integration notes](../../../integrations/open-wearables/README.md).

## Chef agent (Mealie)

`chef-agent` is the tool server of the "ERI Chef" agent on top of Mealie. It no longer holds a Mealie token: each person links their own account in brain-assist.

| Variable | Default | What it does |
|---|---|---|
| `CHEF_EMBED_URL` | unset: no embeddings | Base URL of an OpenAI-compatible embeddings API for the optional cooking-manual search (`/embeddings` is appended when missing). Both this and `CHEF_EMBED_MODEL` must be set, otherwise the manual is searched by keywords only. |
| `CHEF_EMBED_MODEL` | unset: no embeddings | Embeddings model name sent to that endpoint. |
| `CHEF_EMBED_KEY` | empty | Bearer key for that endpoint. Plain variable only; put it in `chef-agent.env`, not in a committed file. |
| `CHEF_VIDEO_PER_USER_HOUR` | 12 | Videos one person may have read per hour (1 to 1000). Over the limit the call returns a clear 429. |
| `CHEF_VIDEO_PER_USER_DAY` | 40 | Videos one person may have read per day (1 to 10000). Same 429 behaviour. |
| `CHEF_YTDLP` | unset: `python -m yt_dlp` from the image | Path of an alternative yt-dlp binary used to fetch recipe videos. |
| `CHEF_FFMPEG` | unset: the system `ffmpeg`, then the static binary bundled in the image | Path of the ffmpeg used to extract a few frames from a video. Without any ffmpeg only the frame reading is skipped. |
| `CHEF_AGENT_FILE` | unset: `integrations/mealie/agent/eri-chef.json` | Path of a local copy of the agent preset for the registration script, for an operator's own household or country context kept outside the repository. |

The video limits are per person and apply before the global concurrency cap, so one person cannot hold the queue. The per-person concurrency (one video at a time) is fixed by default in the code.

## Registration scripts

The scripts `integrations/*/scripts/register.py` create the tool server and the agent in brain-assist. They are dry runs unless called with `--commit`, and read their settings from the environment of the shell that runs them.

| Variable | Default | What it does |
|---|---|---|
| `ERI_OWNER` | unset: the caller owns the server | Read by the finance, health and chef registration scripts. A lowercase account name, for example `family`, that owns the tool server when it is created, so a shared account can offer the agent to its members. Applied on creation only. |

## Broker example

`integrations/broker-example` is a minimal tool server that shows how to verify the signed identity brain-assist sends with each call. It is a sample, not a production service.

| Variable | Default | What it does |
|---|---|---|
| `BRAIN_BROKER_JWKS` | `http://brain-assist:8000/v1/broker/jwks` | URL of the public key set used to verify the identity header. |
| `BRAIN_BROKER_JWKS_JSON` | empty | Inline JSON key set. When set it is used instead of the URL, so the example can run without reaching brain-assist. |
| `BROKER_AUDIENCE` | empty | Audience the identity token must name, normally the base URL brain-assist registers for the server, for example `http://broker-example:8000`. With an empty value no token verifies. |

## Session capture CLI

`eri-capture` records coding-session summaries from Claude Code, Codex and Pi and sends them to the Brain. It never disturbs the CLI that calls it. See the [eri-capture README](../../../integrations/eri-capture/README.md).

| Variable | Default | What it does |
|---|---|---|
| `ERI_CAPTURE_MIN_TURNS` | 6 | Sessions with fewer text turns than this are skipped. A non-numeric value falls back to 6. |
| `ERI_CAPTURE_DEBUG` | unset | Any non-empty value makes every hook log its run time to `capture.log`. |
| `ERI_CAPTURE_BIN` | the path written by `eri-capture install` | Path of the `eri-capture` executable the Pi extension runs. Override only if you move the install. |
| `ERI_CAPTURE_PYTHON` | `python3` | Python interpreter the Pi extension uses to run `eri-capture`. |

## WhatsApp bridge

`wa-bridge` is the Go service behind the `whatsapp` compose profile. Compose reads the two alert settings from `WA_ALERT_NTFY_URL` and `WA_ALERT_NTFY_TOKEN`.

| Variable | Default | What it does |
|---|---|---|
| `ALERT_NTFY_TOKEN` | empty | Bearer token sent to the ntfy topic named by `ALERT_NTFY_URL`. Optional: without a token the alert is sent unauthenticated; without the URL it stays in the log and `/health`. |

The bridge alerts ntfy directly when WhatsApp gets unlinked, even if brain-assist is down, at most once per event every six hours. Treat the token as a secret and keep it in `.env` or a secret store.

## NOOP bridge

`noop-bridge` copies wearable data from each person's NOOP receiver database into Open Wearables on a timer. It is built from `noop-bridge/` and has no block in the base compose file: run it as a separate container with the NOOP data mounted at `/noop`.

| Variable | Default | What it does |
|---|---|---|
| `NOOP_BRIDGE_CHUNK` | 2000 | Records per request to Open Wearables. Lower it if a proxy rejects large bodies. |
| `NOOP_BRIDGE_HEARTBEAT` | `/state/heartbeat` | File the bridge rewrites with the current Unix time after each cycle. The image healthcheck reads it, and reports unhealthy when it is older than three intervals plus five minutes. |
| `NOOP_BRIDGE_HTTP_TIMEOUT_S` | 60 | Timeout in seconds for HTTP calls to the Brain API and Open Wearables. |
| `NOOP_BRIDGE_POST_ATTEMPTS` | 3 | Attempts per POST to Open Wearables when the error looks transient (client errors are never retried). |
| `NOOP_BRIDGE_POST_PAUSE_S` | 2 | Pause in seconds between those attempts. |

## Matrix login proxy

`matrix-login-proxy` is a read-only service in `docker-compose.matrix.yml` that tells brain-assist which WhatsApp login is preferred for a bridged room. It listens only on internal networks and requires a bearer token.

| Variable | Default | What it does |
|---|---|---|
| `MATRIX_LOGIN_PROXY_PG_DSN` | empty | Postgres connection string of the read-only role on the bridge database, used when no `_FILE` is given. Prefer the file form: a DSN contains a password. |
| `MATRIX_LOGIN_PROXY_PG_DSN_FILE` | required by the overlay | Path of a secret file holding that DSN. Takes precedence over the plain variable; an unreadable file gives an empty DSN and the service answers that it is not configured. Use a read-only database role, never the bridge owner's. |
| `MATRIX_LOGIN_PROXY_TOKEN_FILE` | unset | Path of a file holding the shared bearer token, used only when `MATRIX_LOGIN_PROXY_TOKEN` is empty. The overlay requires the plain `MATRIX_LOGIN_PROXY_TOKEN`; the same value must be set for brain-assist. Without any token the service refuses every request with 503. |

## Contacts sync (vdirsyncer)

`vdirsyncer` in `docker-compose.contacts.yml` syncs CardDAV address books with Monica. Per-person pairs come from the Brain API; the variables here define the historical single pair taken from the environment. Copy the lines you need from [`docker-compose.contacts.env.example`](../../../docker-compose.contacts.env.example).

| Variable | Default | What it does |
|---|---|---|
| `NC_DAV_USER` | empty | Nextcloud user of the historical pair. The pair stays off unless `NEXTCLOUD_URL`, this, `NC_DAV_APP_PASSWORD`, `MONICA_TOKEN` and `MONICA_DAV_EMAIL` are all set. |
| `NC_DAV_APP_PASSWORD` | empty | Nextcloud app password for that user (create one under the user's security settings; never the account password). The value `CHANGE_ME` counts as unset. Keep it in `.env` only. |
| `SYNC_INTERVAL_S` | 1800 | Seconds between sync runs. Compose does not set it. |
| `VDIR_PROFILE` | `owner` | Name used in the pair and storage names (`nc_monica_<profile>`). vdirsyncer binds its saved state to it: keep the value an instance started with. |

## Browser agent

`browser-agent` and `browser-egress` run under the compose profile `browser`. The agent drives Chromium; all its traffic goes through the egress proxy. See [hardening](../hardening.md) and the browser specification under `docs/brain-assist/spec/`.

| Variable | Default | What it does |
|---|---|---|
| `BROWSER_PROFILE_KEY_FILE` | unset: saved logins off | Path of a file holding the key that encrypts saved-login cookies (AES-256-GCM, a per-owner key derived from it). At least 32 bytes: hex of 32 random bytes (for example from `openssl rand -hex 32`) or a raw string of 32 or more bytes. Takes precedence over the plain `BROWSER_PROFILE_KEY` that compose passes. Without a valid key saving a login returns 503. Losing the key makes the saved cookies unreadable. |
| `BROWSER_PROXY_SECRET_FILE` | unset: use `BROWSER_PROXY_SECRET` | Path of a file whose first line is the secret for `Proxy-Authorization: Basic` on the egress proxy. Must be the same value on `browser-agent` and `browser-egress`. The proxy refuses to start with no secret unless `BROWSER_PROXY_ALLOW_ANON=1`. |
| `ERI_SELFTEST_BREAK_SCRUB` | unset | Test only: set to `1` by `browser_agent/credential_selftest.py` for its negative control, which runs a deliberately leaky agent. Never set it in production. |
| `GROUNDING_EVAL_VERBOSE` | unset | Test only: any non-empty value makes `browser_agent/grounding_eval.py` print its full log even when it passes. |

## External-crawler CDP endpoint

`browser-crawler` (overlay `docker-compose.browser-crawler.yml`, profile `crawler-cdp`, SPEC §953) is a Chromium from the browser image for an external crawler that speaks CDP. Off by default. Operator guide: [browser-crawler-cdp.md](../browser-crawler-cdp.md). It also reads `BROWSER_PROXY` and `BROWSER_PROXY_SECRET` (`_FILE`) like `browser-agent`, and refuses to start if `BROWSER_PROFILE_KEY`, `BROWSER_AGENT_TOKEN` (or their `_FILE`), `CREDENTIAL_HANDOFF` or a mounted `/data` is present.

| Variable | Default | What it does |
|---|---|---|
| `BROWSER_CRAWLER_CDP` | `0` | `1` turns the endpoint on. Anything else: the process prints why and exits 0 without listening. |
| `BROWSER_CRAWLER_CDP_TOKEN` | empty: refuses to start | Token the crawler sends as `?token=` or `Authorization: Bearer`, at least 24 characters (`openssl rand -hex 32`). `BROWSER_CRAWLER_CDP_TOKEN_FILE` reads it from a file instead. |
| `BROWSER_CRAWLER_CDP_LISTEN` | `0.0.0.0` | Address the front listens on inside the container (the container is only on internal networks). |
| `BROWSER_CRAWLER_CDP_PORT` | `9222` | Port of the front. Never publish it on the host. |
| `BROWSER_CRAWLER_IDLE_S` | `60` | Seconds without clients before Chromium stops and its profile directory is deleted (minimum 5). |
| `BROWSER_CRAWLER_MAX_CLIENTS` | `4` | Simultaneous CDP connections; more get HTTP 503. |
| `BROWSER_CRAWLER_MAX_CONTEXTS` | `8` | Browser contexts across all clients. |
| `BROWSER_CRAWLER_MAX_PAGES` | `8` | Pages across all clients, popups included. |
| `BROWSER_CRAWLER_PAGE_TIMEOUT_S` | `120` | A page older than this is closed by the front. |
| `BROWSER_CRAWLER_MAX_CONN_S` | `900` | A client connection older than this is closed. |
| `BROWSER_CRAWLER_MAX_RSS_MB` | `1024` | Resident memory of Chromium's process group; over it Chromium is restarted and the clients disconnected. |
| `BROWSER_CRAWLER_MAX_MESSAGE_MB` | `64` | Largest CDP message in either direction (screenshots are the big ones). |
| `BROWSER_CRAWLER_CHROME` | the image's headless shell | Path of the Chromium executable. Leave unset in the image. |
| `PLAYWRIGHT_BROWSERS_PATH` | `/ms-playwright` (set by the image) | Where Playwright installed its browsers; the crawler looks for the headless shell there when `BROWSER_CRAWLER_CHROME` is unset. |

## Shared logging

| Variable | Default | What it does |
|---|---|---|
| `LOG_LEVEL` | `INFO` | Log verbosity of `browser-agent` and its egress proxy, `eri-mcp`, `noop-bridge` and `wa-bridge`. Use `DEBUG`, `INFO`, `WARNING` or `ERROR`; write it in capitals, because the Python services other than `eri-mcp` pass the value to `logging` unchanged. `wa-bridge` hands it to the WhatsApp library, which also knows `WARN`. Compose does not set it. |

## Unused

| Variable | Default | What it does |
|---|---|---|
| `MEALIE_TOKEN_FILE` | none | No reader in the code except a start-up warning. `chef-agent` only logs a warning at start when it or `MEALIE_TOKEN` is set, because the single shared Mealie token was replaced by per-person tokens from brain-assist. |

## Demo server (docker-compose.demo.yml)

The isolated stack for store review ([../demo-server.md](../demo-server.md)). All of these are read by the compose overlay or by the model stub; none of them exists on a normal install.

| Variable | Default | What it does |
|---|---|---|
| `DEMO_PUBLIC_BIND` | `127.0.0.1:8443` | Host address and port of the one published door (the apps' API). Put your TLS proxy in front; never publish it on all interfaces without one. |
| `DEMO_FILES_BIND` | `127.0.0.1:8444` | Host address and port of the Files host listener (profile `files`). |
| `DEMO_ADMIN_PORT` | `18769` | Loopback port of the dashboard for the operator (SSH tunnel). |
| `DEMO_CORE_MEM`, `DEMO_ASSIST_MEM`, `DEMO_PG_MEM`, `DEMO_FILES_MEM` | `2g`, `768m`, `768m`, `384m` | Memory limit of eri-core, brain-assist, postgres and the Files server in the demo stack. |
| `DEMO_RATE_USER`, `DEMO_RATE_EXPENSIVE`, `DEMO_RATE_IP` | `120`, `6`, `240` | Requests per minute per person, per person on the expensive routes, and per client address (they feed `ASSIST_RATE_USER`, `ASSIST_RATE_EXPENSIVE`, `ASSIST_RATE_IP`). |
| `DEMO_NET_PREFIX`, `DEMO_SUBNET`, `DEMO_EDGE_IP` | `eri_demo`, a private /24, the `.10` address of that /24 (see the compose file) | Prefix of the two network names, the subnet of the internal network and the fixed address of the door on it (the brain-assist trusted proxy). Only `scripts/demo-smoke.sh` changes them, so a smoke boot never meets a running demo. |
| `DEMO_FINANCE` | `0` | `1` turns the Finance screens on in the demo (needs the `finance` profile and its native store). |
| `DEMO_LLM_KEY` | none: the stub refuses to start | Key the model stub requires; the compose file passes `LLM_API_KEY`. 16 characters or more. |
| `DEMO_LLM_CHAT_MODEL`, `DEMO_LLM_EMBED_MODEL` | `demo-chat`, `demo-embed` | Names the stub answers to (the compose file passes `LLM_MODEL` and `EMBED_MODEL`). |
| `DEMO_PUBLIC_URL` | unset | Public address printed in the review credentials by `scripts/demo-reviewer.py` (or pass `--server`). |

The Files server container of that overlay reads these (the full list of the server is in [../../dev/eri-files.md](../../dev/eri-files.md)): `ERI_FILES_VOLUMES` (`name=/path`, required), `ERI_FILES_LISTEN` (main listener), `ERI_FILES_BRAIN_API` (where long-lived tokens are verified), `ERI_FILES_SESSION_JWKS_URL` (where the signed short sessions are verified), `ERI_FILES_ACCEPT_ERI_TOKENS` (`1` keeps the long-lived token working beside the sessions), `ERI_FILES_MAX_UPLOAD_MB`, `ERI_FILES_PIPELINE` (`off` here: no document pipeline), `ERI_FILES_SORT` (default on; `0` hides the To sort inbox, [../../dev/eri-files-sort.md](../../dev/eri-files-sort.md)), `ERI_FILES_RESERVE_MB` (free space kept), `ERI_FILES_TRASH_DAYS`. The office editor (`ERI_FILES_WOPI` and the `ERI_FILES_WOPI_*` settings, off by default) is described, variable by variable, in [../office-editor.md](../office-editor.md).


## ERI PIM (`eri-pim`, compose profiles `pim` and `pim-sync`)

Read by the `eri-pim` container (`rust/bins/eri-pim`, [design](../../dev/eri-pim.md), [start steps](../pim-migration.md)). Every flag is off by default.

| Variable | Default | What it does |
|---|---|---|
| `ERI_PIM_DATABASE_URL_FILE` | `/run/secrets/pim/database-url` (compose) | File holding the Postgres URL of the role `eri_pim`. The plain `ERI_PIM_DATABASE_URL` also works outside compose. |
| `ERI_PIM_API_LISTEN` / `ERI_PIM_DAV_LISTEN` | `127.0.0.1:8800` / `127.0.0.1:8801` | The internal API and the CardDAV/CalDAV listener (the compose block sets `0.0.0.0`, no published port). |
| `ERI_PIM_ENABLED` | `0` | Off: only `/health` and `404 pim.disabled`. On: needs `ERI_PIM_ACTOR_SECRET_FILE` and `brain_settings['pim.enabled']`. |
| `ERI_PIM_ADMIN_SECRET` / `ERI_PIM_ADMIN_SECRET_FILE` | none | eri-brain-api (and `eri-pim`): the separate secret that signs the administrative calls (erase, forget, export). Never given to the assistant's task client. Unset: the ordinary secret signs them, with a one-time warning. |
| `ERI_PIM_SPECIAL_DATES` | `0` | The derived birthdays and special-dates calendar. |
| `ERI_PIM_DUE_CALENDAR` / `ERI_PIM_DUE_CALENDAR_NAME` | `0` / `Task deadlines` | The derived, read-only deadlines calendar (open tasks with a due date, per person), for a phone's calendar app; the name is what the person sees ([eri-pim-due-calendar.md](../../dev/eri-pim-due-calendar.md)). |
| `ERI_PIM_SCHED_MODE` | `off` | Invitations: `off`, `dry_run` or `live`. |
| `ERI_PIM_TZ` | `UTC` | The household's IANA zone for floating times and all-day dates. |
| `ERI_PIM_SHARED_SCOPES` | `family` | Comma separated shared scopes that an admin or an unrestricted token may reach in addition to their own. Another person's personal scope (their timeline, notes, commitments, calendar) is never reachable through the admin flag. |
| `ERI_PIM_ADMIN_BREAK_GLASS` | off | `1` lets an admin reach another person's personal scope in eri-pim; every such access writes a warning line (no content). Leave it off; turn it on only for a supervised recovery and off again. A service credential and an explicit grant are not affected. |
| `ERI_PIM_NEVER_RECORD_TAGS` | `chiamate-escluse,privato` | Comma separated tags that mean «never record» for a person: a call-derived timeline entry (`call_note`, `call_transcript`) about them is refused (`403 pim.never_record`). Keep it equal to `CALLS_EXCLUDE_TAGS` of brain-assist. |
| `ERI_PIM_DEFAULT_CC` | empty | Country-code digits added to a national phone number in the card indexes. |
| `ERI_PIM_DAV_ALLOW` / `ERI_PIM_TRUSTED_PROXIES` | empty | Address ranges allowed on the DAV listener / proxies whose forwarded address is believed. |
| `ERI_PIM_DAV_ACTOR_ALLOW` | empty (off) | Address ranges (matched on the connecting peer itself, never a forwarded address; keep them inside `ERI_PIM_DAV_ALLOW`) from which the Brain's signed actor may use the DAV listener, for task lists only. Empty: the listener accepts device tokens only. Needed by `TASKS_BACKEND=pim`. |
| `ERI_PIM_SYNC_DELETE_GRACE_SECS` / `ERI_PIM_SYNC_READONLY_REFS` | `3600` / empty | `eri-pim-sync`: a deletion waits this long before it crosses to the other calendar (0 = at once); a comma list of remote calendars (their `remote_ref`) that are never written, whatever the link says (work calendars). See [pim-calendar-sync.md](../pim-calendar-sync.md). |
| `SB_PIM_MEM_LIMIT` / `SB_PIM_SYNC_MEM_LIMIT` | `256m` / `128m` | Memory limits of `eri-pim` and `eri-pim-sync`. |
| `ERI_PIM_SECRETS_HOST_DIR` | `./pim/secrets` | Host directory with the secret files `database-url`, `actor-secret` and (sync runner) `brain-service-token`. |
| `ERI_BRAIN_SERVICE_TOKEN_FILE` | `/run/secrets/pim/brain-service-token` (compose) | The sync runner's credential for the Brain API. |
