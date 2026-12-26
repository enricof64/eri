# ERI architecture: a map for new contributors

ERI is large: hundreds of numbered spec sections, a handful of Python services, three client
families (Android/iOS apps, a desktop shell, a terminal CLI) and a web dashboard. This page is the
**map**. It tells you what lives where, how the pieces talk, how they authenticate, what is stable
and which files you will end up reading first. It does not replace the detailed pages it links to.

> **Last verified against** `main` at commit `eec48c33e` (2026-12-18): compose files, `packages/brain_core/modules.py`,
> `eri-core/`, `eri-mcp/`, `brain-assist/assist/` and SPEC §950. If a statement here is wrong, the code wins and
> a pull request against this page is a good first contribution ([good-first-issues](dev/good-first-issues.md)).

Two short explainers, one diagram and a numbered request each:

- **[Memory layer only, through MCP](how-it-works/memory-via-mcp.md)**: what runs, what a client sends, where the data lives, how auth works. No assistant.
- **[The full stack, end to end](how-it-works/full-stack.md)**: core, assistant, add-ons and apps.

Reading order for a newcomer: this page, then [`dev/getting-started.md`](dev/getting-started.md), then
[`AGENTS.md`](../AGENTS.md) (hard rules), then the guide for the part you touch in [`dev/`](dev/README.md).
The step-by-step chat turn is in [`dev/architecture.md`](dev/architecture.md). The reasons behind the design
are in the [Architecture FAQ](ARCHITECTURE-FAQ.md).

## 1. Three classes

| Class | What it is | Services | How it is switched |
|---|---|---|---|
| **Core** (the memory layer) | memories, journal, documents, hybrid search, users, tokens and scopes, the dashboard, and the two MCP servers. Always there; it has no module entry | `postgres`, then either `eri-core` (roles `api`, `rag`, `dashboard`, `mcp`) or the four per-service containers; `eri-brain-ingest` for documents | `./install.sh --profile memory` installs only this |
| **Assistant** | `brain-assist`: chat, voice, agents, approvals, tasks, schedules, history, ERI Code API, push, and the gateway the apps talk to | `brain-assist` (+ optional `wa-bridge`, `browser-agent`, attachment gate, ERI Code overlay) | `--profile essential` (default) and `full`; absent in `memory` (`ERI_MODULES=memory`) |
| **Add-ons** | optional agents and services that bring a capability and, optionally, dashboard pages | `finance-agent`, `health-agent`, `chef-agent`, your own | `ERI_ADDONS`, `install.sh --add`, compose profiles (section 6) |

**Names you may meet.** "ERI Work" is not a product: it is the projects view of the assistant (module `work`).
ERI Brain is the hub app (it holds the server profile and can share it with ERI Chat, Note and Task; every app
also pairs and runs alone); ERI Chat is the assistant you talk to; `eri` (QuERI) is the terminal.

One table answers "is this feature on": `GET /v1/capabilities` on `eri-brain-api`, computed by
`packages/brain_core/modules.py` (SPEC §950.1). The dashboard, the MCP tool list, erase/export and
brain-assist all read it.

## 2. The stack

```mermaid
flowchart TB
    subgraph clients["Clients"]
        WEB["Browser"]
        APPS["Android / iOS apps<br/>desktop shell, eri CLI"]
        MCPC["MCP clients<br/>Claude Code, Cursor, ..."]
        WA["WhatsApp"]
    end

    subgraph core["Core"]
        DASH["dashboard role<br/>nginx 8769 LAN, 8770 identity"]
        API["api role<br/>eri-brain-api 8050"]
        RAG["rag role<br/>eri-rag-api 8771"]
        MCP["mcp role<br/>eri-mcp 8767 brain, 8768 coding<br/>8777 / 8778 OAuth"]
        ING["eri-brain-ingest<br/>nightly connector import"]
        DB[("postgres<br/>pgvector")]
    end

    subgraph assistant["Assistant"]
        ASSIST["brain-assist 8790<br/>turns, tools, agents, approvals,<br/>history (SQLite in /data)"]
        WAB["wa-bridge"]
    end

    subgraph addons["Add-ons (optional)"]
        AG["finance-agent, health-agent,<br/>chef-agent, your own<br/>manifest at /.well-known/eri-addon.json"]
        EXT["Wealthfolio, Open Wearables, Mealie,<br/>Enable Banking, Powens"]
    end

    LLM["Your OpenAI-compatible endpoint<br/>chat, embeddings, STT, TTS"]

    WEB --> DASH
    APPS -- "Bearer sbmcp_ token" --> ASSIST
    MCPC -- "MCP + Bearer or OAuth" --> MCP
    WA --> WAB --> ASSIST
    DASH -- "/api" --> API
    DASH -- "/rag" --> RAG
    DASH -- "/assist (allowlist)" --> ASSIST
    ASSIST -- "REST, service token" --> API
    ASSIST --> RAG
    MCP -- "REST, service token" --> API
    API --> RAG
    API & RAG --> DB
    ING --> API & RAG
    ASSIST -- "signed X-Brain-Identity" --> AG
    AG --> EXT
    ASSIST & API & RAG & ING --> LLM
```

