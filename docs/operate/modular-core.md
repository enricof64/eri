# Modules, categories and add-ons

Three settings describe what this install has. All are optional; with none of them set the install behaves as it always did.

| Variable | Where | Meaning |
|---|---|---|
| `ERI_CATEGORIES` | `.env` | The memory categories writers are offered, comma-separated, lowercase. Empty: `personal, work, health, finance, travel`. Memories stored under other categories keep showing and filtering; tags carry everything finer. |
| `ERI_MODULES` | `.env` | Empty or `all`: nothing is hidden by this setting. A list (`assist,finance`) hides the optional modules it does not name (finance, health, crm, map, news, wiki, mail, crews, work, ...). |
| `ERI_ADDONS` | `.env`, `brain-assist.env` | Add-ons this install knows, with `ERI_ADDON_<ID>_URL` and `ERI_ADDON_<ID>_TOKEN` (or `_TOKEN_FILE`). |

`GET /v1/capabilities` (any signed-in caller) says what is on and why; the dashboard hides the tabs and settings cards of an absent module from it.

```sh
./install.sh --add finance --addon-url http://finance-agent:8000 --addon-token-file ./finance.key
docker compose up -d eri-brain-api brain-assist
```

`--add` only writes the registry; it starts nothing and does not register the agent's tools (`integrations/*/scripts/register.py` still does that). An add-on is
described by the document it serves at `/.well-known/eri-addon.json` (SPEC 950).

**Finance in brain-assist** is loaded only when `FINANCE_VIEW_ENABLED` is on or `ERI_MODULES` names `finance`; changing the flag needs a restart.

An install that kept the older seven categories (`homelab`, `coding`) sets `ERI_CATEGORIES=personal,finance,health,homelab,work,travel,coding` in its own
private environment.

## One MCP image, and how to split it

The Brain MCP and the Coding MCP are **one image, `eri-mcp`**, one compose service and one process (`python -m eri_mcp`). It replaces `eri-brain-mcp`, `eri-coding-mcp`, `brain-mcp-oauth` and `coding-mcp-oauth`. Listeners and ports:

| Listener | Container port | Host port (variable, default) | Auth |
|---|---|---|---|
| `brain` | 8766 | `SB_BRAIN_MCP_PORT` (`127.0.0.1:8767`) | bearer, `AUTH_MODE` (`MCP_AUTH_MODE` in `.env`) |
| `coding` | 8767 | `SB_CODING_MCP_PORT` (`127.0.0.1:8768`) | bearer |
| `brain-oauth` | 8776 | `SB_BRAIN_MCP_OAUTH_PORT` (`127.0.0.1:8777`) | OAuth, `MCP_OAUTH_MODE` (default `oidc`) |
| `coding-oauth` | 8777 | `SB_CODING_MCP_OAUTH_PORT` (`127.0.0.1:8778`) | OAuth |

Host ports, URLs and tokens are the ones clients already know: **no client configuration changes**.

| Variable | Meaning |
|---|---|
| `MCP_ENDPOINTS` | `brain`, `coding` or `brain,coding`. Compose default: both. The installer writes `brain` for a new install (as before, the Coding MCP is opt-in: `--with-coding-mcp`). A server that is not named is not imported, and its listeners do not exist. |
| `MCP_OAUTH` | `auto` (default) or `off`. An OAuth front starts when `OIDC_ISSUER`, `OIDC_CLIENT_ID` and its public URL (`BRAIN_MCP_PUBLIC_URL`, `CODING_MCP_PUBLIC_URL`) are all set; a half-configured one is skipped with a log line. |
| `BRAIN_MCP_SERVER_NAME`, `CODING_MCP_SERVER_NAME` | The server names clients show (defaults `second-brain`, `eri-coding`). The old `MCP_SERVER_NAME` names the Brain server and the Coding one only when it runs alone. |
| `ERI_MODULES` | Tools of an optional module (`tasks`, `crm`, `wiki`, `map`, `work`; the ticket tools need `assist`) are not advertised when the list does not name it. Empty: every tool, as before. |

