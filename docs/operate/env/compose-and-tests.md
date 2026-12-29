[Index](README.md)

# Compose pass-through and test-only variables

Two kinds of variable live here. The first half covers variables that only `docker compose` interpolates, or that
ERI's compose files hand to a third-party container (Monica, oauth2-proxy, ClamAV, the reranker and voice images, the
dashboard's nginx start-up script). ERI's own Python code does not read them: you set the left-hand name in `.env` (or in
the per-agent env file named below) and compose passes the value on. The second half covers knobs read only by
the test suites and benchmarks; they are never deployment settings. See also
[`configuration.md`](../configuration.md), [`.env.example`](../../../.env.example) and [hardening](../hardening.md).

## Monica contacts (`docker-compose.contacts.yml`)

Optional overlay: a Monica CRM (Laravel) with its MariaDB, kept in sync with your CardDAV address book. The `APP_*` and
`DB_*` names are what the **monica** container reads; the `MYSQL_*` names are what the **monica-db** (MariaDB)
container reads. ERI's compose sets them for you from the `MONICA_*` values below. The meaning of each is defined by
the Monica project, not by ERI. Copy the lines you need from `docker-compose.contacts.env.example` into `.env`.

| Variable | Default | What it does |
|---|---|---|
| `MONICA_APP_URL` | required (compose aborts without it) | The public URL you open Monica on, for example `https://monica.example.org`. Passed to Monica as `APP_URL`. |
| `APP_URL` | `${MONICA_APP_URL}` | Monica container: base for the links and redirects it builds. A scheme that differs from your reverse proxy's breaks them. |
| `APP_ENV` | `production` (fixed in the compose file) | Monica container: Laravel environment name. Not configurable from `.env`. |
| `APP_KEY` | `${MONICA_APP_KEY}`, required | Monica container: Laravel encryption key, `base64:` followed by 32 random bytes (`php artisan key:generate --show`, or `openssl rand -base64 32` with the prefix). Secret. Changing it later makes data Monica encrypted unreadable. |
| `MONICA_TRUSTED_PROXIES` | `*` | Trusted reverse proxies for Monica, passed as `APP_TRUSTED_PROXIES`. The default trusts every hop; narrow it to your proxy's address or CIDR if Monica is reachable from outside the compose network. |
| `APP_TRUSTED_PROXIES` | `${MONICA_TRUSTED_PROXIES:-*}` | Monica container: the Laravel trusted-proxies list that `MONICA_TRUSTED_PROXIES` fills. |
| `DB_CONNECTION` | `mysql` (fixed) | Monica container: database driver. MariaDB speaks the MySQL protocol. |
| `DB_HOST` | `monica-db` (fixed) | Monica container: database host, the MariaDB service of the same overlay. |
| `DB_PORT` | `3306` (fixed) | Monica container: database port. |
| `DB_DATABASE` | `monica` (fixed) | Monica container: database name. Must match `MYSQL_DATABASE`. |
| `DB_USERNAME` | `monica` (fixed) | Monica container: database user. Must match `MYSQL_USER`. |
| `DB_PASSWORD` | `${MONICA_DB_PASSWORD}` | Monica container: database password. Secret. |
| `MYSQL_DATABASE` | `monica` (fixed) | MariaDB container: database created at first start. |
| `MYSQL_USER` | `monica` (fixed) | MariaDB container: user created at first start. |
| `MYSQL_PASSWORD` | `${MONICA_DB_PASSWORD}`, required | MariaDB container: password of that user. Secret. `scripts/backup-db.sh` also reads it from inside the container when it dumps the Monica database. |

What the operator must supply: `MONICA_APP_KEY`, `MONICA_APP_URL`, `MONICA_DB_PASSWORD` and `MONICA_DB_ROOT_PASSWORD`.
Keep the passwords out of version control (`.env` is not committed). The user, database and driver names are
fixed by the overlay on purpose: changing only one half (for example `DB_USERNAME` without `MYSQL_USER`) breaks the
connection, and the data volume keeps the old user until you recreate it.

