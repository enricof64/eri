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

`./install.sh --profile memory` installs the memory layer without brain-assist: [memory-profile.md](../install/memory-profile.md). It is `docker-compose.memory.yml` (brain-assist to the profile `assist`, `eri-brain-ingest` to `documents`) plus three lines the installer persists in `.env`: `ERI_PROFILE=memory`, `COMPOSE_FILE=docker-compose.yml:docker-compose.memory.yml`, `ERI_MODULES=memory`. `ERI_MODULES` is the single switch the API (erase and export skip the assistant's stores, the status pill does not list brain-assist), the dashboard (through `/v1/capabilities`) and the MCP tool lists read.

## Why the `caldav` container stays

The container diet analysis proposed dropping the Caddy sidecar in front of Radicale (`/dav/` prefix, `/.well-known/caldav`, `X-Script-Name`) and publishing Radicale directly. Checked against Radicale 3.9.1 and found not to hold:

- Radicale strips a configured `script_name` only when the request *looks proxied* (an `X-Forwarded-*` header). Set directly, `/dav/alice/` with valid credentials answers **403**; `/alice/` answers 207. Verified with `script_name = /dav` and with an `X-Script-Name` header alone.
- Every consumer (`brain_core.dav`, the ingest connector, brain-assist's tasks) reads a URL containing `/dav/` as "the calendar home, as written" and any other URL as Nextcloud. Pointing them at `http://radicale:5232/<user>/` would be taken for a Nextcloud.
- Dropping the container therefore means something else must add the header: the dashboard's nginx (a new route in the file that is the identity gate, on a port that is "everyone is admin" on the LAN, and a changed URL for every phone set up on `:5233`), or a change to the DAV URL convention in three services. Both are bigger and riskier than one 128 MB container, so the sidecar stays and nothing changes here.