**Split exposure.** The two servers share a process. The coding listener mounts `repos` and `graphs` and runs graphify, so a Brain listener published to the internet (OAuth, a Claude.ai connector) should be a separate container. Same image, different `MCP_ENDPOINTS`:

```sh
COMPOSE_FILE=docker-compose.yml:docker-compose.mcp-split.yml     # in .env
docker compose up -d eri-mcp eri-mcp-coding
```

`eri-mcp` then holds only the Brain (no volumes, ports 8767/8777) and `eri-mcp-coding` only the Coding MCP (repos and graphs read-only, ports 8768/8778). Publish only what you want exposed. `install/check_exposure.py` warns when a Brain port is published beyond loopback while both share a container.

**Moving an existing install.** The service names `eri-brain-mcp`, `eri-coding-mcp`, `brain-mcp-oauth` and `coding-mcp-oauth` no longer exist in the base file; the old images stay in the registry and keep running until you pull the new compose. `./install.sh` and `install/upgrade.sh` stop and remove this project's old MCP containers themselves (found by compose label; they hold the ports `eri-mcp` publishes) and, when `MCP_ENDPOINTS` is unset, keep serving the Coding MCP only if its old container was running. By hand: stop and remove the four old containers, then `docker compose up -d eri-mcp`.
- **In-network targets change** (a reverse proxy that calls upstreams by container name, an OAuth front end): `brain-mcp-oauth:8766` becomes `eri-mcp:8776`, `coding-mcp-oauth:8766` becomes `eri-mcp:8777`, `eri-coding-mcp:8766` becomes `eri-mcp:8767`; `eri-brain-mcp:8766` is unchanged. The merged service must join the networks the four old services were on.
- A per-container `MCP_SERVER_NAME` on the old coding service becomes `CODING_MCP_SERVER_NAME`; `build:` lines that point at the deleted `eri-brain-mcp/Dockerfile` or `eri-coding-mcp/Dockerfile` become `eri-mcp/Dockerfile`; the `eri-mcp` package on GHCR starts private (set its visibility like the others).
- `update-graphs.sh` runs its throwaway graphify container as root (`--user 0:0`), as before: the image itself is non-root.

- `eri-brain-mcp` and the older `mem0-mcp` still resolve on the compose network (aliases of `eri-mcp`, port 8766). <!-- compat:old-name --> There is **no** `eri-coding-mcp` alias: that name meant port 8766 and would now answer with the brain tools. The Coding server is `eri-mcp:8767` (`eri-mcp-coding:8767` when split). Update `CODE_GRAPH_MCP_URL`, `CODE_MCP_CODING_URL` (`docker-compose.code.yml` already does) and anything of your own that calls it by name.
- Private overlays, `docker-compose.override.yml`, the dev overlay and scripts that name the old services (`volumes` for `repos`, `KIWIX_URL`, `DOCS_INDEX_URL`, a `docker exec eri-coding-mcp`) move to `eri-mcp`. `update-graphs.sh` finds the image of `eri-mcp` first (`GRAPHIFY_IMAGE_CONTAINERS`).
- The OAuth fronts: the variables are the same (`OIDC_*`, `BRAIN_MCP_PUBLIC_URL`, `CODING_MCP_PUBLIC_URL`, `MCP_OAUTH_MODE`); the `auth` profile now only adds `brain-auth`. Ports 8777 and 8778 are published on loopback even without the profile (nothing listens on them until OAuth is configured).
- The image runs as a non-root user (the Coding image used to run as root): the `repos` and `graphs` volumes must be readable by uid 10001 (read-only mounts of world-readable files are).
- Rollback: the old compose and the old image tags still work.

## The memory profile