## MCP OAuth front (`AUTH_MODE=oidc`)

| Variable | Default | What it does |
|---|---|---|
| `OIDC_FORWARD_RESOURCE` | `0` | `1` or `true` makes the MCP OAuth front forward the RFC 8707 `resource` parameter of the connector's authorization request to the identity provider. Leave it off for Pocket ID v2, which rejects any `resource` (`invalid_request`) and breaks connector login; turn it on only for a provider that supports RFC 8707. |

## Sign-in proxy (`brain-auth`, profile `auth`)

The `brain-auth` service is the [oauth2-proxy](https://github.com/oauth2-proxy/oauth2-proxy) project in front of
the dashboard's authenticated port. Compose sets its `OAUTH2_PROXY_*` environment from the `OIDC_*` and
`BRAIN_COOKIE_SECRET` values of your `.env` (documented in `.env.example`); ERI does not read the `OAUTH2_PROXY_*`
names itself. None of the values is a required `${VAR:?}`, so a stack that does not use the `auth` profile still starts. If you
enable the profile and leave one empty, oauth2-proxy refuses to start and says why in its log. Read
[oauth2-proxy.md](../../identity/oauth2-proxy.md) before changing any of the fixed ones.

| Variable | Default | What it does |
|---|---|---|
| `OAUTH2_PROXY_HTTP_ADDRESS` | `0.0.0.0:4180` (fixed) | Listen address inside the container. The host side is published by `SB_AUTH_PORT` (default loopback). |
| `OAUTH2_PROXY_PROVIDER` | `oidc` (fixed) | Login provider type: generic OpenID Connect. |
| `OAUTH2_PROXY_OIDC_ISSUER_URL` | `${OIDC_ISSUER_URL}`, empty | Issuer URL of your OIDC provider. |
| `OAUTH2_PROXY_CLIENT_ID` | `${OIDC_CLIENT_ID}`, empty | OIDC client id registered for ERI. |
| `OAUTH2_PROXY_CLIENT_SECRET` | `${OIDC_CLIENT_SECRET}`, empty | OIDC client secret. Secret. |
| `OAUTH2_PROXY_COOKIE_SECRET` | `${BRAIN_COOKIE_SECRET}`, empty | Session cookie encryption secret; exactly 32 bytes, generated as `openssl rand -base64 32 \| tr -- +/ -_`. Secret. |
| `OAUTH2_PROXY_REDIRECT_URL` | `${OIDC_REDIRECT_URL}`, empty | Public callback URL registered at the provider, for example `https://brain.example.org/oauth2/callback`. |
| `OAUTH2_PROXY_UPSTREAMS` | `http://eri-brain-dashboard:8770` (fixed) | Where authenticated requests go: the dashboard's port 8770, not 8769. This is the whole identity scheme in one line. |
| `OAUTH2_PROXY_EMAIL_DOMAINS` | `${OIDC_EMAIL_DOMAINS:-unset.invalid}` | Allowed e-mail domains. The default is a domain nobody has, so nobody can sign in until you set `OIDC_EMAIL_DOMAINS`; `*` must be written on purpose. |
| `OAUTH2_PROXY_PASS_USER_HEADERS` | `true` (fixed) | Forward `X-Forwarded-User`, `-Email` and `-Groups` to the upstream. |
| `OAUTH2_PROXY_SKIP_AUTH_STRIP_HEADERS` | `true` (fixed) | Strip the client's own identity headers before forwarding. |
| `OAUTH2_PROXY_PASS_BASIC_AUTH` | `false` (fixed) | Do not send an `Authorization: Basic` header upstream. |
| `OAUTH2_PROXY_PREFER_EMAIL_TO_USER` | `true` (fixed) | Use the e-mail address as the user name in the forwarded headers. |
| `OAUTH2_PROXY_SKIP_PROVIDER_BUTTON` | `true` (fixed) | Go straight to the provider instead of showing a sign-in button. |
| `OAUTH2_PROXY_CODE_CHALLENGE_METHOD` | `S256` (fixed) | PKCE method for the authorization-code flow. |
| `OIDC_COOKIE_SECURE` | `true` | Compose input for `OAUTH2_PROXY_COOKIE_SECURE`. Set `false` only to try the proxy over plain `http` on a trusted machine; behind TLS leave it `true`. |
| `OAUTH2_PROXY_COOKIE_SECURE` | `${OIDC_COOKIE_SECURE:-true}` | Marks the session cookie `Secure` so browsers send it only over HTTPS. |
| `OAUTH2_PROXY_REVERSE_PROXY` | `true` (fixed) | Trust the `X-Forwarded-*` headers of your public reverse proxy, which must therefore clean them up. The image is pinned because older versions had a header-smuggling advisory with this option. |

## Dashboard container (nginx start-up)

The dashboard image has no application process that reads these: a start-up script (`gen-config.sh`, then `envsubst`) writes
them into `config.js` and `nginx.conf`. A missing value becomes an empty string, which is why `VOICE_URL` has a default.

| Variable | Default | What it does |
|---|---|---|
| `VOICE_URL` | `http://127.0.0.1:8884` | Upstream of the dashboard's `/voice/` proxy (speech-to-text and text-to-speech for the browser voice chat). The default points at an address where nobody answers, so `/voice/` returns 502, the right behaviour when no voice agent is part of the stack. Must be a full URL: an empty `proxy_pass` stops nginx from starting. |
| `VOICE_CHAT_VOICE` | empty (the page then uses `alloy`) | Voice name the browser voice chat requests from the speech endpoint. |
| `VOICE_CHAT_MODEL` | empty (the page then uses `tts-1`) | Text-to-speech model name the browser voice chat requests. |
| `DASHBOARD_LAN_HOSTS` | empty | Extra host names the unauthenticated LAN port 8769 answers, as a regular expression, for example `brain\.example\.com\|eri\.lan`. Without it only IP literals, `localhost`, single-label names and private suffixes (`.local`, `.lan`, `.home.arpa`, `.internal`, `.ts.net`) are served; any other `Host` gets 421 (DNS-rebinding guard). Port 8770 behind the sign-in proxy is not affected. |
| `DASHBOARD_LOGIN_PEERS` | empty (= `.*`, any peer) | Regular expression of the peer addresses allowed on the internal port 8770, i.e. the sign-in proxies, for example `10\.20\.0\.(2\|3)`. Any other peer gets 403 on 8770; 8769 and the loopback healthcheck are not affected. Set it to the range of a dedicated network that only the proxies and the dashboard share. See `docs/deploy/reverse-proxy.md`. |
| `MESSAGES_WEB_URL` | empty | The address of the dedicated Messages web app (`messages.html` on its own host), one `http(s)://host[:port]` origin with no path, for example `https://messages.example.org`. Written to `/config.js` as `messagesUrl` and used only for the «Open Messages in its own window» link of the dashboard's Messages tab (empty: the link goes to the same-origin `messages.html`). Not a CSP source. See `docs/operate/messages-web-client.md`. |
| `OFFICE_EDITOR_ORIGIN` | empty | The dashboard (eri-brain-dashboard) only: the origin of the office editor service, one `https://host[:port]` with no path and no wildcard, for example `https://office.example.org`. It is added to the page's `form-action` CSP source list and nothing else: the Files page opens the editor by posting a form with the edit token to that origin, and the browser blocks the post when the origin is not listed. Same value as `ERI_FILES_WOPI_EDITOR_BROWSER_URL` of the Files server. Empty: the web Files page cannot open the editor. See `docs/operate/office-editor.md`. |
| `FILES_PROXY_SECRET` | empty | The dashboard (eri-brain-dashboard) only: sent as `X-Eri-Proxy-Secret` on `/files-api/` requests. Must equal `ERI_FILES_INTERNAL_SECRET` of the Files server (24 characters or more) when that is set. Empty: no header is sent. See `docs/dev/eri-files-web.md`. |
| `MAP_TILE_URL` | empty | Raster tile URL template for the map background, for example `https://tiles.example.org/{z}/{x}/{y}.png`. Empty is correct: the map then draws heatmaps and markers from your data and contacts no external server. |
| `MAP_TILE_ORIGIN` | empty | Origin(s) (`https://host[:port]`, space separated) added to the Content-Security-Policy so the browser may load those tiles. Anything that is not a plain scheme-host-port token is dropped. |

The map needs `MAP_TILE_URL`, `MAP_TILE_ATTRIBUTION` and `MAP_TILE_ORIGIN` together; `MAP_TILE_ORIGIN` is separate on
purpose, so that setting only one of the three makes the policy block the tiles instead of letting unexpected requests go out.
Port 8769 grants administrator rights without a login: keep it on loopback or behind your own authentication
([hardening](../hardening.md)). The vector-tile map described in [map.md](../map.md) uses a different setting.

## Reranker, models and voice images

These are image and cache settings of the optional overlays. Image variables take a full reference; the defaults
are pinned by digest, so overriding them is a reviewed change.

| Variable | Default | What it does |
|---|---|---|
| `SB_RERANKER_IMAGE` | `michaelf34/infinity:0.0.77@sha256:...` (pinned) | Image of the `reranker` service (profile `rerank`), the third-party Infinity server. Override to bump or mirror it. |
| `RERANK_HF_MODEL` | `BAAI/bge-reranker-v2-m3` | Hugging Face model the reranker downloads on first start (about 2 GB, several minutes during which it does not answer). The served name is `local-rerank` (was `reranker` before 2026-12-21), which is what `RERANK_MODEL` of the API expects. |
| `HF_HOME` | `/hf` in the reranker; `/home/ubuntu/.cache/huggingface` in `speaches` | Hugging Face cache folder inside those containers, fixed by compose and mapped to a named volume (`hf-cache`, `voice-cache`) so a recreate does not download the weights again. Do not set it in `.env`. |
| `ERI_MODELS_IMAGE` | `ghcr.io/mostlygeek/llama-swap:v278-cpu-b12921@sha256:...`; `v278-cuda-b12921` with the GPU overlay | Image of the bundled `models` service (llama-swap with llama.cpp, profile `models`). `docker-compose.models-gpu.yml` switches the default to the CUDA build. |
| `ERI_VOICE_IMAGE` | `ghcr.io/speaches-ai/speaches:0.9.0-rc.3-cpu@sha256:...` | Image of the `speaches` speech-to-text service (profile `voice`). |
| `ERI_VOICE_MEM_LIMIT` | `3g` | Memory limit of the `speaches` container, in Docker notation (`3g`, `4096m`). Raise it for a larger Whisper model. |
| `ERI_CORE_MCP_MEM_LIMIT` | `768m` | Memory limit of the `eri-mcp` container in the combined core and MCP Compose file, in Docker notation (`768m`, `1g`). |
| `SB_RESTART_POLICY` | `unless-stopped` | Restart policy of every service in `docker-compose.yml` and the core overlays: `no`, `on-failure`, `always` or `unless-stopped`. `install.sh` refuses any other value. |
| `SB_POSTGRES_MEM_LIMIT` | `1g` | Memory limit of the `postgres` container, in Docker notation. Measured idle use about 150 MiB. |
| `SB_ASSIST_MEM_LIMIT` | `1g` | Memory limit of the `brain-assist` container. Measured idle use about 165 MiB. |
| `SB_FINANCE_MEM_LIMIT` | `384m` | Memory limit of the `finance-agent` container (profile `finance`), in Docker notation. |
| `SB_INGEST_MEM_LIMIT` | `2g` | Memory limit of the `eri-brain-ingest` container. Measured idle use about 40 MiB, parsing a large file peaks near 1 GiB. |

`./install.sh --with-models` and `--with-rerank` write the compose-file and profile selection for you.

## ERI Code overlay (`docker-compose.code.yml`)

Both folders below are required in `.env` when the overlay is used; compose refuses to start without them. They are
mounted at the same path inside the containers, because the sandboxes' bind mounts are host paths. See also
[code-sandbox.md](code-sandbox.md).

| Variable | Default | What it does |
|---|---|---|
| `ERI_CODE_ROOT` | required | Host folder holding the projects ERI Code may open. Also becomes `CODE_ROOT` of the runner and an allowed bind root of `code-docker-proxy`. Never a FUSE user share (on Unraid use `/mnt/cache/...`, not `/mnt/user`). |
| `ERI_CODE_STATE` | required | Host folder for the runner state (sessions, shadow copies). Becomes `CODE_STATE_DIR` and the second allowed bind root. Same rule as above. |

## Per-agent env files and add-on URLs

The chef, finance and health agents (compose profiles `chef`, `finance`, `health`) read their own settings from an env
file next to the compose file. These variables only choose that file or fill a URL inside the agent's environment.

| Variable | Default | What it does |
|---|---|---|
| `CHEF_AGENT_ENV` | `./chef-agent.env` | Path of the optional env file of `chef-agent` (it can hold `CHEF_API_KEY`). A missing file is accepted. |
| `CHEF_MEALIE_URL` | `http://mealie:9000` | Address of your Mealie server as seen from the agent; passed as `MEALIE_URL`. |
| `CHEF_MEALIE_PUBLIC_URL` | empty | Public address of Mealie, for links shown to people; passed as `MEALIE_PUBLIC_URL`. |
| `CHEF_MEALIE_ALLOWED_URLS` | empty (only `CHEF_MEALIE_URL`) | Comma-separated list of other Mealie addresses a personal connector may point at; passed as `MEALIE_ALLOWED_URLS`. |
| `CHEF_API_KEY_FILE` | unset: the key is read from `CHEF_API_KEY`, and with neither the agent accepts unauthenticated calls | Path of a file holding the key ERI sends to the chef agent as a Bearer token. A set file wins over the plain variable, and an unreadable file counts as empty. Set it in `chef-agent.env`, and use a read-only file mount; never commit the key. The same name is read by `integrations/mealie/scripts/register.py`. |
| `FINANCE_AGENT_ENV` | `./finance-agent.env` | Path of the optional env file of `finance-agent`. |
| `FINANCE_WEALTHFOLIO_URL` | `http://wealthfolio:8088` | Address of Wealthfolio as seen from the agent; passed as `WEALTHFOLIO_URL`. |
| `FINANCE_WEALTHFOLIO_ALLOWED_URLS` | empty | Other Wealthfolio addresses a person's connector may use; passed as `WEALTHFOLIO_ALLOWED_URLS`. |
| `FINANCE_API_KEY_FILE` | `/run/secrets/finance/api_key` (set by compose) | File holding the service key; the agent reads it through the `<NAME>_FILE` convention, which wins over `FINANCE_API_KEY`. Mount your secret at that path, never commit it. |
| `FINANCE_POWENS_CLIENT_SECRET_FILE` | unset | File holding the Powens (bank aggregator) client secret, read by the finance agent's native bank link next to `FINANCE_POWENS_CLIENT_ID(_FILE)`, `FINANCE_POWENS_DOMAIN` and `FINANCE_POWENS_TOKEN_FILE`. Without it the Powens link reports it is not configured. Secret: keep the file at mode 0600 outside the repository. |
| `CRM_BACKEND` | `external` | brain-api: where `/v1/crm/*` reads and writes: `external` (the old source) or `pim` (ERI PIM). Read at every call, so rolling back is setting it back. `docs/dev/eri-pim-contract.md`. |
| `CALENDAR_BACKEND` | `external` | brain-api: where `/v1/calendar/*` reads and writes: `external` or `pim`. Read at every call, one flag per area. |
| `ERI_PIM_URL` | `http://eri-pim:8800` | brain-api: address of the ERI PIM service used when a backend flag is `pim`. |
| `ERI_PIM_ACTOR_SECRET` | none (required when the service is enabled) | Secret (at least 32 bytes, or `ERI_PIM_ACTOR_SECRET_FILE`) the signed actor of the PIM internal API is verified with; brain-api holds the same value. |
| `PIM_DAV_URL` | none | `scripts/pim-dav-smoke.sh` and `scripts/pim-dav-transcripts.py`: base URL of a TEST `eri-pim` DAV listener (invented data only). |
| `PIM_USER` | none | Same scripts: the person (scope) whose device token is used. |
| `PIM_TOKEN` | none | `scripts/pim-dav-smoke.sh` (and the transcripts script as a fallback): the `erip_` device token, never printed. |
| `PIM_TOKEN_FILE` | none | `scripts/pim-dav-transcripts.py`: a file holding the device token (preferred over `PIM_TOKEN`). |
| `FINANCE_PORTFOLIO_SCREEN_WRITES` | off | Finance service: accepts the app screen writes to the native ledger. Without it those routes answer 404; with it, 409 `not_native` for anybody whose source is not the native ledger. |
| `FINANCE_WF_CATEGORY_IMPORT` | off | Finance service (with `FINANCE_NATIVE_ENABLED`): allows `python -m finance_agent.native.wf_categories preview\|commit`, which turns the categories you chose by hand in the portfolio wrapper into learner examples (corrections: merchant key + category). Reads a copy of the wrapper database read-only; machine-assigned categories and the wrapper's «internal transfer» are never examples; `commit --expect-new N` is idempotent. See `docs/operate/finance-portfolio.md`. |
| `FINANCE_SHARES_ENABLED` | off | Turns on shared ownership of finance accounts (consent between two ERI people, or an owner-asserted label for an external one). Needs a native finance database. Off: the routes answer 404 `finance.shares_disabled` and the status body does not change. Design: `docs/dev/eri-finance-shared-ownership.md`. |
| `SHARES_TEST_PG_DSN` | unset | Test only: DSN of a throw-away Postgres for the shared-ownership real-database test; the test is skipped when it is not set. |
| `PORTFOLIO_TEST_PG_DSN` | unset | Test only: DSN of a throw-away Postgres for the native portfolio source test; the test is skipped when it is not set. |
| `HEALTH_AGENT_ENV` | `./health-agent.env` | Path of the optional env file of `health-agent`. |

See [integrations.md](integrations.md) for the other variables of these agents.

## Attachment gate, ClamAV and notifications

The attachment gate (profile `attachments`) starts one ClamAV image twice: once as the scanner (`clamd` only) and once
as the signature updater (`freshclam` only). The `CLAMAV_NO_*` switches are read by the **ClamAV container's entrypoint**
(upstream `clamav/clamav` image), not by ERI's code, and they are in use, not dead.

| Variable | Default | What it does |
|---|---|---|
| `ATTACH_DOCKER_HOST` | `unix:///run/docker-proxy/docker.sock` | Docker endpoint the gate uses to start its one-shot sandbox; passed to the gate as `DOCKER_HOST`. It must be the restricted proxy (`attachment-docker-proxy`), never the raw `/var/run/docker.sock`. See [code-sandbox.md](code-sandbox.md). |
| `CLAMAV_NO_CLAMD` | `true` in `attachment-freshclam` | Tells the ClamAV image not to start the `clamd` scanner, so that container only updates signatures. |
| `CLAMAV_NO_FRESHCLAMD` | `true` in `attachment-clamav` | Tells the image not to start the signature updater, so the scanner needs no outbound access. |
| `CLAMAV_NO_MILTERD` | `true` in both | Tells the image not to start the mail-filter daemon, which ERI does not use. |
| `SB_NOTIFY_CMD` | `/usr/local/emhttp/webGui/scripts/notify` | Host command that `scripts/backup-db.sh` and `scripts/restore-drill.sh` call with `-s <subject>` to raise an alert when a backup or restore drill fails. Set it to your own notifier (a script that accepts the same arguments) on a host that is not Unraid; see `second-brain-host.env.example`. |

## Brain source folder (development overlay)

| Variable | Default | What it does |
|---|---|---|
| `BRAIN_SRC_DIR` | `.` (the folder of the compose file) | Used only by `docker-compose.dev.yml`: the folder with the sources it bind-mounts read-only over the images' code. Set it in `.env` when the checkout is elsewhere than the compose project. Not for production. |

## Voice acknowledgement tuning

| Variable | Default | What it does |
|---|---|---|
| `VOICE_ACK_AFTER_MS_CHAT` | falls back to `VOICE_ACK_AFTER_MS` (default `1200`) | Delay in milliseconds before the chat client may play its "one moment" cue on a turn known to be slow. Clamped to 300-5000; an invalid value is ignored and the next fallback is used. Only has an effect when `VOICE_ACK_HINT=1`. The suffix is the surface name (`ASSIST`, `CHAT`, `CAR`). Read by `brain-assist/assist/voice_cue.py`. |

## Mail auto-reply limits

| Variable | Default | What it does |
|---|---|---|
| `MAIL_AUTOREPLY_MAX_PER_DAY` | `20` | Most automatic replies sent in one day, in total. |
| `MAIL_AUTOREPLY_MAX_PER_RUN` | `5` | Most replies sent in one run of the job. |
| `MAIL_AUTOREPLY_SENDER_PER_DAY` | `3` | Most replies to the same sender in one day. |

Every `MAIL_AUTOREPLY_<KEY>` variable falls back to the same key under the project's former mail prefix (the name before the
rename), so an installation that still sets the old names keeps working; the new name wins when both are set. The
mode is `dry_run` unless explicitly set to `live`. Read by `brain-assist/assist/mail_autoreply.py`.

