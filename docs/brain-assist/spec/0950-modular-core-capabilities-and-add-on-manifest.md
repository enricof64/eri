## 950. Modular core: capabilities, ERI_CATEGORIES, module table, add-on manifest (2026-12-17, branch `feat/modular-core`)

First step of the 3-class model (core, assistant, add-ons): the core says which optional modules the install has, one setting replaces the
personal category list, brain-assist loads finance only when asked, and an add-on describes itself in one document. Everything is additive
and default-compatible: an install that sets none of the new variables behaves as before, except the default category list (950.2).
Owner of this contract: the core (the dashboard, erase/export and the MCP gating read it; brain-assist is one more consumer).

Not done, on purpose: removing the core finance/health/location feeds (they stay; the Finanza and Salute tabs still use them), erase/export
layers from the module table, MCP toolsets from capabilities, automatic tool-server registration from a manifest (`register.py` stays the way),
the other module mounts of brain-assist (mail, crews, needs-you already answer 404 behind their own switch).

### 950.1 `GET /v1/capabilities` (eri-brain-api, any authenticated caller)
```
{"version": 1,
 "modules":  {"assist": true, "finance": true, "health": false, "crm": ..., "map": ..., "news": ..., "wiki": ..., "mail": ...,
              "crews": ..., "work": ..., "tasks": ..., "needs_you": ..., "tarot": ..., "ops": ..., "<add-on capability>": true},
 "sources":  {"finance": "addon|env|config|default", ...},
 "addons":   [{"id", "name", "version", "kind", "capabilities", "needs", "pages", "tools": <count>, "ok": true} | {"id", "ok": false, "error"}],
 "assist":   {"reachable": true},
 "categories": ["personal", ...], "categories_configured": false}
```
Rule per module (`brain_core.modules.resolve`), first that applies: an add-on that declares the capability is registered and answers (on, `addon`);
`ERI_MODULES` names it (on, `env`); a configuration signal says so (on or off, `config`); `ERI_MODULES` is a list that does not name it (off, `env`);
otherwise **on** (`default`). `ERI_MODULES` empty or `all` means unset; words that are not module names (`memory`) are ignored here.
Signals computed by the API: finance (`WEALTHFOLIO_URL` set, a saved Wealthfolio connection, or brain-assist's finance switch/tool server; false when
brain-assist answered and none holds; unknown when it did not), health (`WEARABLES_URL`, a saved connection, a registered health tool server), crm
(`MONICA_URL`/`MONICA_TOKEN` or a saved Monica connection), map (`DAWARICH_URL` or a saved connection; never false), wiki (`WIKI_ENABLED`, `SIYUAN_URL`
or a saved SiYuan connection), mail / crews / needs_you (brain-assist's switches; false when brain-assist is unreachable, as the old probes were).
Unknown never hides anything. Cached 20 s; the brain-assist call has a 2.5 s timeout.
brain-assist serves its part at `GET /v1/internal/capabilities` (internal service token, not in the dashboard allowlist): `signals`, `addon_capabilities`,
`modules`, `addons`.

### 950.2 `ERI_CATEGORIES`
One comma-separated list of lowercase words (`[a-z0-9][a-z0-9_-]{0,31}`, at most 24), read by ingest (auto-tag prompt and validation), the MCP server (guide
and tool text), brain-assist (extraction prompt and fallback, `remember` enum, the CLI window), the API (`/v1/about` conventions, `/v1/capabilities`) and the
dashboard (the new-memory form). Default `personal, work, health, finance, travel`; free tags carry anything finer. A category that is stored but not in the
list is never rewritten, and the dashboard's filter chips come from the data. The fallback bucket for an extractor answer outside the list is `personal`
when listed, else the first word. **An install that used the former seven words (`homelab`, `coding` among them) sets
`ERI_CATEGORIES=personal,finance,health,homelab,work,travel,coding` in its private environment to keep offering them to writers.**

### 950.3 Module table (brain-assist `assist/modules.py`)
`main.py` loads the finance routers (`finance_source`, `finance_writes`, `finance_portfolio_switch`, `finance_view`, in that order) and the three tool
modules they register only when `FINANCE_VIEW_ENABLED` is truthy or `ERI_MODULES` names `finance`. Decided at import (a flag change needs a restart);
the handlers keep their own 404 when switched off. A process without it has no `/v1/finance/*` route and no `finance_*` tool; `/v1/app/finance` (the
read-only Finanza feed of the apps) is unaffected. The suite sets `ERI_MODULES=finance` in `tests/conftest.py`.

### 950.4 Add-on manifest
Every add-on serves `GET /.well-known/eri-addon.json`, unauthenticated (names and versions only), at most 256 KiB:
```
{"schema": 1, "id": "finance", "name": "ERI Finance", "version": "1.0.0", "kind": "agent|infra",
 "transport": {"type": "openapi|mcp", "path": "/openapi.json"},
 "tools": [{"name": "...", "description": "..."}],            # at most 400
 "capabilities": ["finance"],      # module names it provides: makes the module (and its pages) appear
 "needs": ["assist"],              # modules it requires
 "pages": [{"id": "finanza", "module": "finance"}],            # dashboard tab ids it brings
 "hooks": {"health": "/health", "erase": "/...", "export": "/..."}}   # optional, relative paths
```
Validation: `brain_core.addons.validate`. Registry in the environment: `ERI_ADDONS=finance,health`, `ERI_ADDON_<ID>_URL`, `ERI_ADDON_<ID>_TOKEN` or
`_TOKEN_FILE` (the token is sent as a Bearer header; the manifest does not require it). `./install.sh --add NAME --addon-url URL [--addon-token-file F]`
writes them to `.env` and `brain-assist.env` and starts nothing. The reader (`brain_core.addons.fetch`) caches 60 s (15 s after a failure), times out at 3 s and
reports a dead or invalid add-on as `ok: false`: it contributes nothing and breaks nothing. Served today by finance-agent, health-agent and chef-agent
(`integrations/*/**/addon.py`; chef declares `chef`, no pages). The erase/export hooks are reserved names, not called yet. `register.py`, `MCP_BROKER_TRUSTED`
and the `FINANCE_VIEW_*` variables keep working unchanged; the manifest adds capabilities and pages, it does not replace tool registration.

### 950.5 Dashboard
The dashboard loads `/v1/capabilities` once at start (`js/capabilities.js`, never throws) and filters with ONE rule (`js/capabilities-model.js`):
an item that carries `needs: ['finance']` is hidden when the server says that module is `false`; an unknown answer (older server, failed request) or a
module the server does not mention hides nothing; the three optional entries (Serve a te, Crews, Posta; `optional: true`, `after: <tab>`) are listed
only when their module is explicitly `true`. This replaces `withNeedsYou`, `withCrews` and `withPosta` (`shell-model.js: withModules`); without
capabilities the three old probes still run and feed the same map, so a new dashboard on an old API behaves as before. Gated tabs: Finanza (`finance`),
Salute (`health`), CRM (`crm`), Mappa (`map`), News (`news`), Wiki (`wiki`), the project group (`work`). Settings cards served by brain-assist
(status, setup, chat prefs, keys, safety, proactive, models, automations, instance) carry `needs: ['assist']`. The new-memory form offers
`categories` from the same answer. An old link to a hidden card still lands on a page the person can see.

### 950.6 Tests and what is verified
- `packages/brain_core/test_{categories,modules,addons}.py`, `tests/test_categories_parity.py` (the MCP copy), `eri-brain-ingest/test_autotag_categories.py`,
  `brain-assist/tests/test_{categories_setting,modules_table}.py`, `eri-brain-api/tests/test_capabilities.py`, `tests/test_addon_manifests.py`,
  `tests/test_add_addon.py`, `eri-brain-dashboard/tests/capabilities.test.mjs` (all-present = today's shell item for item; each absent module hides only its tab).
- The golden `eri-brain-api/tests/golden_flag_off.json` changes in one place: the `/v1/about` conventions text, which now lists the install's category list.
- Not verified: a live install, the headless settings smoke (the fixture gained a `/v1/capabilities` answer; Playwright was not available where this was written).

### 950.7 One MCP image (`eri-mcp`)
`eri-brain-mcp` and `eri-coding-mcp` (and the OAuth copies `brain-mcp-oauth`, `coding-mcp-oauth`) are one image, one compose service (`eri-mcp`) and one process:
`python -m eri_mcp` (`eri-mcp/eri_mcp/`). Each server module declares its tools with `@tool(group)` (`shared/mcp_factory.py`) and exposes
`build_server(mode, public_base_url, name=, enabled=)`, which creates a fresh FastMCP with that listener's auth; `server.mcp` is still there (built on first use) for tests
and `python server.py`. `MCP_ENDPOINTS` (`brain`, `coding`; default both) picks the servers (a server not named is never imported); the listeners are fixed:
`brain` 8766, `coding` 8767, `brain-oauth` 8776, `coding-oauth` 8777 (container ports; host ports `SB_BRAIN_MCP_PORT` 8767, `SB_CODING_MCP_PORT` 8768,
`SB_BRAIN_MCP_OAUTH_PORT` 8777, `SB_CODING_MCP_OAUTH_PORT` 8778, unchanged). An OAuth front starts when `OIDC_ISSUER`, `OIDC_CLIENT_ID` and `BRAIN_MCP_PUBLIC_URL` /
`CODING_MCP_PUBLIC_URL` are set and `MCP_OAUTH` is not `off`. Bearer verification, the owner gates and narrowed-token handling are the per-server code, unchanged
(a narrowed token is refused by the brain listener of the merged process: tested). The image is non-root and its health check is `python -m eri_mcp --check` (every
listener of the configuration accepts a connection). `docker-compose.mcp-split.yml` runs the same image twice (`MCP_ENDPOINTS=brain` without volumes, and `coding`)
for split exposure: the coding listener mounts `repos`/`graphs` and runs graphify, so the process boundary is not per listener. There is deliberately no
`eri-coding-mcp` network alias (the name meant port 8766).
Tools of an optional module carry a group (`tasks`, `crm`, `wiki`, `map`, `work` in the Brain MCP; `assist` for the ticket tools of the Coding MCP) and are not advertised
when `brain_core.modules` says the module is off: the same table as 950.3 with no signals (so `ERI_MODULES` unset shows every tool, as before).

### 950.8 The memory profile
`./install.sh --profile memory [--with-coding-mcp] [--with-documents]`: the memory layer without brain-assist. `docker-compose.memory.yml` (overlay) moves `brain-assist` to
the profile `assist` and `eri-brain-ingest` to `documents` (`!override`); the installer persists `ERI_PROFILE=memory`, `COMPOSE_FILE=docker-compose.yml:docker-compose.memory.yml`
and `ERI_MODULES=memory` in `.env` (a re-run stays a memory install; an explicit `--profile essential|full|custom` switches back and clears them). Services: postgres,
eri-brain-api, eri-rag-api, eri-brain-dashboard, eri-mcp (+ eri-brain-ingest with `--with-documents`, which the interactive install offers). It generates `BRAIN_PROXY_SECRET`
instead of the assistant's secrets, writes no `brain-assist.env`, does not ask for the reasoning model, probes the model from eri-brain-api, runs the `llm`, `embed` and
`memory` smoke checks and then `mcp` (handshake and tool list with the service token, after REST auth is enforced). `harden.sh` builds its list from the running services
(no `brain-assist` health wait or `probe-peer`; `probe-mcp` for `eri-mcp`), `upgrade.sh` checks only the images this install runs. `search`, `calendar` and `convert` belong to
the assistant and are refused. Backend: with `assist` off the erase layer `assist_stores` is `Skipped` (the registry tombstone is written; before it the erase stayed
`partial`), the export leaves out `assist.json` and says so in `MANIFEST.json`, `/v1/health/services` does not list brain-assist. This is an install-time choice of which services
run, not the Team-edition toggle (ROADMAP 2026-12-03).

### 950.9 What stays as it was
The `caldav` Caddy sidecar stays: Radicale 3.9.1 honours its `script_name` only for a request that looks proxied (`X-Forwarded-*`), the DAV consumers read a `/dav/` URL as the
calendar home, and the alternatives (a route in the dashboard nginx, or another URL convention) are larger than the container (docs/operate/modular-core.md). Not done here, by
decision: merging `eri-rag-api` into the API process (950.11 runs it as a role of one image, still its own process), folding the ingest container anywhere.

### 950.10 Tests for the MCP image and the memory profile
- `eri-mcp/tests/` (listener configuration; one process with two servers: separate tool sets, a narrowed token refused by the brain listener, bearer and OAuth side by side,
  the tool list per `ERI_MODULES`), `tests/test_compose_*` (the overlays parse with `!override`/`!reset`), `eri-brain-api/tests/test_{erase,export,knowledge_wiki}.py`
  (assist off), `.github/workflows/install-smoke.yml` job `memory`. The image was built and run locally (non-root, health, 401 without a token, the `mcp` smoke check and
  `probe-mcp` against a stand-in API). Not verified here: a full `--profile memory` install run (the CI job does it), the headless settings smoke with the memory module set.

### 950.11 The core image with roles (`eri-core`, `ERI_ROLES`)
One image, `eri-core` (`eri-core/Dockerfile`), whose entry point `python -m eri_core` is a stdlib-only supervisor (`eri-core/eri_core/`: `roles.py` the role table, `supervisor.py`, `health.py`) that starts the roles
`ERI_ROLES` names: `api` (eri-brain-api, uvicorn :8050, root), `rag` (eri-rag-api, uvicorn :8771), `mcp` (`python -m eri_mcp`, :8766 :8767 :8776 :8777), `dashboard` (nginx :8769 :8770, the same `nginx.conf` and
`eri-brain-dashboard/start.sh` as the dashboard image: ONE copy of the envsubst allow-list) and `auth` (oauth2-proxy :4180, the pinned binary of the `brain-auth` service). Empty or `all` = `api,rag,dashboard,mcp`;
`auth` is opt-in and refused unless the five `OIDC_*`/`BRAIN_COOKIE_SECRET` settings are present (a gate is never started half configured). Unknown role names are refused. Ingest (`eri-brain-ingest`) is NOT a role: it parses untrusted
files with LibreOffice and ffmpeg and stays its own image and container. The three Python roles install one lock, the union of the three services' locks (142 packages, no conflict: `scripts/lock-requirements.sh eri-core`).
Layout: `/app/packages` (hardcoded by `brain_api/__init__.py`), `/app/rest_auth.py`, `/opt/eri/api`, `/opt/eri/rag` (both are `server.py`: each its own working directory), the MCP exactly as in the `eri-mcp` image under `/app`, the dashboard under `/usr/share/nginx/html` and `/etc/nginx`.

**Supervisor.** Each role in its own session; output copied line by line, prefixed `[role]` (a pipe the role's own account owns, so nginx can open `/dev/stdout` after dropping privileges); a role that exits is restarted with a
backoff (1 s doubling to 30 s); more than `ERI_ROLE_MAX_RESTARTS` (8) deaths within `ERI_ROLE_RESTART_WINDOW` (300 s) ends the unit with status 1 (the container's restart policy takes over); `SIGTERM`/`SIGINT` stop the roles in
reverse order (group `SIGTERM`, `ERI_STOP_TIMEOUT` 25 s, `SIGKILL`), exit 0; orphans are reaped. `state.json` (in `ERI_CORE_STATE_DIR`, `/tmp/eri-core`) holds each role's state; `python -m eri_core --check` (the HEALTHCHECK) needs every
enabled role `running` AND its probe to pass (api and rag `/health`, the dashboard's three pages, every MCP listener, auth `/ping`); `--status` prints the same without failing; `--plan` prints the roles and refuses a bad configuration (exit 2).
**Accounts and environment.** The supervisor starts as root only to drop: `rag`, `mcp`, `dashboard`, `auth` each run as their own system account (`eri-rag`, `eri-mcp`, `eri-web`, `eri-auth`); `api` stays root (it reads the connector key, mode 600,
owned by whoever ran the installer). `api` receives the whole environment; the others an allow-list copied from what their own compose service passes (`tests/test_core_overlay.py` fails if a variable of the old service is missing from the core
one), with the MCP's renamed variables (`MCP_AUTH_MODE` to `AUTH_MODE`, `OIDC_ISSUER_URL` to `OIDC_ISSUER`) and compose defaults applied by `roles.mcp_env`. The MCP role never sees the database password, the admin token or a connector key.

**Compose.** `docker-compose.core.yml` adds `eri-core` (the union of the four services' environment, ports, volumes; `init: true`; `stop_grace_period: 40s`; `mem_limit` `ERI_CORE_MEM_LIMIT`, default 3g; the image's health check), network aliases
`eri-brain-api`, `eri-rag-api`, `eri-brain-dashboard`, `eri-mcp`, `eri-brain-mcp` and the `mem0-*` names (so ingest, brain-assist, the dashboard's upstreams and every script keep their names), `depends_on: !override` for
`eri-brain-ingest`, `brain-assist`, `brain-auth`, and moves the four per-service services to the profile `split` (they remain, unchanged, for the per-service topology). `docker-compose.core-mcp.yml` adds `eri-core-mcp` (the same image,
`ERI_ROLES=mcp`, no `env_file`, only the MCP's variables, `repos`/`graphs` read-only, the MCP ports and the three MCP names) and takes those ports and names off `eri-core` (`ERI_ROLES=api,rag,dashboard`). `docker-compose.mcp-split.yml`
belongs to the per-service topology and does not combine with the core overlay.
**Installer.** `ERI_TOPOLOGY=core|split` in `.env`; `--topology core|split`, `--separate-mcp`. Default: core for a NEW memory install (no database yet, no remembered topology, no `--with-models`), split for everything else; an existing
install is never moved by a plain run. `install/lib.sh: svc_of` maps the role names the scripts speak (`eri-brain-api`, `eri-rag-api`, `eri-brain-dashboard`, `eri-mcp`) to the compose service that runs them (`eri-core`, or `eri-core-mcp` for the MCP when
the overlay is in `COMPOSE_FILE`); `install.sh`, `harden.sh`, `upgrade.sh` use it, and the dashboard probe falls back from `wget` to `curl` (the core image has no wget).

**Counts.** memory core 2 (`postgres`, `eri-core`), with documents 3, with a separate MCP container +1; memory split 5 (6 with documents); essential core 4 (`postgres`, `eri-core`, `brain-assist`, `eri-brain-ingest`; 3 only if ingest
were optional in `essential`, which it is not), essential split 7; full core 8 / split 11. The reranker is one more wherever it is enabled.
**Measured** (the maintainer's production host, per-service images, read-only; a throw-away install of the core image against a stand-in model, empty database). Image sizes on disk: eri-brain-api 442 MB, eri-rag-api 200 MB, eri-mcp 429 MB, eri-brain-dashboard 78 MB (sum 1,149 MB), eri-brain-ingest
1.16 GB, **eri-core 670 MB**. Python interpreter 12 MB bare, 57 MB with fastapi, uvicorn, psycopg2 and requests. Memory of the running per-service containers (now / `memory.peak`): api 405 / 521 MiB, rag 121 / 169, MCP (brain, coding) 88 / 178 and 73 / 126,
dashboard 7 / 35, ingest 239 / **1,026**. `eri-core`: 366 MiB at rest, peak 539 MiB over a whole install; per process: supervisor 24, rag 90, api 194, mcp 108, nginx 15 MiB. The processes are the same processes: **the gain is containers (the four become one), about 480 MB of
image and the operations, not RAM.** Reranker: not a role. It is called over HTTP (`RERANK_URL`); none of the locks has torch or onnxruntime; `BAAI/bge-reranker-v2-m3` is 2.27 GB of fp32 weights; the Infinity image is 4.76 GB compressed (default) or 0.75 GB
(`-cpu` tag); its RAM was not measured (plan for 3 GB or more). Embedder: remote (`EMBED_BASE_URL`), no model in any image.
**Costs.** One restart and rollback unit; one memory cgroup (an OOM kill takes every role; a single dying role is restarted); a supervisor to maintain; one trust domain beyond the account split (a public MCP belongs in its own container of the image);
a larger image than any one service.

### 950.12 Tests for the core image
`eri-core/tests/` (role selection and refusal of unknown and half-configured roles; the environment each role gets, no connector key in the MCP/RAG/dashboard roles; real child processes: prefixed logs, restart with backoff, a crash loop ends the unit,
SIGTERM reaches grandchildren, SIGKILL after the grace period, reverse stop order, the account drop and the log pipe; per-role health with a real HTTP server and the supervisor's state), `tests/test_core_overlay.py` (every variable, port, volume and alias of
the four services reaches `eri-core`; the four are hidden, not removed; dependents wait for `eri-core`; the separate MCP container takes names and ports and holds no secret; the Dockerfile ships exactly the dashboard files the dashboard image ships and has
one envsubst list), `.github/scripts/image-smoke.sh eri-core` (static imports and real imports of api and rag from their directories, the real CMD with the dashboard and MCP roles healthy, `auth` refused without settings), `.github/workflows/install-smoke.yml`
job `memory` (matrix core and split: exact service set, MCP handshake and tool list, a killed role restarts, the MCP role has no database password, graceful stop, the MCP in its own container). Built and run locally against a scratch PostgreSQL: yes.
Not verified: the `auth` role against a real identity provider (only the binary and the refusal), an upgrade of an existing install to the core topology on real data, arm64.