`./install.sh --profile memory` installs the memory layer without brain-assist: [memory-profile.md](../install/memory-profile.md). It is `docker-compose.memory.yml` (brain-assist to the profile `assist`, `eri-brain-ingest` to `documents`) plus the lines the installer persists in `.env`: `ERI_PROFILE=memory`, `COMPOSE_FILE=docker-compose.yml:docker-compose.memory.yml` (with `:docker-compose.core.yml` for the core topology, the default of a new install), `ERI_MODULES=memory`, `ERI_TOPOLOGY=core`. `ERI_MODULES` is the single switch the API (erase and export skip the assistant's stores, the status pill does not list brain-assist), the dashboard (through `/v1/capabilities`) and the MCP tool lists read.

## The core image (`ERI_ROLES`)

The API, the document search, the dashboard and the MCP can run as **roles of one image, `eri-core`**. The image's entry point is a small supervisor (`python -m eri_core`, standard library only, `eri-core/eri_core/`) that starts the roles `ERI_ROLES` names and nothing else. It is the topology of a **new memory install**: PostgreSQL + `eri-core` = **two containers**.

| Role | Replaces | Listens | What it is |
|---|---|---|---|
| `api` | `eri-brain-api` | 8050 | memories, journal, `/v1/ask`, users and tokens. Runs as root, as its image always did (it reads the connector key, mode 600) |
| `rag` | `eri-rag-api` | 8771 | document search. Own account `eri-rag` |
| `mcp` | `eri-mcp` | 8766 8767 8776 8777 | the Brain and Coding MCP listeners (`MCP_ENDPOINTS` still picks them). Own account `eri-mcp` |
| `dashboard` | `eri-brain-dashboard` | 8769 (LAN), 8770 (identity, never published) | nginx: the web UI and the identity gate. Own account `eri-web`. Same `nginx.conf` and the same start script (`eri-brain-dashboard/start.sh`: one copy of the envsubst allow-list) as the dashboard image |
| `auth` | `brain-auth` | 4180 | oauth2-proxy (the same pinned binary) in front of the dashboard. **Opt-in** (`ERI_ROLES=all,auth`), and refused unless `OIDC_ISSUER_URL`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `BRAIN_COOKIE_SECRET` and `OIDC_REDIRECT_URL` are all set: a gate is never started half configured. The `auth` profile of the compose files still starts the separate `brain-auth` container; use one or the other |

`ERI_ROLES` is a comma-separated list; empty or `all` means `api,rag,dashboard,mcp`. A role not named is not started (its port is not open). `python -m eri_core --plan` prints what a configuration would run.

**The same image, run again with a subset** is how one role gets a container of its own: `ERI_ROLES=mcp` is the public-exposure case, with nothing but the MCP's own environment in it (`docker-compose.core-mcp.yml`, or `./install.sh --separate-mcp`). In that container the names `eri-mcp` and `eri-brain-mcp` (and the older alias) live; **the core container must not carry them** (Docker's DNS would send calls to a container that does not listen on those ports), and the overlay moves them.

### What the supervisor does (and does not)

- starts each role in its own session and account, copies its output line by line to the container log prefixed `[api]`, `[rag]`, `[mcp]`, `[dashboard]`, `[supervisor]`;
- restarts a role that dies (1 s, 2 s, 4 s ... capped at 30 s). A role that dies more than `ERI_ROLE_MAX_RESTARTS` times (default 8) within `ERI_ROLE_RESTART_WINDOW` seconds (default 300) ends the unit with exit status 1: Docker's restart policy takes over and `docker ps` shows it, instead of one role flapping forever behind a green container;
- on `SIGTERM` stops the roles in reverse start order (`SIGTERM` to the role's process group, `ERI_STOP_TIMEOUT` seconds of grace, default 25, then `SIGKILL`), exit status 0; `stop_grace_period` is 40 s. Measured on a fresh install: the container stops in under a second;
- reaps what a role leaves behind (it is also what tini does: the service sets `init: true`);
- reports health **per role**: the container's health check is `python -m eri_core --check`, which needs every enabled role to be running and to pass its own probe (API and RAG `/health`, the dashboard's three pages, every MCP listener accepts a connection). `docker compose exec eri-core python -m eri_core --status` prints one line per role, including how often it restarted.

