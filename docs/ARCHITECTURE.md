# ERI architecture: a map for new contributors

ERI is large: more than 560 numbered spec sections, a dozen Python services,
three client families (Android/iOS apps, a desktop shell, a terminal CLI) and a
web dashboard. This page is the **map**. It tells you what lives where, how the
pieces talk, what is stable and what is not, and which files you will end up
reading first. It does not replace the detailed pages it links to.

Every statement here was checked against the code on `main` (read the
file named next to it). If you find one that is wrong, that is a good first
pull request: see [good-first-issues](dev/good-first-issues.md).

Reading order for a newcomer: this page, then
[`dev/getting-started.md`](dev/getting-started.md), then
[`AGENTS.md`](../AGENTS.md) (hard rules), then the guide for the part you
touch in [`dev/`](dev/README.md). The shorter request-lifecycle walk-through is
[`dev/architecture.md`](dev/architecture.md); the request diagrams are at the end of this page.
For the reasons behind the design (why so many services, why the MCP servers are
standalone, why one harness) read the [Architecture FAQ](ARCHITECTURE-FAQ.md).

## 1. The big picture

```mermaid
flowchart TB
    subgraph clients["Clients"]
        WEB["Browser<br/>eri-brain-dashboard"]
        APPS["Android / iOS apps<br/>apps/brain-android, apps/brain-ios"]
        DESK["Desktop shell<br/>apps/eri-desktop (Tauri)"]
        CLI["eri CLI / QuERI<br/>eri-pi"]
        MCPC["MCP clients<br/>(any AI tool)"]
        WA["WhatsApp"]
    end

    subgraph edge["Edge"]
        NGX["dashboard nginx<br/>8769 admin / 8770 behind OIDC"]
    end

    subgraph core["Core services (docker-compose.yml)"]
        ASSIST["brain-assist<br/>the assistant: turns, tools, agents,<br/>approvals, history, tasks, ERI Code API"]
        API["eri-brain-api<br/>people, tokens, scopes, memories,<br/>journal, /v1/ask, notes, tickets"]
        RAG["eri-rag-api<br/>chunks, hybrid search, rerank"]
        MCP["eri-mcp<br/>Brain MCP + Coding MCP"]
        ING["eri-brain-ingest<br/>scheduled connector ingest"]
        WAB["wa-bridge (Go)"]
    end

    DB[("PostgreSQL + pgvector")]
    LLM["Your OpenAI-compatible endpoint<br/>(LiteLLM, llama.cpp, a cloud API...)"]

    subgraph tools["Tool servers (OpenAPI, optional profiles)"]
        TS["chef-agent, finance-agent,<br/>health-agent, your own"]
    end

    subgraph code["ERI Code (opt-in overlay: docker-compose.code.yml)"]
        RUN["code-runner"]
        DP["code-docker-proxy<br/>(only holder of docker.sock)"]
        SBX["code-sandbox<br/>one container per prompt"]
        EGR["code-egress<br/>(holds the model key)"]
        HOSTD["code-hostd<br/>(profile code-host, off by default)"]
    end

    WEB --> NGX
    APPS -- "REST, SSE, WebSocket<br/>Bearer token" --> ASSIST
    DESK --> NGX
    CLI -- "login token" --> ASSIST
    MCPC -- "MCP + Bearer / OAuth" --> MCP
    WA --> WAB --> ASSIST
    NGX -- "/api" --> API
    NGX -- "/rag" --> RAG
    NGX -- "/assist (allowlist)" --> ASSIST
    ASSIST -- "service token" --> API
    ASSIST --> RAG
    ASSIST -- "chat/completions" --> LLM
    ASSIST -- "signed identity<br/>X-Brain-Identity" --> TS
    ASSIST -- "CODE_RUNNER_TOKEN" --> RUN
    MCP --> API
    API --> RAG
    API & RAG --> DB
    ING --> API
    ING --> RAG
    RUN --> DP --> SBX
    SBX --> EGR --> LLM
    RUN -. "unix socket, phone approval" .-> HOSTD
```

