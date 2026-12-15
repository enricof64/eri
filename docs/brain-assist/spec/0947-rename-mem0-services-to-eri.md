## 947. Rename the mem0-* services to eri-* names (2026-12-15, branch `docs/rename-mem0-services`)

**Design only, nothing implemented.** Four of ERI's own services still carry the name of a third-party memory library: `mem0-api`, `mem0-ingest`, `mem0-mcp`, `mem0-dashboard`. They are the Second Brain itself (memories, documents, MCP, web UI) and have nothing to do with that library beyond history. Removing the library is a **separate change** and is not part of this spec; this spec only renames the services, so that the names are right before outside users adopt them. The pattern is the earlier ERI renames (`docs/history/rename.md`, `docs/operate/upgrade.md` §7, `docs/operate/rename-rag-table.md`): code and docs first, old names kept as compatibility for a few releases, one operator checklist, rollback in one step. Number 947: 946 is a merged spec.

Owner decision (2026-12-15, not reopened here): rename the four services for cleanliness **before** outside users adopt the names. **Data names are NOT renamed** (§947.4).

### 947.1 Name map and convention

| Today (service = image = source folder) | New | Port |
|---|---|---|
| `mem0-api` | **`eri-brain-api`** | 8050 |
| `mem0-ingest` | **`eri-brain-ingest`** | none |
| `mem0-mcp` | **`eri-brain-mcp`** | 8766 in the container, `SB_*` port on the host |
| `mem0-dashboard` | **`eri-dashboard`** | 8769 / 8770 |

Convention: **`eri-<domain>-<role>`**, the one the two renamed services already follow (`eri-rag-api`, `eri-coding-mcp`). The domain of the first three is the **Brain**: the product is called the Second Brain / ERI Brain, the compose already has `brain-auth` and `brain-mcp-oauth`, the env vars are `BRAIN_*`, the library is `brain_core`, and the MCP pair reads «Brain MCP» / «Coding MCP». `eri-brain-mcp` therefore sits next to `eri-coding-mcp` exactly as the docs already speak of them. The dashboard is **not** named after the Brain: it also serves ERI Chat and ERI Code pages and is the reverse proxy for brain-assist, so `eri-dashboard` is its honest name.

Collision check, from the repository:
- `eri-rag-api`, `eri-coding-mcp`: untouched. `eri-terminal`, `eri-xtts`: not in this repository (host-level or optional stacks); the new names do not equal or prefix them.
- `eri-dashboard` is **not a service, image or hostname** in this repository. It is only the **browser window name** the chat page passes to `window.open('/', 'eri-dashboard')` and the desktop shell matches (`apps/eri-desktop/src-tauri/src/lib.rs`, SPEC §202). A window name and a DNS name live in different namespaces, so nothing collides; it is in fact the same word on purpose. An operator who already runs their own container called `eri-dashboard` beside the stack must check this before the switch (§947.5 pre-flight does).
- `eri-brain` is already the name of the **Android and desktop app** (APK assets `eri-brain-<version>.apk`, scheme `eri-brain://`, desktop binary) and the label clients give the Brain MCP in their own config. `eri-brain-api` is a different namespace (container, GHCR package), so there is no technical clash, but the similarity is real. Accepted: the alternative `eri-memory-*` would be worse (the services do far more than memories). The docs say «the `eri-brain-api` service» and «the ERI Brain app» and never abbreviate either to «eri-brain».
- Image path becomes `ghcr.io/enricof64/eri/eri-brain-api` (the repeated `eri` is already the case for `eri/eri-rag-api`).

`brain-mcp-oauth` (profile `auth`, a second instance of the `mem0-mcp` image) and `coding-mcp-oauth` keep their service names; only the image they use changes.

### 947.2 Inventory (from `git grep` on `origin/main`, 2026-12-15)