It does **not** order the roles by readiness (each retries its own upstreams), reload a role's configuration (recreate the container), or isolate a role from its neighbours beyond the account split below.

### Costs, honestly

| Cost | What it means |
|---|---|
| **One restart and rollback unit** | The four services start, stop, upgrade and roll back together. A bad image takes all four down; you cannot roll back the search without the API. (`SB_TAG` is still per image, so the unit as a whole rolls back by tag.) |
| **One memory scope** | One cgroup: an out-of-memory kill by the kernel takes all roles. `mem_limit` is `ERI_CORE_MEM_LIMIT` (default 3 GB) for the sum of unrelated workloads. A single role that is killed on its own is restarted by the supervisor; the kernel's cgroup OOM kill of the container is the case it cannot help with. |
| **A supervisor** | ~570 lines of stdlib Python to maintain (about 370 of them the supervisor and the health check, the rest the role table), a process that holds ~24 MB (PID 1 when the image is run bare; under compose, `init: true` puts tini there). |
| **One trust domain, partly softened** | The roles share a network namespace and the container. Each role except the API has its own Unix account, so they cannot read each other's `/proc/<pid>/environ` or files, and the non-API roles get an allow-listed environment (the MCP role never sees the database password or the connector keys: tested). The API runs as root and the supervisor starts as root to drop the others; a compromised API is the container. The dashboard's identity port 8770 is reachable from every role in the container (today: from every container on the network): do not put anything that takes untrusted input next to it, and never publish it. |
| **A bigger image than any one service** | 670 MB, against 1.15 GB for the four images it replaces (measured below). Pulled by everyone, including an install that runs `ERI_ROLES=mcp` only. |
| **Ingest is not in it** | `eri-brain-ingest` parses untrusted files with LibreOffice and ffmpeg; it stays a separate container with its own image, and its memory peak (1 GiB measured against 246 MiB at rest) stays out of this cgroup. |

An MCP endpoint that you publish to the internet (an OAuth connector, a custom connector of an AI service) belongs in its own container of this image: `./install.sh --separate-mcp`.

### What is not a role, and why

- **Ingest** (above).
- **The reranker.** A cross-encoder (`BAAI/bge-reranker-v2-m3`: 2.27 GB of weights, fp32). The RAG role calls it over HTTP (`RERANK_URL`); none of the three locks contains torch, onnxruntime or transformers, and none is added. The third-party Infinity image is 4.76 GB compressed in its default (CUDA) variant and 0.75 GB in the `-cpu` variant; community ONNX exports of the model exist but nothing here is built or validated against one. RAM was not measured (no reranker runs on the machine these numbers come from); the weights alone are 2.3 GB resident, so plan for 3 GB or more wherever it runs. It stays optional (`--with-rerank`, the `rerank` profile, or any remote endpoint), one more container when on, and search works without it.
- **The embedder.** Remote: every service calls an OpenAI-compatible endpoint (`EMBED_BASE_URL`, falling back to `LLM_BASE_URL`); no model ships in any image of this repository. The optional `models` overlay runs one in its own container.
- **PostgreSQL**, **brain-assist** and the add-ons: unchanged.

### Measurements

Taken on the maintainer's production host with the per-service images (idle or normal load, read-only: `docker stats`, `memory.peak`; indicative, not a benchmark) and on a throw-away install of the core image against a stand-in model endpoint (empty database, no real load).