Sources: `docker-compose.yml` (services and profiles),
`docker-compose.code.yml` (header comment lists the five ERI Code pieces),
`brain-assist/assist/main.py` (routes), `eri-brain-dashboard/nginx.conf` (`/api`,
`/rag`, `/assist`).

Two things the diagram cannot show:

- **brain-assist is the only thing the apps talk to.** The Android apps call
  brain-assist (`/v1/assist`, `/v1/assist/ws`, `/v1/app/*`, `/v1/history`...).
  brain-assist calls eri-brain-api over REST with a service token, **never over
  MCP**. MCP is for outside AI clients.
- **LiteLLM is not shipped.** `LLM_BASE_URL` in `.env` points at any
  OpenAI-compatible endpoint; the example value names a service called
  `litellm` that you provide (`.env.example`, `docker-compose.yml` comments).

## 2. How the pieces talk

| From → to | Protocol | Auth | Where to read |
|---|---|---|---|
| Browser → dashboard | HTTP; port 8769 has no per-person identity, 8770 is behind oauth2-proxy and trusts `X-Forwarded-Email` | OIDC or none (LAN/admin) | `eri-brain-dashboard/nginx.conf`, `docs/deploy/reverse-proxy.md` |
| Dashboard nginx → services | reverse proxy: `/api` → eri-brain-api, `/rag` → eri-rag-api, `/assist` → brain-assist. The `/assist` location is an **explicit allowlist regex**: a new endpoint the browser calls must be added there | proxy secret + e-mail header | `nginx.conf`, `docs/dev/dashboard.md` |
| App → brain-assist | REST under `/v1/*`; **WebSocket** `GET /v1/assist/ws` for voice and streaming text (`add_api_websocket_route` in `main.py`, handler `assist/ws.py`); **SSE** for OpenAI-compatible chat (`POST /v1/chat/completions`, `assist/openai_compat.py`), the live brain view (`GET /v1/brain/live`, `assist/live_routes.py`) and ERI Code session events | `Bearer sbmcp_...` token (verified by eri-brain-api), minted by QR pairing (`assist/pairing.py`) | SPEC §1, `docs/brain-assist/spec/0001-server-brain-assist.md` |
| brain-assist → eri-brain-api / eri-rag-api | REST | service token | `assist/brain.py` |
| brain-assist → LLM | `chat/completions` (streamed) | `LITELLM_KEY`; base from `LITELLM_BASE` (`assist/config.py`, `assist/llm.py`) | |
| brain-assist → tool server | HTTP described by OpenAPI; each operation becomes a tool `oapi__<slug>__<operation_id>` | `X-Brain-Identity`: Ed25519 JWS signed by brain-assist, public keys at `/v1/broker/jwks`; the caller's own connector config goes only to servers the operator trusts | `assist/mcp_client/broker.py`, `packages/brain_core/broker.py`, SPEC §32, `docs/dev/tool-servers.md` |
| brain-assist → code-runner | HTTP, internal only; SSE for `GET /sessions/{id}/events` | `CODE_RUNNER_TOKEN` | docstring of `code-runner/code_runner/api.py` |
| code-runner → host | unix socket to `code-hostd`, one JSON request per connection | every mutating call needs a phone-approval id | docstring of `code-runner/code_runner/hostd.py` |
| MCP client → eri-mcp (Brain / Coding listener) | MCP streamable-http | `Bearer sbmcp_...` or OAuth (the OAuth listeners of `eri-mcp`) | `docs/guide/modules/` |
| eri-brain-ingest → eri-brain-api | REST; reads each person's connector credentials from `/v1/internal/connections/{service}` | service token | `docs/dev/connectors.md` |

Identity is resolved by `brain_core.auth` (`packages/brain_core/auth/`): OIDC
header only when `BRAIN_TRUST_IDENTITY_HEADER=1`, then admin token, then an
`sbmcp_` token, then a service token. What a caller may *see* is decided by
scopes (`packages/brain_core/scopes/`, SPEC §31), a separate question from who
they are.