Sources: `docker-compose.yml`, `docker-compose.core.yml` (roles and aliases), `eri-core/eri_core/roles.py`,
`docker-compose.memory.yml`, `brain-assist/assist/main.py`, `eri-brain-dashboard/nginx.conf`.

What the picture cannot show:

- **Apps talk to brain-assist, not to the core.** Apps call `/v1/assist`, `/v1/assist/ws`, `/v1/app/*`,
  `/v1/history`. brain-assist calls `eri-brain-api` over REST with the service token, **never over MCP**.
  MCP is for outside AI clients.
- **The roles are one container on a new install.** With `--topology core` the four core boxes are roles of
  one image, `eri-core` (a supervisor, `python -m eri_core`); the old names `eri-brain-api`, `eri-rag-api`,
  `eri-brain-dashboard`, `eri-mcp` still resolve on the compose network as aliases. With `--topology split`
  (every install made before 2026-12) they are four containers. `ERI_ROLES=mcp` in a container of its own
  (`--separate-mcp`) is how an internet-facing MCP is run.
- **LiteLLM is not shipped.** `LLM_BASE_URL` in `.env` points at any OpenAI-compatible endpoint. The optional
  `models` overlay can run local models for you.

### Services and ports

Ports are host defaults, bound to `127.0.0.1`; "none" means nothing is published.

| Service | Port | Profile / file | Role |
|---|---|---|---|
| `postgres` (pgvector) | none | base | the only database that matters: memories, chunks, users, tokens, connector credentials (encrypted) |
| `eri-core` | 8050, 8769, 8767, 8768, 8777, 8778 (8771 internal, 8770 never published) | `docker-compose.core.yml` | roles `api`, `rag`, `dashboard`, `mcp` (`ERI_ROLES`, empty = all four); `auth` is an opt-in fifth |
| `eri-brain-api`, `eri-rag-api`, `eri-brain-dashboard`, `eri-mcp` | 8050 / none / 8769 / 8767-8778 | base file; profile `split` when the core overlay is on | the same four, one container each |
| `eri-core-mcp` | 8767, 8768, 8777, 8778 | `docker-compose.core-mcp.yml` | the `mcp` role alone, for exposure |
| `eri-brain-ingest` | none | base; profile `documents` in `memory` | scheduled connector import. **Not a role**: it parses untrusted files (LibreOffice, ffmpeg) |
| `reranker` | none | profile `rerank` | optional cross-encoder, called over HTTP (`RERANK_URL`) |
| `brain-auth` | 4180 | profile `auth` | oauth2-proxy: OIDC login in front of the dashboard |
| `brain-assist` | 8790 (8791 webhook listener) | base; profile `assist` in `memory` | the assistant |
| `finance-agent`, `health-agent`, `chef-agent` | none | profiles `finance`, `health`, `chef` | add-ons (tool servers), experimental |
| `wa-bridge` | none | profile `whatsapp` | WhatsApp linked device (Go) |
| `browser-agent`, `browser-egress` | none | profile `browser` | ERI's headless browser and its vetting proxy |
| `attachment-gate`, `attachment-clamav`, `attachment-freshclam`, `attachment-docker-proxy`, `attachment-sandbox` | none | profiles `attachments`, `attachments-image` | safe handling of inbound mail attachments |
| `searxng`, `radicale` + `caldav`, `gotenberg` | none / 5233 / none | profiles `search`, `calendar`, `convert` | bundled web search, CalDAV server, file-to-PDF (`--profile full`) |
| `code-runner`, `code-docker-proxy`, `code-egress`, `code-sandbox`, `code-hostd` | internal | `docker-compose.code.yml`; `code-image`, `code-host` profiles | ERI Code, experimental |
| `codegraph` | none | profile `code` | code-graph tooling for the Coding MCP |
| `monica`, `monica-db`, `vdirsyncer` | | `docker-compose.contacts.yml` | optional CRM synced with a CardDAV address book |
| `matrix-login-proxy` | | `docker-compose.matrix.yml` | ERI Message (Matrix) support |
| `models`, `speaches` | | `docker-compose.models.yml` (`models`, `voice`) | optional local model server and speech |