| Service | Image on disk | RAM now | `memory.peak` since start |
|---|---|---|---|
| `eri-brain-api` | 442 MB | 405 MiB | 521 MiB |
| `eri-rag-api` | 200 MB | 121 MiB | 169 MiB |
| `eri-mcp` (Brain + Coding; before the merge: 239 MB + 442 MB images, 88 + 73 MiB) | 429 MB | ~160 MiB | 178 + 126 MiB (two processes before the merge) |
| `eri-brain-dashboard` | 78 MB | 7 MiB | 35 MiB |
| the four, summed | **1,149 MB** | ~690 MiB | peaks add up to ~1.0 GiB (not simultaneous) |
| `eri-brain-ingest` (stays separate) | 1.16 GB | 239 MiB | **1,026 MiB** |
| **`eri-core`** (the four roles) | **670 MB** | 366 MiB (stand-in model, empty database); per process: supervisor 24, rag 90, api 194, mcp 108, nginx 15 MiB | 539 MiB (a whole install: migrations, three recreates) |

The honest reading: **the processes are the same processes, so RAM is not what this saves** (a bare Python interpreter is 12 MB; with FastAPI, uvicorn, psycopg2 and requests imported, 57 MB; nothing is merged into one process, and the supervisor adds ~24 MB). What it saves is **containers (five become one), image disk (about 480 MB) and the number of things an operator starts, upgrades and watches**; what it costs is the table above. The three Python locks agree on every shared package (142 packages in the union, no conflict), so the three Python roles share one environment; `scripts/lock-requirements.sh eri-core` regenerates it.

### Counts

| Install | Containers | Services |
|---|---|---|
| memory, core (new default) | **2** | `postgres`, `eri-core` |
| memory, core, with documents | **3** | + `eri-brain-ingest` |
| memory, core, MCP in its own container | 3 (4 with documents) | + `eri-core-mcp` |
| memory, split (`--topology split`; every earlier install) | 5 (6 with documents) | `postgres`, `eri-brain-api`, `eri-rag-api`, `eri-brain-dashboard`, `eri-mcp` (+ `eri-brain-ingest`) |
| essential, core (`--topology core`) | **4** | `postgres`, `eri-core`, `brain-assist`, `eri-brain-ingest` |
| essential, split (today) | 7 | the above split five, `brain-assist`, `eri-brain-ingest` |
| full, core / split | 8 / 11 | essential + `searxng`, `radicale`, `caldav`, `gotenberg` (third-party images: they do not merge) |

Essential is **four, not three**, because `eri-brain-ingest` is part of it (it is what fills the document store). Making ingest optional in `essential`, as it already is in `memory`, would make it three; that is a product decision and is not made here. With `--with-rerank`, one more in any column.

### Choosing and moving

- **A new memory or essential install** is core by default. Everything else (an existing install, `full`, `custom`, anything with `--with-models`) stays as it is until you pass `--topology core`. The choice is remembered in `.env` (`ERI_TOPOLOGY`) and re-running `./install.sh` keeps it; `--topology split` goes back.
- `--with-models` does not combine with the core topology yet (the bundled model server would not be waited for); it keeps the split one.
- By hand: `COMPOSE_FILE=docker-compose.yml:docker-compose.core.yml` (add `:docker-compose.memory.yml` for memory, `:docker-compose.core-mcp.yml` for the separate MCP). The per-service containers are not deleted: the overlay moves them to the profile `split`. `docker-compose.mcp-split.yml` belongs to the split topology and does not combine with the core overlay (`docker-compose.core-mcp.yml` is its equivalent).

#### Moving an existing install to the core topology

Not done by a plain `./install.sh`, on purpose. By hand, with a database backup first ([backup-restore.md](../deploy/backup-restore.md)):