## 3. Folder by folder

Reviewers are listed in `.github/CODEOWNERS` (added in a companion PR) (one
maintainer today). "Contract" below means the document to read before changing
that area. Questions go through issues and pull request comments; GitHub
Discussions are off at the start.

### Server

| Path | What it contains | Contract / guide |
|---|---|---|
| `brain-assist/` | The assistant server (FastAPI, **one uvicorn worker** because sessions live in memory). `assist/main.py` registers ~100 routers; `assist/orchestrator.py` + `assist/orchestration/` run a turn; `assist/tools/` are built-in tools; `assist/agents/`, `presets/` are agents; `assist/mcp_client/` talks to MCP/OpenAPI tool servers; `assist/tasks/` and `assist/notes_backend.py` are the provider seams (section 4); `assist/code/` is the ERI Code API; `assist/history/`, `approvals*`, `ws.py`, `openai_compat.py` | `docs/brain-assist/SPEC.md`, `docs/dev/brain-assist-tools-and-agents.md` |
| `eri-brain-api/` | Main REST API: people, tokens, scopes, memories, journal, `/v1/ask`, notes store (`notes_store.py`), project registry, tickets | `docs/dev/architecture.md` |
| `eri-brain-ingest/` | Scheduled import of every connector into RAG and memories (`ingest.py`, `ingest_core/sources/`) | `docs/dev/connectors.md` |
| `eri-rag-api/` | Document search: chunking, pgvector + full-text, Reciprocal Rank Fusion, reranker | |
| `eri-brain-mcp/`, `eri-coding-mcp/`, `eri-mcp/` | MCP servers (FastMCP) for personal memory, and for coding sessions + the code graph; `eri-mcp/` is the image and the entrypoint (`python -m eri_mcp`) that runs both in one process | `docs/operate/modular-core.md` |
| `packages/brain_core/` | Shared library: `auth/`, `scopes/`, `connectors/` (one file per service, no registry to edit), `broker.py`, `connector_crypto.py`, `db/migrations/` (+ `rollback/`), `retrieval/`, `facts/`. **Libraries must not import services** | `packages/README.md`, `connectors/CONTRIBUTING.md` |
| `shared/` | Modules copied into several images (`rest_auth.py`, `brain_auth.py`, `brain_oauth.py`) and `board-golden/` (a fixture read by Python, JS and Kotlin) | |
| `integrations/{mealie,wealthfolio,open-wearables}/` | OpenAPI **tool servers** (`server/`) behind the specialised agents (experimental) | `docs/dev/tool-servers.md` |
| `code-runner/`, `code-sandbox/`, `code-docker-proxy/` | ERI Code: session runner and policy, the per-prompt sandbox image (with `pi-advisor/`), the Docker API allowlist proxy | ADR 0004, 0005, SPEC §25, §27 |
| `browser-agent/` | ERI's headless browser (Playwright) and its egress proxy | ADR 0009 |
| `wa-bridge/` | WhatsApp linked-device bridge, in **Go** | |
| `matrix-login-proxy/`, `docker-compose.matrix.yml` | Matrix (ERI Message) support overlay | |
| `noop-bridge/`, `vdirsyncer/`, `codegraph/` | Small sidecars and third-party add-ons | `docs/agentmemory.md` |
| `integrations/` | Code that runs on *other* hosts: an optional Hermes memory plugin, a minimal broker-verifying tool server | |

### Clients