Container counts per install (2 for memory on core topology, up to 11 for `full` on split) are kept in one
place: [modular install, Counts](operate/modular-core.md#counts).

## 3. How the pieces talk, and how they authenticate

| From to | Protocol | Credential | Where to read |
|---|---|---|---|
| Browser to dashboard | HTTP. Port **8769** never produces an identity; port **8770** is not published and is reached only by the OIDC proxy, so identity headers are believed only there | OIDC (`brain-auth`) or none (LAN admin) | `eri-brain-dashboard/nginx.conf`, [oidc](deploy/oidc.md), [reverse-proxy](deploy/reverse-proxy.md) |
| Dashboard to services | reverse proxy: `/api` to the API, `/rag` to search, `/assist` to brain-assist. `/assist` is an **explicit allowlist regex**: a new browser-visible endpoint must be added there | `X-Brain-Proxy-Secret` (`BRAIN_PROXY_SECRET`, falls back to `ASSIST_PROXY_SECRET`) plus the e-mail header | `nginx.conf`, [dashboard](dev/dashboard.md) |
| App or CLI to brain-assist | REST `/v1/*`; WebSocket `GET /v1/assist/ws`; SSE for `POST /v1/chat/completions` and the live brain view | `Bearer sbmcp_...` device token (section 4) | SPEC §1, `assist/main.py`, `assist/voice/ws.py` |
| MCP client to `eri-mcp` | MCP streamable-http on `:8767/mcp` (memory) and `:8768/mcp` (coding) | `Bearer sbmcp_...`; or OAuth on `:8777` / `:8778` | [authentication](guide/authentication.md#connecting-an-ai-client) |
| brain-assist, `eri-mcp`, ingest to API and search | REST | service token `BRAIN_REST_TOKEN`, scope `all` on data, never admin | `assist/brain.py`, `shared/rest_auth.py` |
| API and ingest to brain-assist | REST on `/v1/internal/*` | `ASSIST_INTERNAL_TOKEN` (brain-assist reads it as `INTERNAL_TOKEN`: the same value) | `assist/internal.py` |
| host cron and scripts to brain-assist | `POST /v1/internal/jobs/{name}` and `/v1/internal/push/{route}` | `INTERNAL_TOKEN`; push routes are HMAC-signed bodies | `assist/internal.py` |
| brain-assist to add-on | HTTP described by OpenAPI (or MCP); each operation becomes a tool `oapi__<slug>__<operation_id>` | `X-Brain-Identity`: Ed25519 JWS signed by brain-assist, keys at `/v1/broker/jwks`; the add-on's own bearer from `ERI_ADDON_<ID>_TOKEN`; the person's own connector credentials only to servers in `MCP_BROKER_TRUSTED` | `assist/mcp_client/broker.py`, `packages/brain_core/broker.py`, SPEC §32, [tool-servers](dev/tool-servers.md) |
| brain-assist to the model | `chat/completions` (streamed) | `LLM_API_KEY` (`LITELLM_KEY` still works) | `assist/llm.py` |
| brain-assist to `code-runner` | HTTP, internal; SSE for session events | `CODE_RUNNER_TOKEN` | `code-runner/code_runner/api.py` |
| `eri-brain-ingest` to the API | REST; reads each person's connector credentials from `/v1/internal/connections/{service}` | service token | [connectors](dev/connectors.md) |

**Who a request is** is decided by `brain_core.auth` (`packages/brain_core/auth/`), in this order: OIDC
identity header (only with `BRAIN_TRUST_IDENTITY_HEADER=1`, and only from the proxy port), then the admin
token (`X-Admin-Token` = `BRAIN_ADMIN_TOKEN`), then an `sbmcp_` token, then the service token. The identity
beats the admin token on purpose. **What a caller may see** is a separate question answered by scopes
(`packages/brain_core/scopes/`, SPEC §31): isolation is the default, grants (`member`, `reader`) are explicit
and not transitive.

## 4. Keys, tokens and sign-in in one place

| Credential | Held by | Minted where | Verified how | Lifetime and notes |
|---|---|---|---|---|
| **MCP token** `sbmcp_...` | an outside AI client | dashboard, Settings, MCP tokens | `eri-mcp` sends only its SHA-256 to `POST /v1/mcp-tokens/verify`; a verification failure is 503, never a pass | shown **once**, only the hash is stored; scoped to a person; 90 days by default ([hardening](operate/hardening.md)); never makes the caller an admin |
| **Device token** `sbmcp_...` | a phone, the desktop shell or the CLI | **pairing**: the dashboard shows a QR with a one-time `sbpair_` code (5 minutes, single use); the app calls `POST /v1/app/pair` on brain-assist, which forwards it to the API (`eri-brain-api/app_pairing.py`). **Or sign-in**: `POST /v1/auth/exchange` swaps an identity provider's `id_token` for the same token | brain-assist asks the API with the SHA-256, verdict cached 60 s (a revoked token stops within a minute) | up to 365 days; appears in the person's list of connected phones, revocable there. ERI Brain can share its profile with the other ERI apps ("Use the ERI Brain profile"): only apps signed with the same key can ask, and a dialog names the app each time |
| **Provider sign-in** (Pocket ID, Keycloak, any OIDC) | the person | `ERI_AUTH_PROVIDERS` (a list in configuration; Pocket ID is the default). Clients read `GET /v1/auth/providers` | the `id_token` is verified once and mapped to exactly one registered, active, human user; unknown means 403 and nothing is minted | nothing of the provider is stored; ADR 0007, SPEC §94 |
| **OAuth for remote connectors** | a web AI client (a custom connector) | the OAuth listeners of `eri-mcp` (`:8777`, `:8778`), started when `OIDC_ISSUER`, `OIDC_CLIENT_ID` and `BRAIN_MCP_PUBLIC_URL` / `CODING_MCP_PUBLIC_URL` are set | e-mail must be a verified claim, mapped to a registry user; unmapped means 401 | dynamic client registration; publish through a TLS reverse proxy |
| **Admin token** | the operator | `BRAIN_ADMIN_TOKEN` in `.env` | `X-Admin-Token`, constant-time compare | full registry control; off if unset |
| **Service token** | containers | `BRAIN_REST_TOKEN` in `.env`; the API registers it as `internal-services` at start | bearer on `eri-brain-api` and `eri-rag-api` (`REST_AUTH_MODE=enforce` by default) | data scope `all`, `is_admin` false |
| **Internal token** | `eri-brain-api`, ingest and host cron calling brain-assist | `ASSIST_INTERNAL_TOKEN` (same value as brain-assist's `INTERNAL_TOKEN`) | bearer on `/v1/internal/*` | empty means those calls are refused or degrade |
| **Proxy secrets** | the dashboard nginx | `ASSIST_PROXY_SECRET`, `BRAIN_PROXY_SECRET` | `X-Brain-Proxy-Secret` header | only then is `X-Forwarded-Email` believed |
| **Add-on credentials** | an add-on | `ERI_ADDON_<ID>_TOKEN` (or `_TOKEN_FILE`); the add-on's own `<NAME>_BROKER_JWKS` | the add-on checks the signed identity and fails closed (503) without a JWKS | a person's own connector credentials travel only to trusted servers |
| **Connector credentials** | the person | Settings, My connections | AES-256-GCM at rest, key file `CONNECTOR_KEY_FILE` (part of your backup) | the API returns masked copies only |

**Instance settings** (assistant name, voice and STT aliases, default models, time zone and similar) are
resolved as **environment variable, then value saved from the dashboard, then neutral default**
(`packages/brain_core/instance.py`). A variable set in the environment wins, and the dashboard shows that
field as locked and names the variable to remove. Saved values live in `eri-brain-api` (`brain_settings`);
brain-assist refreshes them in the background and seeds the API with what its environment pins. Administrators
switch modules in Settings, Modules (SPEC §837.8); see [modular-core](operate/modular-core.md#switching-a-module-from-settings-spec-8378).

## 5. The abstract seams (providers)

These are the places where ERI deliberately hides *which* store or server a person uses. Adding a provider
means adding a class, not touching the callers.

| Seam | Interface | Implementations today | Notes |
|---|---|---|---|
| Tasks | `TaskBackend` protocol, `brain-assist/assist/tasks/backend.py`; backends register themselves (two files per backend) | CalDAV (default), Vikunja (optional, per person) | ADR 0001, SPEC §36 |
| Notes | selector `brain-assist/assist/notes_backend.py` | Nextcloud Notes, or ERI's own store (`eri-brain-api/notes_store.py`) | the choice is written once per person (SPEC §246) |
| Connectors (ingest) | `Connector` base class, `packages/brain_core/connectors/base.py`; one file per service, discovered automatically; a connector may declare `ingest_sources` | Nextcloud, Paperless, CalDAV, Immich, Monica, SiYuan, `local_folder`, ... | add-ons can ship connectors in `ERI_EXTRA_CONNECTORS` |
| Standard providers | CalDAV, CardDAV, WebDAV, IMAP/SMTP, S3 | CalDAV and IMAP/SMTP are free of any product; files, contacts and agent backups are still tied to Nextcloud or Monica | design map in SPEC §784 |
| Models | any OpenAI-compatible endpoint | LiteLLM, llama.cpp, a cloud API | `assist/model_registry.py` |
| Tool servers and add-ons | OpenAPI or MCP + signed identity + manifest | `finance-agent`, `health-agent`, `chef-agent`, `integrations/broker-example/` | section 6 |
| Sign-in | pluggable provider for apps and CLI | OIDC (device grant, PKCE) or a pasted pairing code; `ERI_AUTH_PLUGINS` for non-OIDC | ADR 0007 |

## 6. Modules and add-ons

**Modules** are feature areas a dashboard tab, a settings card, an MCP tool group or a router belongs to
(`finance`, `health`, `crm`, `map`, `news`, `wiki`, `mail`, `crews`, `work`, `tasks`, `needs_you`, `tarot`, `ops`,
plus `assist`). Memory, documents, search, journal and the graph are core and have no entry. For each module,
`brain_core.modules.resolve` applies the first rule that fits:

1. an add-on that declares the capability is registered and answers: **on** (`addon`);
2. `ERI_MODULES` is a list that names it: on (`env`);
3. a configuration signal says so (a URL or flag is set or unset, or a saved admin toggle): that (`config`, `stored`);
4. `ERI_MODULES` is a list that does not name it: off (`env`);
5. otherwise on (`default`).

An install that sets nothing shows everything, as before. `ERI_MODULES=memory` is the memory profile's switch.

**The add-on contract** (SPEC §950.4). An add-on serves `GET /.well-known/eri-addon.json`, unauthenticated and
at most 256 KiB: `schema`, `id`, `name`, `version`, `kind` (`agent` or `infra`), `transport` (OpenAPI or MCP),
`tools`, `capabilities`, `needs`, `pages` and optional `hooks`. The operator registers it in the environment of
`eri-brain-api` and `brain-assist`: `ERI_ADDONS=finance,health` plus `ERI_ADDON_<ID>_URL` and
`ERI_ADDON_<ID>_TOKEN`, or with `./install.sh --add NAME --addon-url URL [--addon-token-file F]`, which writes
the registry and starts nothing. The reader (`brain_core.addons.fetch`) caches 60 s, times out at 3 s and shows
a dead add-on as `ok: false` without breaking anything. The manifest adds capabilities and pages; **tool
registration is still `integrations/*/scripts/register.py`** plus `MCP_BROKER_TRUSTED`. The `erase` and `export`
hook names are reserved and not called yet.

**What each packaged agent really is today** (read from the code):

| Agent | Add-on service | Capability and page | What it wraps (external) | Also in the core or brain-assist |
|---|---|---|---|---|
| **Finance** | `finance-agent` (profile `finance`) | `finance`, page `finanza` | Wealthfolio (wrapper mode, per person's own connector); in **native** mode (off by default) its own `finance` schema in Postgres fed by Enable Banking or Powens, with statement import and an optional raw ledger | brain-assist has a **built-in finance module** (routers and tools) loaded only when `FINANCE_VIEW_ENABLED` is on or `ERI_MODULES` names `finance`; it forwards the screens' GETs (`/v1/finance/view/*`) to `finance-agent` with the caller's signed identity, so **the screens never talk to the add-on directly**. The core API keeps a **legacy feed** (`/v1/finance/overview`, the finance layer of `/v1/ask`) behind `ERI_LEGACY_FEEDS` (`auto`, `on`, `off`; off on a fresh install) |
| **Health** | `health-agent` (profile `health`) | `health`, page `salute` | Open Wearables | legacy `/v1/health/wearables` behind the same `ERI_LEGACY_FEEDS`; location (`/v1/location/*`, `where_am_i`) stays in the core |
| **Chef** | `chef-agent` (profile `chef`) | `chef`, no page | Mealie | none |

Banking and market data providers, Wealthfolio, Open Wearables and Mealie are **third-party services you run
or subscribe to**; ERI ships only the wrapper code and never sees bank credentials. A host-side workflow that
used to feed a raw transactions table is a separate legacy input that the native finance mode replaces:
[finance cutover](operate/finance-cutover.md), [legacy core feeds](operate/legacy-core-feeds.md),
[native finance](operate/finance-native.md). Everything finance, health and chef is **experimental**.

The other optional modules (`mail`, `crews`, `needs_you`, `wiki`, `tasks`, `work`, ...) are built into
brain-assist or the core and answer 404 when off; some toggles only hide UI and are not a security control
([modular-core](operate/modular-core.md#switching-a-module-from-settings-spec-8378)).

## 7. Request flows

**Ingest.** `eri-brain-ingest` runs one cycle a night (`INGEST_HOUR`, default 01:00). For each person it reads their connector credentials from `eri-brain-api`
(`/v1/internal/connections/{service}`), lists and fetches documents (scans go through the OCR proxy when
`OCR_PROXY_URL` is set), optionally distils facts, writes chunks through `eri-rag-api` into pgvector and
mirrors every document as Markdown with front matter. Sources come from the connector registry. A document is
owned by the credential holder or by a routing rule for shared connectors.

**Search.** `POST /v1/ask` on `eri-brain-api` (`brain_api/ask.py`) fans one query across memories, documents,
coding sessions, journal and the other layers the install has. Documents go to `eri-rag-api`: pgvector cosine
plus Postgres full-text (`websearch_to_tsquery`), merged with Reciprocal Rank Fusion, then an optional
cross-encoder rerank when `RERANK_URL` is set. Embeddings must be 1024-dimensional (bge-m3 is the reference);
the model is chosen once.

**Chat turn** (app, web or CLI): the sequence diagram at the end of this page. brain-assist authenticates a `Principal`, picks tools, optionally
prefetches memories, loops LLM and tools up to `MAX_STEPS`, and never lets a write run unattended: a built-in
write returns a draft plus `confirm_id`, an external write creates a phone approval. Device tools suspend the
turn until the app sends `action_result`. History is stored in brain-assist's SQLite under `/data`. Step by
step: [`dev/architecture.md`](dev/architecture.md#one-chat-turn-through-brain-assist).

**Proactive agents and Crews.** Agents can react to mail, events and webhooks (`assist/proactive/`). They start
in shadow mode (they log what they would do), a storm guard caps triggers, and anything that writes or sends
waits for an approval card. Crews (`assist/crews/`, experimental) put several agents on one goal. Scheduled
work runs in brain-assist's own scheduler; system jobs (briefing, news, birthdays) are launched by host cron
through `POST /v1/internal/jobs/{name}` with `INTERNAL_TOKEN`
([notifications](operate/notifications.md)).

**Push.** Everything pushed to a person goes through one function, `notify()`. On Android it is UnifiedPush:
the phone's distributor (the reference is ntfy) hands the app an endpoint, the app registers it
(`POST /v1/app/push/register`), and brain-assist POSTs to it (only endpoints under `NTFY_PUBLIC_BASE` are
accepted). On iPhone it is APNs ([apns-setup](operate/apns-setup.md)), off until configured.

**ERI Code** (opt-in overlay `docker-compose.code.yml`, experimental). brain-assist's ERI Code API
(`assist/code/`) asks `code-runner` (`CODE_RUNNER_TOKEN`) to open a session on a project folder. The runner
makes a worktree and starts a `code-sandbox` container **through `code-docker-proxy`**, the only holder of the
Docker socket, with allowlisted calls. The sandbox reaches the model only through `code-egress`, which holds the
real key. Approvals come from the phone. Server-level access (`host_*` tools) exists only with
`--profile code-host` (`code-hostd`) and every mutating step asks for approval.

```mermaid
flowchart LR
    A["brain-assist<br/>ERI Code API"] -- "CODE_RUNNER_TOKEN" --> R["code-runner"]
    R --> P["code-docker-proxy<br/>only docker.sock holder"]
    P --> S["code-sandbox<br/>one per prompt"]
    S --> E["code-egress<br/>holds the model key"]
    E --> L["model endpoint"]
    R -. "unix socket,<br/>phone approval per step" .-> H["code-hostd<br/>profile code-host, off"]
```

**Attachment sandbox** (profile `attachments`, SPEC design [2026-12-06](design/2026-12-06-mail-attachment-sandbox.md)).
An inbound mail attachment never reaches the agent as a file: `attachment-gate` quarantines it, ClamAV scans
it, and a one-shot `attachment-sandbox` container (no network, read-only, no capabilities) opens it and returns
text. The gate and the scanner sit on an `internal` network; brain-assist joins it to call the gate, and the
Docker endpoint is a restricted proxy, never the raw socket.

**How apps reach the server.** Android and iOS apps, the desktop shell and the CLI all hold a device token and
call brain-assist through your reverse proxy (REST, WebSocket, SSE). The browser goes through the dashboard
nginx, which forwards `/assist/` with the verified e-mail and `X-Brain-Proxy-Secret` and holds no token for the
person. `eri login <server>` stores a token for the CLI (ERI models through `/v1/code/llm/v1`, memory, sync); `eri login --local` also works against a local
OpenAI-compatible endpoint with no server. The phone's offline mode needs no server
(`apps/eri-cli/cli/README.md`).

## 8. Folder by folder

Reviewers are listed in `.github/CODEOWNERS` (one maintainer today). "Contract" below means the document to read before changing
that area. Questions go through issues and pull request comments; GitHub
Discussions are off at the start.

### Server

| Path | What it contains | Contract / guide |
|---|---|---|
| `brain-assist/` | The assistant server (FastAPI, **one uvicorn worker** because sessions live in memory). `assist/main.py` registers ~100 routers; `assist/orchestrator.py` + `assist/orchestration/` run a turn; `assist/tools/` are built-in tools; `assist/agents/`, `presets/` are agents; `assist/mcp_client/` talks to MCP/OpenAPI tool servers; `assist/tasks/` and `assist/notes_backend.py` are the provider seams (section 4); `assist/code/` is the ERI Code API; `assist/history/`, `approvals*`, `ws.py`, `openai_compat.py` | `docs/brain-assist/SPEC.md`, `docs/dev/brain-assist-tools-and-agents.md` |
| `eri-core/` | The single-image alternative to the four core services: `eri_core/` is a stdlib-only supervisor and the role table (`api`, `rag`, `dashboard`, `mcp`, opt-in `auth`) | `docs/operate/modular-core.md`, SPEC §950.11 |
| `eri-brain-api/` | Main REST API: people, tokens, scopes, memories, journal, `/v1/ask`, notes store (`notes_store.py`), project registry, tickets | `docs/dev/architecture.md` |
| `eri-brain-ingest/` | Scheduled import of every connector into RAG and memories (`ingest.py`, `ingest_core/sources/`) | `docs/dev/connectors.md` |
| `eri-rag-api/` | Document search: chunking, pgvector + full-text, Reciprocal Rank Fusion, reranker | |
| `eri-brain-mcp/`, `eri-coding-mcp/`, `eri-mcp/` | MCP servers (FastMCP) for personal memory, and for coding sessions + the code graph; `eri-mcp/` is the image and the entrypoint (`python -m eri_mcp`) that runs both in one process, with up to four listeners (bearer and OAuth) | `docs/operate/modular-core.md`, SPEC §950.7 |
| `packages/brain_core/` | Shared library: `auth/`, `scopes/`, `connectors/` (one file per service, no registry to edit), `broker.py`, `connector_crypto.py`, `db/migrations/` (+ `rollback/`), `retrieval/`, `facts/`. **Libraries must not import services** | `packages/README.md`, `connectors/CONTRIBUTING.md` |
| `shared/` | Modules copied into several images (`rest_auth.py`, `brain_auth.py`, `brain_oauth.py`) and `board-golden/` (a fixture read by Python, JS and Kotlin) | |
| `integrations/{mealie,wealthfolio,open-wearables}/` | The **add-ons**: OpenAPI tool servers (`server/`, each serving `/.well-known/eri-addon.json` from `addon.py`) behind the Chef, Finance and Health agents (experimental), with `scripts/register.py` and the agent preset | `docs/dev/tool-servers.md`, `docs/dev/integration-contract.md` |
| `attachment-gate/`, `attachment-sandbox/` | The inbound mail attachment sandbox (gate, one-shot opener) | `docs/design/2026-12-06-mail-attachment-sandbox.md` |
| `code-runner/`, `code-sandbox/`, `code-docker-proxy/` | ERI Code: session runner and policy, the per-prompt sandbox image (with `pi-advisor/`), the Docker API allowlist proxy | ADR 0004, 0005, SPEC §25, §27 |
| `browser-agent/` | ERI's headless browser (Playwright) and its egress proxy | ADR 0009 |
| `wa-bridge/` | WhatsApp linked-device bridge, in **Go** | |
| `matrix-login-proxy/`, `docker-compose.matrix.yml` | Matrix (ERI Message) support overlay | |
| `noop-bridge/`, `vdirsyncer/`, `codegraph/` | Small sidecars and third-party add-ons | `docs/agentmemory.md` |
| `integrations/{hermes,eri-capture,broker-example}/` | Code that runs on *other* hosts or is a template: an optional Hermes memory plugin, the coding-session capture hook, a minimal broker-verifying tool server | `integrations/README.md` |

### Clients

| Path | What it contains | Guide |
|---|---|---|
| `eri-brain-dashboard/` | Web UI: static ES modules, **no build step, no bundler, no CDN**; also the nginx reverse proxy. Tabs in `js/tabs/`, chat in `js/chat/`, strings in `locales/*.json` | `docs/dev/dashboard.md` |
| `apps/brain-android/` | One Gradle build, Kotlin Multiplatform: apps `androidApp` (ERI Brain + Assist), `app-chat`, `app-notes`, `app-tasks`, `app-messaggi` (ERI Message), `app-phone`, iOS entry points `app-ios-*`, and `core/*` libraries | `docs/dev/android.md`, `apps/brain-android/README.md` |
| `apps/brain-ios/` | Swift/Xcode shells around the shared Kotlin core; the Xcode project is **generated** (`generate-xcodeproj.rb`) | `docs/dev/ios-build-ci.md`, `ios-mac-verification.md` |
| `apps/eri-desktop/` | Tauri v2 (Rust) shells that load the pages the server already serves | `apps/eri-desktop/README.md` |
| `apps/eri-cli/` | npm workspace (TypeScript): `core/` is the ERI layer on the Pi agent engine shared by ERI Code and the CLI; `cli/` is the `eri` command (QuERI is its mascot/identity) | `apps/eri-cli/cli/README.md`, ADR 0006, SPEC §93 |

### Repo plumbing

| Path | What it contains |
|---|---|
| `docs/brain-assist/spec/` | The contract: one file per numbered section (`NNNN-slug.md`). `SPEC.md` is only an entry point |
| `docs/adr/` | Architecture decision records (0001 and up) |
| `docs/design/` | Design notes written before big changes |
| `.github/` | Workflows, `images.json` (service to Dockerfile inputs), `android-apps.json`, `scripts/` (gates), pins allowlist, PR template |
| `scripts/` | `precheck.sh`, spec tools (`spec-new.py` ...), i18n and UI linters, migration gate, backups and cron jobs, `privacy-guard/` |
| `tests/` | Repo-level tests for `shared/`, scripts and cross-service rules |
| `i18n/` | Central translation sources (`i18n/src/<lang>/<domain>.json`), config and baseline; Weblate setup in `weblate/` |
| `install/`, `install.sh` | Install, upgrade and hardening scripts, post-install smoke checks |

## 9. Stable and experimental

From the README ("Stable and experimental"): **stable** are memories, documents
and search, journal, tasks, chat and the assistant, the dashboard and the
Android apps. **Experimental**, with APIs and stored data that can change
without a migration path: the Finance, Health and Chef agents, **ERI Code**, and
the phone's offline mode.

How that shows up in the code (check each before relying on it):

- **Compose profiles** gate optional services: `auth`, `attachments`, `attachments-image`, `browser`,
  `calendar`, `chef`, `code`, `convert`, `finance`, `health`, `rerank`, `search`, `whatsapp`, plus
  `models` and `voice` (the models overlay). The overlay files reuse profiles as switches: `split` hides the
  four per-service core containers behind `eri-core`; `assist` and `documents` hide brain-assist and ingest in
  the memory profile; `code-image` and `code-host` belong to ERI Code (the `profiles:` lines of the compose files).
- **Feature flags per instance** are read in `brain-assist/assist/features.py`
  and the settings in `assist/app_settings.py`; the dashboard marks Finance and
  Health with a BETA badge.
- iOS and desktop apps exist but are newer than the Android apps; the iOS build
  is manual in CI (`ios-build.yml`), so "compiles" is all CI proves there.
- Anything that says "Design and plan only, no code" in its SPEC section (for
  example §784) is not implemented.

## 10. Where things are checked

| Thing | Where | Run locally |
|---|---|---|
| Specs | `docs/brain-assist/spec/NNNN-slug.md`; numbering and links checked by `scripts/spec-sections.py`; new sections via `scripts/spec-new.py` (reserves the number on the remote) | `python3 scripts/spec-sections.py` |
| Python tests | `<service>/tests/`, offline by rule; CI file `.github/workflows/tests.yml` | see [getting-started](dev/getting-started.md) |
| Dashboard tests | `eri-brain-dashboard/tests/*.test.mjs` | `node --test eri-brain-dashboard/tests/*.test.mjs` |
| Gates (fast CI) | `.github/workflows/checks.yml`: gitleaks, licences, pins (`pin-check.py`), commit hygiene (`commit-check.py`), SPEC folder, runner guard, prompt-language check, migrations gate | `scripts/precheck.sh` |
| Ratchets (counts that may only go down) | `scripts/ui-lint-baseline.json` (dashboard), `i18n/baseline.json`, the Android `NoHardCodedStringsTest` | `node scripts/ui-lint.mjs`, `node scripts/i18n-check.mjs` |
| privacy-guard | `scripts/privacy-guard/`, `.privacy-guard.json`, `.github/workflows/privacy.yml` | in `precheck.sh` |
| i18n | `node scripts/i18n-lint.mjs`, `i18n-check.mjs`; guide `docs/i18n.md` | |
| Runner guard | `.github/scripts/runner-guard-check.py`: every `runs-on` has the fork fallback, no `pull_request_target`, no literal `self-hosted` | in `precheck.sh` |
| Image catalog | `.github/images.json` (a Dockerfile `COPY` missing here fails `tests/test_image_catalog.py`) | |

## 11. The ten "hot" files

Counted once from the commit history of `main` (commits touching the file, tests,
docs and translations excluded; history starts 2026-10-24; the ranking is a snapshot, not re-measured here). Expect merge conflicts here; keep your changes small and
rebase often.

| File | Why it is touched so much |
|---|---|
| `brain-assist/assist/main.py` | Registers every router and feature; each new endpoint adds a line |
| `brain-assist/assist/orchestrator.py` | The turn loop (part of it now in `orchestration/`); prompts, tools, streaming |
| `eri-brain-dashboard/nginx.conf` | The `/assist` allowlist regex: every browser-visible endpoint is added here |
| `eri-brain-dashboard/js/tabs/chat.js` | The web chat entry point |
| `.env.example` | Every new setting is documented here (an env var that is not in it is a missing step); `docker-compose.yml` changes with it, less often |
| `apps/eri-cli/cli/src/run.ts` | The `eri` command: Pi's own `main()` with the ERI layer loaded in-process |
| `brain-assist/assist/tools/__init__.py` | The built-in tool registry (`CANONICAL`) |
| `brain-assist/assist/voice/ws.py` | The WebSocket protocol (voice, cancel, `action_result`) |
| `code-runner/code_runner/sessions.py` and `brain-assist/assist/code/service.py` | ERI Code sessions |
| `apps/eri-cli/core/src/index.ts` | The ERI layer's wiring, shared by CLI and ERI Code |

Android's `app-messaggi`, `app-chat` and `core/chatui` sources and their
`strings.xml` files are also among the most changed, because those apps were
built in the same weeks.

## 12. Language and conventions in one paragraph

Documentation on GitHub is English. Older code and comments (brain-assist up to
about SPEC §15, the dashboard, some Android READMEs, workflow comments) are in
Italian: match the file you edit, write new modules in English, and do not
translate old comments in an unrelated pull request. Text the *model* reads
(prompts, tool descriptions) must be English, enforced by
`.github/scripts/prompt-language-check.py`. User-visible strings go through
translation files, never inline. Hard rules (multi-user, no hard-coded people or
hosts, secrets, SSRF, write approval, offline tests, no personal data) are in
[`AGENTS.md`](../AGENTS.md); they apply to humans too.

---

## 13. A chat message, as a sequence

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="img/message-flow-dark.svg">
  <img src="img/message-flow-light.svg" alt="Sequence of one message: brain-assist resolves who you are, fetches memories and documents in your scope, asks the model, requests your approval on the phone for writes, calls the tool server with your credentials, and streams back an answer with citations">
</picture>

<details>
<summary>Diagram source</summary>

Source: [`docs/img/message-flow.mmd`](img/message-flow.mmd) — regenerate the images with
[`scripts/render-diagrams.sh`](../scripts/render-diagrams.sh).

```mermaid
sequenceDiagram
    autonumber
    participant U as You
    participant A as brain-assist
    participant M as Memory
    participant L as Model
    participant T as Tool server
    participant P as Phone

    U->>A: message<br/>(token or OIDC)
    A->>A: resolve person<br/>and scope
    A->>M: memories + documents<br/>in that scope
    A->>A: fit context budget,<br/>condense old turns
    A->>L: prompt +<br/>allowed tools
    L-->>A: tool call
    opt the call writes something
        A->>P: approval request
        P-->>A: approve / deny
    end
    A->>T: call + signed identity<br/>+ your credentials
    T-->>A: result + sources
    A->>L: tool result
    L-->>A: answer (streamed)
    A-->>U: answer, citations,<br/>reasoning
```

</details>

Each step has its section in the SPEC: identity and channels (§8), context
budget and condensation (§34), connectable MCP/OpenAPI servers (§19), the
credential broker (§32), approvals and auto-resume (§15, §26), citations and the
reasoning block (§37).