Pattern for the services: `mem0-(api|ingest|mcp|dashboard)`; adding `mem0api`, `MEM0_*`, `postgresql16-mem0`, **1061 tracked files** (excluding the library word on its own). Per name: `mem0-api` 718 files / 2255 occurrences, `mem0-ingest` 226 / 738, `mem0-mcp` 71 / 140, `mem0-dashboard` 283 / 534, Python package `mem0api` 112 / 234, `MEM0_*` variables 52 / 173, `SB_MEM0*` 13 / 19. 959 of the tracked files live **inside** the four folders (the folders themselves are renamed, AGENTS.md: «a rename moves all three together»).

Each row says what happens. **R** = renamed, **A** = old name kept as alias/fallback for compatibility, **K** = kept on purpose (§947.4).

| # | Category | Files / lines | What | Decision |
|---|---|---|---|---|
| 1 | Compose services and files | 7 files / 100 lines | `docker-compose.yml` (73 lines: 5 services, `depends_on`, `RAG_UPSTREAM`/upstream URLs, the `brain-mcp-oauth` image, comments), `docker-compose.dev.yml` (21: bind mounts to `mem0-*/…` and `mem0api`), `docker-compose.models.yml` (4: reuses the `mem0-api` image and overrides two services), `docker-compose.contacts.yml` (3), `docker-compose.code.yml` (1: `CODE_MCP_BRAIN_URL=http://mem0-mcp:8766/mcp`), `.github/install-smoke/compose.keys.yml` (2), `noop-bridge/compose.example.yml` (2). There is **no** `container_name` and no network alias anywhere today: the service name is the DNS name. | R, plus `networks.default.aliases` with the old names (A) |
| 2 | Healthchecks, `depends_on` | inside #1 | `depends_on: mem0-api: condition: service_healthy` (mcp, brain-assist, dashboard, ingest, both OAuth twins); the images carry their own `HEALTHCHECK` (ingest: liveness file). Nothing names a service inside a healthcheck command. | R |
| 3 | Image catalogue and CI | 20 files / 87 lines | `.github/images.json` (4 `name` entries and their `percorsi`), `images.yml`, `images-arm64.yml` (the service list at line 77), `publish.yml`, `tests.yml` (`working-directory: mem0-ingest`, `mem0-api`), `checks.yml` (`node --test mem0-dashboard/tests/*.test.mjs`, lint paths), `install-smoke.yml` (service list, `compose exec mem0-api`, `http://mem0-api:8050`, the `expected=` list), `_android-app.yml`; `scripts`: `image-smoke.sh` (one `case` arm per image), `image-imports.py`, `prompt-language-check.py` (`SERVICE_DIRS`, `MODEL_DIRS`, the dashboard path), `server-texts-check.py` (`SCOPES`), `licence-check.py`; baselines `prompt-language-baseline.txt`, `server-texts-baseline.json` (keys are file paths); `CODEOWNERS` (3 lines), `pin-allowlist.txt` (2), `requirements-ci.txt`, `ISSUE_TEMPLATE/bug.yml`. | R. Baseline keys are file paths: a mechanical rewrite in the folder-move slice |
| 4 | GHCR package names | 3 refs + `docs/install/images.md` | `ghcr.io/enricof64/eri/mem0-api` (also `…/mem0-ingest`, `…/mem0-mcp`, `…/mem0-dashboard`), `SB_IMAGE_PREFIX`, `install.sh:596` (`$PREFIX/mem0-api:multiarch`), `docker-compose.models.yml:33`. | R, dual-published (§947.3) |
| 5 | Installer and `.env` | 12 files / 74 lines | `install.sh` (`CORE=`, `BUILT=` lists at lines 40-41, 18 lines that name `mem0-api`), `install/upgrade.sh` (`BUILT=`), `install/harden.sh`, `harden_token.py`, `smoke.py`, `lib.sh`, `demo.sh`, `calendar_*.py`, `check_exposure.py`, `minimal.env.example`, `.env.example`, `.env.essential`, `.env.full` (generated by `scripts/env-audit.py`). | R in scripts; env vars below |
| 6 | Env vars | 52 files / 173 occurrences | see §947.2.1 | per variable |
| 7 | Python package and modules | 112 files / 234 | package `mem0-api/mem0api/` (imported by 60 files: `server.py`, the other `mem0-api/*.py` modules, 43 test files, `tests/mem0_api_source.py`); dev compose mounts `/app/mem0api`; log/metric names `mem0api.*`. Not imported by any other service or image. | R (`brain_api`, in the folder-move slice) |
| 8 | Metric names | 2 files | `mem0api_up`, `mem0api_uptime_seconds`, `mem0api_http_requests_total`, `mem0api_http_request_seconds_total`, `mem0api_migrations_pending` (`mem0-api/mem0api/ops.py`, `tests/test_ops_probes.py`). An operator's Prometheus rules or Grafana panels may use them. | A: emit both `eri_brain_api_*` and the old names for two releases, then drop the old |
| 9 | Service-to-service URLs | 31 files | `http://mem0-api:8050` (25 hits plus `:8000` in tests), `http://mem0-dashboard:8770`/`:8769`, `http://mem0-mcp:8766/`/`:8767/`, nginx `set $mem0_upstream http://mem0-api:8050` (3 places, `mem0-dashboard/nginx.conf`), oauth2-proxy upstream in compose, `scripts/*` defaults. | R (defaults and compose), A (old hostnames resolve through the network alias) |
| 10 | MCP server names and client configs | 0 renames | The MCP name a client shows comes from `MCP_SERVER_NAME` (default `second-brain`, `mem0-mcp/server.py:32`), **not** from the service name; the label `eri-brain` in Claude Code / Pi / Open WebUI / ERI Code configs (SPEC §83, `docs/adr/0005`) is chosen by the client; clients reach the server by **host and published port**, not by container name. The tool prefix and every client config stay valid. Only docs that print an in-network URL or a `docker compose exec mem0-mcp` command change (`docs/deploy/oidc.md`, `docs/install/quickstart.md`, `docs/deploy/README.md`). | K (nothing for clients to do), R in docs |
| 11 | Docs and CLI | 104 files outside the SPEC (`design` 26, `operate` 14, `dev` 14, `benchmarks` 8, `img` 6, `adr`/`deploy`/`guide`/`install` 5 each, `identity` 3, …) + 233 SPEC section files + 4 root docs (`README.md`, `AGENTS.md`, `CONTRIBUTING.md`, `CREDITS.md`, `THIRD_PARTY_NOTICES.md`: 36 lines) | Live docs rewritten. The **233 SPEC section files and `docs/design`, `docs/benchmarks`, `docs/history` are history**: not rewritten (§947.7). `docs/identity/verify.sh` runs `docker exec mem0-dashboard` / `mem0-api` and is code, so it is renamed. The `eri` CLI (`eri-pi/`, 8 files) only mentions the names in comments and the activity labels (`activity.ts`, `header.ts`, `queri.ts`: «mem0+rag» is a **source tag** in tool logs, §947.4). | R live docs; K history |
| 12 | Tests | 30 files in `tests/` + 43 in `mem0-api/tests` + `mem0-mcp/tests`, `mem0-ingest/test_*.py`, `mem0-dashboard/tests`, `brain-assist/tests` (`notes_mem0.py` and test names such as `test_mem0_down…`) | Fixtures that name the services (`test_compose_exposure.py`, `test_compose_hardening.py`, `test_image_catalog.py`, `test_install_first_run.py`, `test_secure_defaults.py`, `test_models_profile.py`, `test_host_env_scripts.py`); `tests/mem0_api_source.py` (loads the folder by path). Python identifiers such as `self.mem0`, `_mem0_history_handle`, `test_mem0_down_*` talk about the memory layer, not the service. | R paths and service names; K identifiers (library-removal change) |
| 13 | Dashboard | 95 files / 156 lines (inside the folder) | `nginx.conf` upstreams (3 + comments), `js/` comments that point at paths, the dashboard test suite's paths, i18n comment keys. Pages never show the service name to the user. | R |
| 14 | brain-assist | 201 files / 536 lines | the biggest consumer: `MEM0_API` (4 files), the `self.mem0` client object and `mem0_*` helpers (the HTTP client to the API), prompts/comments, 200+ test files that mention the service in a name or a docstring. Compose gives it `MEM0_API: http://mem0-api:8050`. | R the env var (A), K Python identifiers |
| 15 | Other services | `packages` 81 files (`brain_core`: comments, migrations text, `db/README.md`), `eri-rag-api` 6, `eri-coding-mcp` 3 (`MEM0_API_URL`, 7 hits), `noop-bridge` 4, `shared` 3, `code-runner` 2, `code-docker-proxy` 2, `vdirsyncer` 1, `weblate` 1, `models` 1 | mostly comments; the real ones are `MEM0_API_URL`/`MEM0_API` defaults and `shared/*` constants | R (A for env) |
| 16 | Android / iOS / desktop | 26 files under `apps/` | **No client calls a service by name.** All hits are Kotlin/Rust comments («proxy of mem0-api `/v1/today`», «mirrors `mem0-dashboard/js/...`») and the tool-log source string `mem0+rag`, plus the `eri-brain` app identity. | R comments only, in the folder-move slice. No app release needed |
| 17 | Scripts and cron | 50 files / 184 lines under `scripts/` | `docker exec` helpers and the host scripts that default `MEM0_API_URL`, `MEM0_API_CONTAINER`, `MEM0_PG_CONTAINER`; the consolidation / digest / backfill scripts call `http://mem0-api:8050`; `host/alert-rules.example.yml`; `lock-requirements.sh`, `migrate-down.sh`, `db-migration-rehearsal.sh` (service names). Host crontabs and Grafana/Prometheus job names live **outside** the repository (the repository has no scrape config; the example alert rules use the metrics of #8). | R scripts; operator checklist for host files |
| 18 | Postgres and data | 73 files for `mem0_memories`, 6 for `postgresql16-mem0` | see §947.4 | K |

#### 947.2.1 Environment variables

| Variable | Used by | Decision |
|---|---|---|
| `MEM0_API` (61 hits: compose of brain-assist and contacts, vdirsyncer, scripts) and `MEM0_API_URL` (eri-coding-mcp, mem0-mcp, mem0-ingest, noop-bridge, `shared`, `install/harden_token.py`) | **two names for one thing**: the base URL of the API | **New `ERI_BRAIN_API_URL`**. Read order: `ERI_BRAIN_API_URL`, then `MEM0_API_URL`, then `MEM0_API`, then the default. The old two stay accepted for **three releases** (A), print one deprecation line at start when only an old one is set. Default value changes from `http://mem0-api:8050` to `http://eri-brain-api:8050` **only in the slice that renames the service** (§947.6 S4). |
| `MEM0_API_CONTAINER`, `MEM0_PG_CONTAINER` (host scripts: the container name for `docker exec`) | `scripts/relabel-ownership.py`, `scripts/_secrets.py` | New `ERI_BRAIN_API_CONTAINER`, `ERI_POSTGRES_CONTAINER`; old read as fallback (A). Docker network aliases do **not** apply to `docker exec <name>`: this is the one place where an old install must set the variable if its container keeps the old name. |
| `MEM0_MCP_PORT`, `MEM0_MCP_OAUTH_PORT` (internal listen ports of the MCP server), `SB_MEM0_MCP_PORT`, `SB_MEM0_MCP_OAUTH_PORT` (published ports in `.env`) | `mem0-mcp`, compose, `.env.*` | New `SB_BRAIN_MCP_PORT`, `SB_BRAIN_MCP_OAUTH_PORT`, `BRAIN_MCP_PORT`, `BRAIN_MCP_OAUTH_PORT`; old read as fallback (A). **The published port numbers do not change**, so no client or reverse-proxy entry moves. |
| `MEM0_TECH_TERMS` | `mem0-api/mem0api/models.py` (ERI's own list of technical terms) | New `ERI_TECH_TERMS`, old read (A). |
| `MEM0_TELEMETRY` | set to `False` by `mem0-api/mem0api/__init__.py` | **K.** It is the library's own switch; it goes away with the library. |
| `POSTGRES_USER=mem0`, `POSTGRES_DB=mem0` | compose, `.env*`, `brain_core`, scripts | **K** (data, §947.4). Defaults stay `mem0` for existing and for new installs until the data migration, if ever. |
| `MCP_SERVER_NAME` (default `second-brain`), `RAG_API_URL`, `RAG_UPSTREAM` | – | Unchanged. `RAG_UPSTREAM` is the dashboard's variable for the **RAG** upstream. |
| `OPS_RAG_CONTAINER`-style variables that name a container | brain-assist | Unchanged: they name other services. |

A helper `brain_core.compat_env.get(new, *old, default=...)` implements the read order in one place (and the deprecation line), so no service open-codes it. `scripts/env-audit.py --write` regenerates `.env.full` and `docs/operate/env-reference.md` (CI runs `--check`) lists the new names and a «deprecated aliases» section.

### 947.3 Compatibility layer

1. **Old hostnames.** Every renamed service gets `networks: default: aliases: [<old name>]` in `docker-compose.yml` (and in the dev / models / contacts overlays). Old URLs inside the stack and in operators' sibling stacks that joined the network keep resolving. Kept for **three releases** after the compose switch. Cost: none at runtime; one more name to remember.
2. **Old container names.** `docker exec mem0-api`, `docker logs mem0-dashboard` and the like are not covered by network aliases (a container name is not a DNS alias). The compose does not set `container_name` today, so what the operator types is the Compose-generated name; the **installer prints the new names** after the switch, `docs/operate/upgrade.md` §8 lists the commands that change, and `ERI_*_CONTAINER` (above) covers host scripts. This limit is stated, not hidden.
3. **Old image names.** The publish workflow **publishes both** package names for **two release cycles** (the new name is the primary; the old tags are created by retagging the same digest, `docker buildx imagetools create`, so there is no second build and no second scan): `eri/mem0-api` and `eri/eri-brain-api` hold the same digest. After the two cycles the old packages stop receiving tags and are **not deleted** (same rule as the earlier renamed images, `docs/operate/upgrade.md` §7): an install pinned to an old `sha-` tag keeps working. Cost: the retag step is a few seconds; GHCR keeps four more packages (visibility must be public like the others, `docs/dev/going-public.md` D5). The alternative «redirect docs only» was rejected: a `docker compose pull` on an install that has not yet switched would fail the day the old packages stop being updated, with no hint.
4. **Old env vars:** §947.2.1, three releases, one deprecation line.
5. **Old metric names:** dual emission, two releases.
6. **Old dashboard / MCP / API paths:** unchanged. No URL path contains a service name, so no redirect is needed.

### 947.4 What keeps the old name on purpose (data names)

The owner's decision: **database, role, tables, volumes are not renamed.** A rename of data is a separate, riskier migration (it touches every backup, every restore drill, every operator's scripts and the library's own bookkeeping) and is not needed for the goal, which is that the **names users type and read** are right.

Left with the old name:
- database `mem0` and role `mem0` (`POSTGRES_DB`, `POSTGRES_USER` defaults, `.env.example`, `docs/deploy/backup-restore.md`);
- tables `mem0_memories` and `mem0migrations`: created **at runtime by the library** (collection name `mem0_memories`, `0001_baseline.sql` says so); 73 files name `mem0_memories` (mem0-api 43, docs 11, `brain_core` 8, scripts 7, tests 4): the restore drill (`scripts/restore-drill.sh`) and the backup verification check it by name;
- the host-side container name `postgresql16-mem0` of an operator who has one (6 files; in this repository the database service is just `postgres`);
- named volumes (`postgres-data`, `wiki`, `kuzu`, `markdown`, `hf-cache`…) contain no `mem0` today, so the service rename does not touch them; Compose names volumes after the project and the volume key, not the service, so **`docker compose up` on the renamed file reuses the same volumes**;
- the tool-log source tag `mem0+rag` (a field of the tool log the apps parse; not a service name);
- ids already stored in the database and the registry;
- Python identifiers that name the memory layer (`self.mem0`, `_mem0_history_handle`, `mem0_*` test names), `mem0ai` in `requirements*.lock`, `MEM0_TELEMETRY`, `CREDITS.md` / `THIRD_PARTY_NOTICES.md`: they belong to the library and go with its removal.

Why this is acceptable: none of them is a service name; they are not in a URL, a hostname, a compose service, an image, a port or an MCP tool name. An outside user sees them only in the database, which they rarely open. When the library is removed, a later spec may rename `mem0_memories` with a reversible migration as 0026 did for the RAG table; that decision is not made here.

### 947.5 Safe production switch (running install)

Design goals: data untouched, one short outage, rollback in one command, rehearsed first.

**Pre-flight (read-only), `bash install/upgrade.sh --check-names`:**
1. lists containers of the project and reports which services still have old names;
2. fails if a container named `eri-dashboard`, `eri-brain-api`, `eri-brain-ingest` or `eri-brain-mcp` already exists **outside** the project;
3. greps the operator's `.env` and the project's override files for the old env vars and old hostnames and prints what will keep working through aliases and what needs a manual edit (host scripts, reverse-proxy upstreams, Prometheus rules);
4. checks the free disk for the extra images, that a database dump of today exists (the §4 backup of `upgrade.md`; the check is on the file, not a promise).

**Ordering** (consumers keep working at every step because the old names are aliases):
1. `git pull` / checkout the release that contains S4 (§947.6); `bash install/upgrade.sh` pins `SB_TAG` as today. `.env.pre-upgrade` is kept.
2. `docker compose pull` (new image names; nothing stops yet).
3. `docker compose up -d --remove-orphans` with the new compose. Compose creates `eri-brain-api` first (the others `depends_on` it with `service_healthy`), then `eri-brain-mcp`, `eri-dashboard`, `eri-brain-ingest`, and brain-assist, which reads `ERI_BRAIN_API_URL` from the compose. The old containers are orphans and are removed. **Ports 8050, the MCP port and 8769/8770 are the same**, so the old container must be gone before the new one binds: Compose stops orphans only at the end, so the script runs `docker compose stop mem0-api mem0-ingest mem0-mcp mem0-dashboard` (old names, ignoring «no such service») **before** step 3 and `docker compose rm -f` for the same names after. Database and volumes are not named, not stopped, not recreated (`postgres` is not touched).
4. `install/smoke.py` (the same smoke the installer runs) from inside `eri-brain-api`, the dashboard's `/api/v1/stats` through its own proxy, an MCP `initialize` against the published MCP port, brain-assist `/health` and one authenticated chat turn.
5. Host edits (operator, from the checklist in `docs/operate/upgrade.md` §8, same format as `rename-rag-table.md`: file, line, edit, `.bak` copy first): `docker exec` names, crontab lines, Prometheus job labels and alert rules (metrics keep the old names for two releases, so nothing breaks this day), a reverse proxy that points at a service name rather than a published port.

**Rehearsal on a throwaway stack** (required before touching production; scripted as `scripts/rename-rehearsal.sh`, modelled on `db-migration-rehearsal.sh`): a second Compose project name (`COMPOSE_PROJECT_NAME=eri-rehearsal`), published ports shifted by an env override, the **previous** release brought up with the install-smoke profile and some demo data (`install/demo.sh`), then the exact switch of steps 1-4 applied, then the checks of step 4 plus «the old hostnames still resolve from a sibling container» (`getent hosts mem0-api`), «`docker volume ls` shows the same volumes and the row counts of `mem0_memories` and the RAG table are equal before and after», and finally the rollback below. It never reads a production volume.

**Rollback in one command**: `bash install/upgrade.sh --rollback` restores `.env.pre-upgrade` (previous `SB_TAG`) and the previous compose file (copied to `docker-compose.yml.pre-rename` by step 1), then runs `docker compose up -d --remove-orphans`, i.e. the reverse of step 3. The old images are still on the host (pull never deletes them) and the old tags keep being published (§947.3.3), so this works without network access to a registry beyond the already pulled layers. No database step exists in either direction, so there is nothing to restore; the dump of the pre-flight is there for the unrelated case.

Failure modes the script checks and refuses on: a port still held by a non-project container; an old service still running when its replacement is about to bind; `ERI_BRAIN_API_URL` and `MEM0_API_URL` set to different values (it prints both and stops).

### 947.6 Migration of existing installs and the slices

**Existing installs** need no hand edit when they follow `install/upgrade.sh`: it detects old names (`docker compose ps --format` shows `mem0-*` services, or `.env` contains an old variable), prints the plan, rewrites `.env` **in place with a copy** (`.env.pre-upgrade`): `MEM0_API[_URL]=…` becomes `ERI_BRAIN_API_URL=…`, `SB_MEM0_MCP_PORT` becomes `SB_BRAIN_MCP_PORT`, same values, and then does §947.5. `install.sh` on an existing directory refuses to continue with old service names and points to `upgrade.sh` instead of silently starting a second set of services. A new install only ever sees the new names.

Slices (each a small PR, mergeable alone, tests green, behaviour-neutral until S4):

| Slice | Content | Depends on |
|---|---|---|
| **S0** | This spec. | – |
| **S1** | *Expand.* `brain_core.compat_env`, the new env names read before the old, dual metric emission, forward aliases `eri-brain-*` / `eri-dashboard` on the **current** services, the grep test (§947.7) with a baseline of today's hits, `upgrade.sh --check-names`. Nothing renamed; the new names already resolve. | S0 |
| **S2** | *Images.* `.github/images.json` and the compose `image:` lines use the new package names; `publish.yml`/`images.yml`/`images-arm64.yml` publish both names (retag); `image-smoke.sh` and the catalogue tests; `docs/install/images.md`. Build contexts stay `mem0-*/` for now (the catalogue already has a `dockerfile` key per entry for images whose Dockerfile is not `<name>/Dockerfile`). | S1 |
| **S3** | *Folders and package.* `git mv` of the four folders and `mem0api` → `brain_api`, scripted codemod (a committed `scripts/rename-codemod.py`, re-runnable so a conflicting PR can re-apply it), CI path lists and baselines, dev compose mounts, CODEOWNERS. Done in a merge window (open PRs touching the folders are asked to merge first) because 959 files move. | S2 |
| **S4** | *Compose switch.* Service names, `depends_on`, upstreams, defaults to the new URLs, old names as `aliases`, installer lists, `install/upgrade.sh` conversion and `--rollback`, `rename-rehearsal.sh`, install-smoke expectations; operator checklist `docs/operate/upgrade.md` §8. **This is the release operators act on.** | S3 |
| **S5** | *Docs and CLI.* Live docs, README, `AGENTS.md` repo map and service table, comments in apps and the `eri` CLI; the compatibility list (§947.7) is finalised. | S4 |
| **S6** | *Contract.* After three releases: remove the network aliases, the old env fallbacks, the old metric names; after two release cycles stop publishing the old package names. The grep test baseline for the compat list becomes empty. | S5 + 3 releases |

S1 and S2 can be developed in parallel; S3 must follow S2 because it touches the files S2 edits.

### 947.7 Tests

1. **Old-name grep test** (`tests/test_old_service_names.py`, in the fast gate beside `word-guard`): fails on any tracked file containing `mem0-(api|ingest|mcp|dashboard)`, `mem0api`, `MEM0_API`, `SB_MEM0`, `postgresql16-mem0` **outside an explicit compat list**: the compat modules (`compat_env`, the alias lines of compose, the dual-metric code, `install/upgrade.sh`), `docs/history/**`, the SPEC section files numbered below 947 (they describe what existed then), this file, `docs/operate/upgrade.md` §8, `docs/design/` and `docs/benchmarks/` (dated records). A baseline file that only shrinks, as `word-guard-baseline.txt` does, carries today's hits until S5. The data names of §947.4 are a second, explicit allowlist with a one-line reason each.
2. **Compose validation:** `docker compose config` for the default and for each overlay/profile combination in CI (`-f` pairs: dev, models, contacts, code; profiles `auth`, `rerank`, `code`, `chef`, `finance`, `health`, `browser`, `attachments`) must succeed; a test parses the rendered config and asserts: the four new service names exist, each carries its old name as an alias (until S6), every `depends_on` and every `http://<service>:` URL in env targets an existing service or alias, no volume name changed (a snapshot of `volumes:` keys), published ports unchanged.
3. **Catalogue consistency:** `test_image_catalog.py` extended: every `images.json` name has a folder with a Dockerfile, a compose service or an explicit reason, and (S2-S5) the dual-publish list matches the catalogue.
4. **Env compat:** unit tests of `compat_env` (new wins, old works, both different = error, deprecation line once); `scripts/env-audit.py --check` covers the new names.
5. **install.sh / upgrade.sh smoke** in `install-smoke.yml`: a fresh install on the new names (the existing smoke with the new service list), and an **upgrade job**: bring up the previous release's compose with a seeded database, run `upgrade.sh --yes`, assert the smoke, the unchanged volumes and row counts, and that `getent hosts mem0-api` still answers; then `upgrade.sh --rollback` and the smoke again. The job runs on S4 and on every PR touching `install/` or the compose files.
6. The existing suites run unchanged except for paths; `ruff`, `node --test`, `prompt-language-check`, `server-texts-check` and their baselines are updated mechanically by the S3 codemod, and `scripts/precheck.sh` must stay green.

### 947.8 Not done on purpose

- No rename of the database, role, tables, volumes (§947.4). No migration SQL.
- The library is **not** removed here; `self.mem0`, `mem0ai`, `MEM0_TELEMETRY`, the `mem0+rag` tool-log tag and the `mem0_*` identifiers wait for that change.
- No rewrite of the 233 older SPEC sections, `docs/design`, `docs/benchmarks`, `docs/history`: they describe what existed on their date. (`docs/history/rename.md` gets a section for this rename in S5.)
- No change to MCP tool names, the MCP server name (`MCP_SERVER_NAME`), API paths, published ports, the dashboard's URLs, the apps' contracts or any app release.
- No rename of `brain-mcp-oauth`, `coding-mcp-oauth`, `brain-auth`, `brain-assist`, `eri-rag-api`, `eri-coding-mcp`.
- No `container_name` is introduced to keep `docker exec` working: it would pin names for every operator and break two projects on one host.
- No deletion of the old GHCR packages.
- No change to files on an operator's host; the repository only provides the checklist and a read-only check.

### 947.9 Owner decisions (2026-12-15: dashboard = `eri-dashboard`; Python package = `brain_api`; no outside install pulled the old names yet, so the compatibility window is the SHORTEST one: network aliases and env fallbacks for 1 release, and NO dual publishing of the old image names; the owner asked to do the rename fast)

1. **Dashboard name:** `eri-dashboard` (recommended: it serves Chat and Code as well, and the window name already says so) or `eri-brain-dashboard` (symmetry with the other three). Default: `eri-dashboard`.
2. **How long the compatibility lasts:** three releases for network aliases and env fallbacks, two release cycles for the old image names (recommended; the cost is carrying a retag step and four extra packages). Shorter is possible if no outside install exists yet, which would let S6 follow S4 closely.
3. **Python package name:** `brain_api` (recommended: it parallels `brain_core`, no collision) or `eri_brain_api`. Internal only; either is a mechanical codemod in S3.