| Path | What it contains | Guide |
|---|---|---|
| `eri-brain-dashboard/` | Web UI: static ES modules, **no build step, no bundler, no CDN**; also the nginx reverse proxy. Tabs in `js/tabs/`, chat in `js/chat/`, strings in `locales/*.json` | `docs/dev/dashboard.md` |
| `apps/brain-android/` | One Gradle build, Kotlin Multiplatform: apps `androidApp` (ERI Brain + Assist), `app-chat`, `app-notes`, `app-tasks`, `app-messaggi` (ERI Message), `app-phone`, iOS entry points `app-ios-*`, and `core/*` libraries | `docs/dev/android.md`, `apps/brain-android/README.md` |
| `apps/brain-ios/` | Swift/Xcode shells around the shared Kotlin core; the Xcode project is **generated** (`generate-xcodeproj.rb`) | `docs/dev/ios-build-ci.md`, `ios-mac-verification.md` |
| `apps/eri-desktop/` | Tauri v2 (Rust) shells that load the pages the server already serves | `apps/eri-desktop/README.md` |
| `eri-pi/` | npm workspace (TypeScript): `core/` is the ERI layer on the Pi agent engine shared by ERI Code and the CLI; `cli/` is the `eri` command (QuERI is its mascot/identity) | `eri-pi/cli/README.md`, ADR 0006, SPEC §93 |

### Repo plumbing

| Path | What it contains |
|---|---|
| `docs/brain-assist/spec/` | The contract: one file per numbered section (`NNNN-slug.md`, 567 files today). `SPEC.md` is only an entry point |
| `docs/adr/` | Architecture decision records (0001 to 0009 so far) |
| `docs/design/` | Design notes written before big changes |
| `.github/` | Workflows, `images.json` (service to Dockerfile inputs), `android-apps.json`, `scripts/` (gates), pins allowlist, PR template |
| `scripts/` | `precheck.sh`, spec tools (`spec-new.py` ...), i18n and UI linters, migration gate, backups and cron jobs, `privacy-guard/` |
| `tests/` | Repo-level tests for `shared/`, scripts and cross-service rules (42 test files) |
| `i18n/` | Central translation sources (`i18n/src/<lang>/<domain>.json`), config and baseline; Weblate setup in `weblate/` |
| `install/`, `install.sh` | Install, upgrade and hardening scripts, post-install smoke checks |

## 4. The abstract seams (providers)

These are the places where ERI deliberately hides *which* store or server a
person uses. Adding a provider means adding a class, not touching the callers.

| Seam | Interface | Implementations today | Notes |
|---|---|---|---|
| Tasks | `TaskBackend` protocol, `brain-assist/assist/tasks/backend.py`; the capability flags and the error contract (`tasks.not_found`, `tasks.conflict` ...) are in that file | `tasks/caldav.py` (default), `tasks/vikunja.py` (optional, per person) | ADR 0001, SPEC §36; credential lookup in `tasks/resolve.py` |
| Notes | Selector `brain-assist/assist/notes_backend.py`; routes `assist/notes.py` | Nextcloud Notes, or ERI's own store (`eri-brain-api/notes_store.py`, `assist/notes_internal.py`) | The choice is **written once per person**, never derived per request (SPEC §246); one contract suite runs against both backends (`tests/test_notes_contract.py`) |
| Connectors (ingest) | `Connector` base class, `packages/brain_core/connectors/base.py` | one file per service, discovered automatically | several files still carry `TODO(migration)` stubs: the live logic is still in `eri-brain-ingest` |
| Standard providers | CalDAV, CardDAV, WebDAV, IMAP/SMTP, S3 | CalDAV for tasks/calendar and IMAP/SMTP for mail are free of any product; files, contacts and agent backups are still tied to Nextcloud or Monica | **Design only**: SPEC §784 has the honest map of what is free and what is tied. Read it before proposing a new provider |
| Models | any OpenAI-compatible endpoint | LiteLLM, llama.cpp, a cloud API | `assist/model_registry.py`, `brain-assist/model-registry.example.json` |
| Tool servers | OpenAPI + signed identity | `chef-agent`, `finance-agent`, `health-agent`, `integrations/broker-example/` | `docs/dev/tool-servers.md` |
| Sign-in | pluggable provider for apps and CLI | OIDC (device grant) or pasted pairing code | ADR 0007, `assist/auth_providers.py` |