## Test and benchmark knobs

Nothing below is read by a running service. They exist for developers; do not set them in a deployment `.env`.
See also [`docs/dev/developer-knobs.md`](../../dev/developer-knobs.md).

| Variable | Default | What it does |
|---|---|---|
| `BENCH_EMBED_CACHE` | empty (no disk cache) | Test only: file where the memory benchmark (`eri-brain-api/tests/bench/test_bench.py`) caches embeddings of its full mode. |
| `BENCH_EMBED_KEY` | empty | Test only: API key sent to the embedding endpoint `BENCH_EMBED_BASE` by the same benchmark. |
| `BENCH_EMBED_MODEL` | an embedding alias carrying the former project name | Test only: embedding model name the benchmark asks for. Set it to an alias that exists on your endpoint. |
| `BENCH_LITELLM_KEY` | empty | Test only: API key for the model endpoint `BENCH_LITELLM_BASE` used by the DAG benchmark (`brain-assist/tests/bench_dag/run.py`). |
| `BENCH_NOTHINK` | unset | Test only: with `1`, the DAG benchmark adds `enable_thinking: false` to each request, for a bare llama-swap endpoint with no "no-think" alias (`brain-assist/tests/bench_dag/arms.py`). |
| `BENCH_RUN_CAP_S` | `1200` | Test only: seconds after which one DAG benchmark run is cut off. |
| `BENCH_WATCH_DIR` | `/data` | Test only: folder the DAG benchmark checks stays untouched after the first run. |
| `ERI_ADDON_DEMO_URL` | unset | Test only: the real add-on mechanism reads `ERI_ADDON_<ID>_URL` for each id in `ERI_ADDONS`; `eri-brain-api/tests/test_capabilities.py` uses id `demo`. |
| `ERI_TEST_PG_DSN` | unset (test skipped) | Test only: connection string of an EMPTY throwaway Postgres with pgvector; `tests/test_install_first_run.py` applies every migration to it. Never point it at real data. |
| `RAG_TARGET` | `py` | Test only (`tests-realdb`): what answers the RAG tests. `py` = eri-rag-api's `server.py` in the test process; `spawn` = a server process started per test on the test's database (`RAG_TARGET_CMD`); `http://host:port` = a server already running on `RAG_TARGET_DSN`. |
| `RAG_TARGET_CMD` | uvicorn on `eri-rag-api/server.py` | Test only: the command `RAG_TARGET=spawn` starts for each test, `{port}` replaced by a free port. It gets `POSTGRES_*`, `EMBED_BASE_URL` (a fake embedder), `RERANK_URL=` and `ERI_AUTH_CACHE_TTL_S=0`. |
| `RAG_TARGET_DSN` | unset | Test only: the database of the server named by `RAG_TARGET=http://…`, already migrated. Its tables are EMPTIED before each test: never point it at real data. |
| `ERI_JMAP_REAL_URL` | unset | Test only (`brain-assist/tests`): base URL of a REAL JMAP server for the conformance run (`tests/jmap_real/stalwart.sh up` starts a throwaway Stalwart and prints it). Unset: the `jmap-real` kit and `test_mail_jmap_real.py` are skipped. The mailbox is EMPTIED before and after each test: never point it at a real account. |
| `ERI_JMAP_REAL_KEY` | unset | Test only: the bearer API key of the throwaway account on that server (generated per run by `stalwart.sh up`). |
| `FINANCE_RAW_PG_TEST_DSN` | unset (live tests skipped) | Test only: throwaway Postgres for the raw-ledger schema tests (`integrations/portfolio-tracker/server/tests/test_raw_schema.py`). Never a real database. |
| `FINANCE_DERIVE_PG_TEST_DSN` | unset (live test skipped) | Test only: throwaway Postgres for the derived-layer test (`integrations/portfolio-tracker/server/tests/test_derive.py`); CI sets it in `tests-realdb/run_finance_live.py`. Never a real database. |
| `ERI_TEST_FINANCE_PG_ADMIN_DSN` | unset (test skipped) | Test only: admin connection of a SCRATCH Postgres (a disposable container) for `integrations/portfolio-tracker/server/tests/test_raw_pg_real.py`. Never a real server. |
| `RAG_MIGRATION_PG_DSN` | unset (live checks skipped) | Test only: scratch Postgres with pgvector for the RAG table-rename migration test (`packages/brain_core/db/test_rag_rename_migration.py`). Never a real database. |
| `MAIL_FAKE_DIR` | required by the fake | Test only: folder with `mailbox.json` that the fake mail client (`brain-assist/tests/fake_himalaya.py`) reads, and where it writes the calls and sent mail. |
| `MAIL_FAKE_FAIL_ACCOUNT` | unset | Test only: name of the account for which the fake mail client fails every call. |
| `MAIL_FAKE_SEND_FAIL` | unset | Test only: when non-empty, the fake mail client fails every send. |

## Unused

| Variable | Default | What it does |
|---|---|---|
| (none) | | The audit listed `CLAMAV_NO_*` as unused, but the ClamAV image reads them (see above). Every other variable on this page has a reader. |
| `ERI_FILES_BIN` | unset | Test only: path of a built `eri-files` binary; when set, the file-provider conformance suite (`packages/brain_core/files`) also runs against the real server. |
| `ERI_DEMO_SMOKE` | unset | Test only: `1` lets `tests/test_demo_smoke.py` boot the real demo stack (`scripts/demo-smoke.sh`: builds images, minutes, needs Docker). Unset, that one test is skipped. |
| `NOVA_URL` | unset | Test only: address of the invented service `nova` declared by `tests/test_service_health.py`. |
| `NOVA_ENABLED` | unset | Test only: enable flag of the invented service `nova` in `tests/test_service_health.py`. |
| `HEALTH_URL_NOVA` | unset | Test only: the `HEALTH_URL_<ID>` override exercised for the invented service `nova`. |