1. Stop the per-service containers (`docker compose stop eri-brain-api eri-rag-api eri-mcp eri-brain-dashboard`): the core container publishes the same ports.
2. `./install.sh --topology core` (it adds the overlay to `COMPOSE_FILE` and records `ERI_TOPOLOGY=core`), or add `:docker-compose.core.yml` yourself.
3. The `kuzu` and `wiki` volumes, the connector key directory and every other mount keep the owner they have: the API role runs as root, as the API image did, so nothing needs a new owner. The MCP role now runs as its own account (it ran as uid 10001 in the `eri-mcp` image): `repos` and `graphs` must be world-readable (read-only mounts of world-readable files are).
4. Anything of yours that calls a service **by container name** (a reverse proxy to `eri-brain-dashboard:8769`, a cron that does `docker exec eri-brain-api ...`) must be told: the names still resolve on the network (aliases), but **`docker exec` and `docker compose exec` need the new container: `eri-core`** (`eri-core-mcp` for the separate MCP). Log commands too (`docker compose logs eri-core`; lines are prefixed per role).
5. Rollback: remove the overlay from `COMPOSE_FILE`, `docker compose stop eri-core`, `docker compose up -d`. The per-service images were never touched.

#### Notes for your own compose file (not this repository's)

If you keep a private compose project instead of this one, the equivalent of the overlay is: one service from the `eri-core` image with the union of what the four services pass today (the `environment:` of the API, the search, the MCP and the dashboard; the `.env` file; the volumes `kuzu`, `wiki`, `repos`, `graphs`, `graphs-global`, the connector key directory), the ports of the four, `init: true`, `stop_grace_period: 40s`, a `mem_limit` that is the sum of what the four have, network aliases for the old service names, and the dependents' `depends_on` pointed at it. Healthcheck is the image's. The reverse proxy that fronts the dashboard keeps the same upstream name through the alias. A service that was the target of a health-gated `depends_on` (ingest, the assistant, the auth front) now waits for `eri-core`. Anything that reads the connector key keeps working only while the API role stays root: do not add `user:` to the service.

## Why the `caldav` container stays

The container diet analysis proposed dropping the Caddy sidecar in front of Radicale (`/dav/` prefix, `/.well-known/caldav`, `X-Script-Name`) and publishing Radicale directly. Checked against Radicale 3.9.1 and found not to hold:

- Radicale strips a configured `script_name` only when the request *looks proxied* (an `X-Forwarded-*` header). Set directly, `/dav/alice/` with valid credentials answers **403**; `/alice/` answers 207. Verified with `script_name = /dav` and with an `X-Script-Name` header alone.
- Every consumer (`brain_core.dav`, the ingest connector, brain-assist's tasks) first runs RFC 6764 discovery; a URL containing `/dav/` is the calendar home as written, and the Nextcloud layout is only the last resort (SPEC §784.8, block C). Pointing them at `http://radicale:5232/<user>/` would be taken for a Nextcloud.
- Dropping the container therefore means something else must add the header: the dashboard's nginx (a new route in the file that is the identity gate, on a port that is "everyone is admin" on the LAN, and a changed URL for every phone set up on `:5233`), or a change to the DAV URL convention in three services. Both are bigger and riskier than one 128 MB container, so the sidecar stays and nothing changes here.

## Switching a module from Settings (SPEC §837.8)

An administrator can switch `health`, `crm`, `map`, `news`, `work`, `tasks`, `tarot`, `ops`, `wiki`, `mail`, `crews` and `needs_you` in Settings > Modules.
A saved toggle replaces only the *signal* of rule 3 above and only for a module whose own switch variable is not set, so the order is unchanged:
an add-on that declares the capability wins; `ERI_MODULES` set to a list ignores the saved toggles (the table is then the operator's); a set switch variable
(`MAIL_CLIENT_ENABLED`, `CREWS`, `NEEDS_YOU_ENABLED`, `WIKI_ENABLED`) keeps its value and locks the toggle. `/v1/capabilities` reports the new source `stored`.
With nothing saved every answer is unchanged. `finance` is not switchable here (its routers and tools are registered at start).

`mail`, `crews`, `needs_you` and `wiki` already answer 404 when off, so their toggles close the feature. The others (`health`, `crm`, `map`, `news`, `work`, `tasks`,
`tarot`, `ops`) are **presentation only**: they hide the tab and the cards but the API route still answers, so do not rely on them as a security control.
The MCP tool list of `eri-mcp` is built once at start from `ERI_MODULES` and does not follow these toggles.