## 5. Request flows

**Chat turn (app, web or CLI).** The client sends the message to brain-assist
(`POST /v1/assist`, the WebSocket, or `POST /v1/chat/completions`). The
orchestrator authenticates a `Principal`, picks the tools to offer, optionally
prefetches memories, then loops: LLM call, run tools in parallel with a
timeout, LLM call again, up to `MAX_STEPS`. A *write* never runs unattended: a
built-in write returns a draft plus `confirm_id`, an external write creates a
phone approval. Device tools (a timer on the phone) suspend the turn until the
app sends `action_result`. The turn is persisted in history. Step by step:
[`dev/architecture.md`](dev/architecture.md#one-chat-turn-through-brain-assist).

**Memory and RAG.** `eri-brain-ingest` pulls each person's connectors every few
hours and writes chunks through eri-rag-api into pgvector. `POST /v1/ask` on
eri-brain-api fans one query across memories, documents, coding sessions and
journal; documents use pgvector cosine plus Postgres full-text merged with RRF,
then a cross-encoder reranker. Embeddings must be 1024-dimensional (bge-m3 is
the reference).

**QuERI / the `eri` CLI.** `eri login <server>` stores a token; the CLI calls
brain-assist (ERI models via `/v1/code/llm/v1`, memory, sync, remote control).
It also works **without a server**: `eri login --local` adds a local
OpenAI-compatible endpoint (llama-server, Ollama...), and with no network it
starts "offline" with no error (`eri-pi/cli/README.md`, `cli/src/local.ts`,
`offline.ts`; SPEC §482, §782).

**ERI Code.** brain-assist's ERI Code API (`assist/code/`) asks `code-runner`
to open a session on a project folder. The runner creates a worktree, starts a
`code-sandbox` container through `code-docker-proxy` (the only component with
the Docker socket, allowlisted calls), and the sandbox reaches the model only
through `code-egress`, which holds the real key. Approvals come from the phone.
Server-level file and command access (`host_*` tools) exists only if you start
`code-hostd` with `--profile code-host`; it is off by default and every mutating
step asks for approval.

## 6. Stable and experimental

From the README ("Stable and experimental"): **stable** are memories, documents
and search, journal, tasks, chat and the assistant, the dashboard and the
Android apps. **Experimental**, with APIs and stored data that can change
without a migration path: the Finance, Health and Chef agents, **ERI Code**, and
the phone's offline mode.

How that shows up in the code (check each before relying on it):

- **Compose profiles** gate optional services: `auth`,
  `browser`, `calendar`, `chef`, `code`, `convert`, `finance`, `health`,
  `rerank`, `search`, `whatsapp` (the `profiles:` lines of `docker-compose.yml`).
  ERI Code is a separate overlay file, and `code-hostd` a further profile.
- **Feature flags per instance** are read in `brain-assist/assist/features.py`
  and the settings in `assist/app_settings.py`; the dashboard marks Finance and
  Health with a BETA badge.
- iOS and desktop apps exist but are newer than the Android apps; the iOS build
  is manual in CI (`ios-build.yml`), so "compiles" is all CI proves there.
- Anything that says "Design and plan only, no code" in its SPEC section (for
  example §784) is not implemented.

## 7. Where things are checked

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

## 8. The ten "hot" files

Counted from the commit history of `main` (commits touching the file, tests,
docs and translations excluded; history starts 2026-10-24, so this is about
five weeks of work). Expect merge conflicts here; keep your changes small and
rebase often.

| File | Why it is touched so much |
|---|---|
| `brain-assist/assist/main.py` | Registers every router and feature; each new endpoint adds a line |
| `brain-assist/assist/orchestrator.py` | The turn loop (part of it now in `orchestration/`); prompts, tools, streaming |
| `eri-brain-dashboard/nginx.conf` | The `/assist` allowlist regex: every browser-visible endpoint is added here |
| `eri-brain-dashboard/js/tabs/chat.js` | The web chat entry point |
| `.env.example` | Every new setting is documented here (an env var that is not in it is a missing step); `docker-compose.yml` changes with it, less often |
| `eri-pi/cli/src/run.ts` | The `eri` command: Pi's own `main()` with the ERI layer loaded in-process |
| `brain-assist/assist/tools/__init__.py` | The built-in tool registry (`CANONICAL`) |
| `brain-assist/assist/ws.py` | The WebSocket protocol (voice, cancel, `action_result`) |
| `code-runner/code_runner/sessions.py` and `brain-assist/assist/code/service.py` | ERI Code sessions |
| `eri-pi/core/src/index.ts` | The ERI layer's wiring, shared by CLI and ERI Code |

Android's `app-messaggi`, `app-chat` and `core/chatui` sources and their
`strings.xml` files are also among the most changed, because those apps were
built in the same weeks.

## 9. Language and conventions in one paragraph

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

## Request flow, services and diagrams (moved from the README)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="img/architecture-requests-dark.svg">
  <img src="img/architecture-requests-light.svg" alt="Architecture: how clients reach ERI Brain — browser and Android apps through your reverse proxy to the dashboard and brain-assist, WhatsApp through wa-bridge, AI clients through the MCP servers; all of them end at eri-brain-api and eri-rag-api on PostgreSQL with pgvector">
</picture>

<details>
<summary>Diagram source</summary>

Source: [`docs/img/architecture-requests.mmd`](img/architecture-requests.mmd) — regenerate the images with
[`scripts/render-diagrams.sh`](../scripts/render-diagrams.sh).

```mermaid
flowchart TB
    subgraph clients["Clients"]
        direction LR
        WEB["Browser"]
        APPS["Android apps"]
        WA["WhatsApp"]
        AIC["AI clients"]
    end

    PROXY["Your reverse proxy<br/>TLS · oauth2-proxy (OIDC)"]

    subgraph sb["ERI Brain"]
        WAB["wa-bridge"]
        DASH["eri-brain-dashboard<br/>web UI · nginx"]
        ASSIST["brain-assist<br/>assistant runtime"]
        MCP["eri-mcp<br/>Brain MCP + Coding MCP"]
        API["eri-brain-api<br/>memories · /v1/ask"]
        RAG["eri-rag-api<br/>with reranker"]
    end

    DB[("PostgreSQL<br/>with pgvector")]

    WEB --> PROXY
    APPS --> PROXY
    PROXY --> DASH
    PROXY --> ASSIST
    WA --> WAB --> ASSIST
    AIC -- MCP --> MCP
    DASH --> ASSIST
    DASH --> API & RAG
    ASSIST --> API & RAG
    MCP --> API
    API & RAG --> DB
```

</details>

Behind the APIs: what ERI Brain itself talks to.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="img/architecture-backends-dark.svg">
  <img src="img/architecture-backends-light.svg" alt="Architecture: what ERI Brain calls — eri-brain-ingest pulls your services and feeds eri-rag-api, brain-assist calls agent tool servers with your credentials and ERI Code, and every service uses your OpenAI-compatible model endpoint">
</picture>

<details>
<summary>Diagram source</summary>

Source: [`docs/img/architecture-backends.mmd`](img/architecture-backends.mmd) — regenerate the images with
[`scripts/render-diagrams.sh`](../scripts/render-diagrams.sh).

```mermaid
flowchart LR
    ASSIST["brain-assist"]
    ING["eri-brain-ingest"]
    RAG["eri-rag-api"]
    API["eri-brain-api"]

    CODE["ERI Code<br/>code-runner · sandbox"]
    AG["Agent tool servers<br/>chef · finance · health<br/>your MCP / OpenAPI"]
    SRC["Your services<br/>Nextcloud · Paperless<br/>Immich · CalDAV<br/>Mealie · Wealthfolio · …"]
    LLM["OpenAI-compatible<br/>endpoint<br/>chat · embeddings<br/>STT · TTS"]

    ASSIST --> CODE
    ASSIST -- "your<br/>credentials" --> AG
    AG --> SRC
    ING -- "pulls on<br/>a schedule" --> SRC
    ING -- chunks --> RAG
    ASSIST & ING & RAG & API --> LLM
```

</details>

`eri-brain-api` and `eri-rag-api` are the memory: they own the data and the
search. Everything else is a way in. The dashboard is the web UI and the
reverse proxy in front of the APIs; **brain-assist** is the assistant — it
holds the conversation, picks the tools, asks for approvals, and is the only
component that talks to agent tool servers on a person's behalf.

| Service | Role |
|---|---|
| `postgres` (pgvector) | The only stateful component that really matters: memories, chunks, users, tokens, chat history |
| `eri-brain-api` | Memories, journal, coding sessions, unified retrieval (`/v1/ask`), user registry and grants, connector registry |
| `eri-rag-api` | Document chunks, embeddings, hybrid search |
| `reranker` | Cross-encoder scoring for the RAG; runs fine on CPU |
| `eri-brain-ingest` | Pulls every connector on a schedule, writes chunks and a plain-Markdown mirror |
| `eri-brain-dashboard` | Web UI — plain ES modules, no build step — and the nginx in front of the APIs and of brain-assist |
| `brain-assist` | The assistant runtime: chat over WebSocket/REST, agents, tools, approvals, voice, history, schedules, notifications. Contract: [`docs/brain-assist/SPEC.md`](brain-assist/SPEC.md) |
| `eri-mcp` | The two MCP servers in one container, one process, up to four listeners (`MCP_ENDPOINTS`): the **Brain** MCP for the personal world (memories, journal, documents, contacts, tasks; host port 8767) and the **Coding** MCP for the code world (coding sessions, code graph; 8768). `docker-compose.mcp-split.yml` runs the same image twice when they must be exposed differently |
| `brain-auth` *(profile `auth`)* | [oauth2-proxy](https://github.com/oauth2-proxy/oauth2-proxy): OIDC login in front of the dashboard |
| OAuth fronts of `eri-mcp` *(8777, 8778)* | The same two MCP servers with OAuth for remote clients; they start by themselves when `OIDC_*` and the public URLs are set (they used to be two more containers) |
| `codegraph` *(profile `code`)* | Code-graph tooling for the coding MCP |
| `searxng` *(profile `search`)*, `radicale` + `caldav` *(profile `calendar`)*, `gotenberg` *(profile `convert`)* | The bundled web search, CalDAV server (calendar and tasks) and file-to-PDF conversion that `--profile full` turns on |
| `browser-agent`, `browser-egress` *(profile `browser`)* | ERI's browser (opt-in, SPEC §157), see [The assistant](guide/assistant.md#the-assistant) |
| `chef-agent`, `finance-agent`, `health-agent` *(profiles)* | Tool servers of the packaged agents, **experimental** — see [Agents](guide/assistant.md#agents) |
| `wa-bridge` *(profile `whatsapp`)* | WhatsApp sidecar (Go, whatsmeow), [`docs/brain-assist/whatsapp-pairing.md`](brain-assist/whatsapp-pairing.md) |
| `noop-bridge` | Optional: wearable data from the NOOP app into Open Wearables ([`noop-bridge/README.md`](../noop-bridge/README.md)) |
| `code-runner`, `code-egress`, `code-docker-proxy`, `code-sandbox`, `code-hostd` *(overlay `docker-compose.code.yml`)* | **ERI Code**, experimental — see below |
| `monica`, `monica-db`, `vdirsyncer` *(overlay `docker-compose.contacts.yml`)* | Optional: a Monica CRM run by this stack, synced with your Nextcloud address book |

Every ingested document is also mirrored as Markdown with YAML frontmatter, so
your corpus stays greppable and portable even if you throw the vector database
away.

### A message to the assistant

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
