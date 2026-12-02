<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/logo-orb-dark.png">
    <img src="docs/img/logo-orb-light.png" width="128" alt="ERI Brain: the ERI orb">
  </picture>
</p>

<h1 align="center">ERI Brain</h1>

<p align="center"><sub>Formerly <i>Second Brain</i>.</sub></p>

<p align="center">
  <b>Your life's memory, self-hosted — and an assistant that actually remembers.</b>
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: AGPL-3.0-only" src="https://img.shields.io/badge/License-AGPL--3.0--only-blue.svg"></a>
  <a href="https://github.com/enricof64/eri/actions/workflows/pr.yml"><img alt="CI" src="https://github.com/enricof64/eri/actions/workflows/pr.yml/badge.svg"></a>
  <a href="https://docs.docker.com/compose/"><img alt="Docker" src="https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white"></a>
  <a href="https://www.python.org/"><img alt="Python" src="https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white"></a>
  <a href="https://github.com/pgvector/pgvector"><img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white"></a>
  <a href="CONTRIBUTING.md"><img alt="PRs welcome" src="https://img.shields.io/badge/PRs-welcome-brightgreen.svg"></a>
</p>

<p align="center">
  <img src="docs/img/apps/brain.svg" width="48" alt="ERI Brain">&nbsp;&nbsp;
  <img src="docs/img/apps/chat.svg" width="48" alt="ERI Chat">&nbsp;&nbsp;
  <img src="docs/img/apps/note.svg" width="48" alt="ERI Note">&nbsp;&nbsp;
  <img src="docs/img/apps/task.svg" width="48" alt="ERI Task">
  <br>
  <sub>ERI Brain · ERI Chat · ERI Note · ERI Task</sub>
</p>

<br>

ERI Brain collects what is already scattered across the services you run —
your files, your scanned documents, your photos, your calendar, your notes, your
contacts — turns it into something you can ask questions of in plain language,
and exposes it two ways: to any AI client that speaks
[MCP](https://modelcontextprotocol.io/), and to its own assistant runtime, with
a web chat, Android apps, desktop apps for macOS and Windows, an iOS app in
progress, voice and a WhatsApp channel on top. Everything stays
on your own machine: your documents, your database, your choice of model.

It is meant for people who already self-host a few things and would like their
assistant to actually know who they are — and, for a household, for each person
to have their own assistant that only ever touches *their* accounts.

---

## See it

<p align="center">
  <img src="docs/assets/live-brain.gif" width="720" alt="The Live Brain View: memories lighting up on the graph while the assistant answers (synthetic demo data)">
  <br><sub><b>Live Brain View</b> — the graph lights up with the memories the assistant recalls, the tools it calls and the sub-agents it consults. Synthetic demo data; opt-in, owner-only, no text ever leaves the server.</sub>
</p>

---

## What you get

The **core** needs only Docker and an OpenAI-compatible model endpoint, and
gives chat, memories, documents, the MCP server and weather; it has **no**
web search, calendar or tasks until you add them (`./install.sh --profile full`
adds those three plus file conversion: nothing of yours behind them). The rest needs a **provider** (a service you run, linked by each person under
*Settings → Connected modules*) or an optional **module** (a compose profile or
a side service).

| Feature | Needs | Provider |
|---|---|---|
| Chat with ERI (web), agents, skills, timers, artifacts | core | — |
| Memories, journal, unified search (`/v1/ask`) | core | — |
| Document search (hybrid RAG, embeddings) | core; the documents come from the sources below | — |
| MCP server for AI clients (Claude, Cursor…) | core | — |
| Weather, reading a web page | core | Open-Meteo (no key) |
| Tasks (ERI Task, task tools, morning brief) | a task store | `calendar` profile (a bundled CalDAV server), or Nextcloud (CalDAV), or any CalDAV server; optionally your own Vikunja (`backend = vikunja`, per person) |
| Calendar, «Today» | CalDAV | `calendar` profile (bundled, Radicale), or any CalDAV server; Nextcloud credentials are reused |
| Files: «save this to my cloud», project folders, indexing of your files | Nextcloud (WebDAV) | **today: Nextcloud only.** A generic WebDAV server and a local folder are planned, not available yet ([SPEC §784](docs/brain-assist/spec/0784-standard-providers-without-nextcloud.md)); attachments in chat work without it |
| Notes (ERI Note) | nothing: ERI's own notes store (`notes_backend`: `internal`); or Nextcloud Notes if you link it | works without Nextcloud (SPEC §246) |
| Scanned documents | Paperless-ngx | — |
| Photos | Immich | — |
| Contacts | Monica | **today: Monica is the only CRM.** CardDAV is planned, not available yet (SPEC §784) |
| E-mail | IMAP + SMTP | any mail provider |
| WhatsApp | `whatsapp` profile (`wa-bridge`) | — |
| Home (lights, climate, cameras) | Home Assistant | — |
| Recipes and meal plan *(experimental)* | `chef` profile + Mealie | — |
| Finance *(experimental)* | `finance` profile + Wealthfolio | — |
| Health *(experimental)* | `health` profile + Open Wearables | — |
| Web search, deep research | `search` profile (a bundled SearXNG) or your own `SEARXNG_URL` | — |
| Voice | STT/TTS endpoint | any OpenAI-compatible audio API |
| Convert files to PDF (`convert_file`) | `convert` profile (a bundled Gotenberg) | — |
| Better ranking of search results | `rerank` profile | — |
| ERI Code *(experimental)* | overlay `docker-compose.code.yml` | — |
| Login for several people; «Sign in with…» in the apps and CLI | `auth` profile + OIDC | any OIDC provider (Pocket ID, Keycloak, Authentik…) |

Without OIDC the apps and the `eri` CLI still pair with a code from the
dashboard.

**Honestly: without Nextcloud, about half of the features are not available
yet.** That is the current state, not the design. Providers are pluggable:
tasks go through a `TaskBackend` ([ADR 0001](docs/adr/0001-eri-task-backbone.md)),
sources and accounts are connectors (one file each, see [Connectors](#connectors)),
sign-in is any OIDC provider ([ADR 0007](docs/adr/0007-pluggable-sign-in-for-apps-and-cli.md)).
Nextcloud is the first implementation; other cloud providers can sit next to
it. To add one, start from [CONTRIBUTING.md](CONTRIBUTING.md) and
[`docs/dev/`](docs/dev/README.md).

### Stable and experimental

**Stable** — the core: memories, documents and search (RAG), journal, tasks,
chat and the assistant, the dashboard and the Android apps. Upgrades keep
their APIs and stored data working; a change that breaks them is documented in
the [upgrade guide](docs/operate/upgrade.md).

**Experimental** — the **Finance**, **Health** and **Chef** agents
(`finance-agent`, `health-agent`, `chef-agent`), **ERI Code** and the
phone's offline mode. They work
and are in daily use, but their APIs, tool names and stored data can change
or be dropped between releases without a migration path, and there is no
guarantee of correctness. Do not rely on them for decisions that matter
(money, health), and keep your own copy of anything you enter there. The
dashboard marks the Finance and Health sections with a **BETA** badge: it
means the same thing.

---

## What it remembers

Four layers, queried separately or all at once through a single endpoint
(`POST /v1/ask`, exposed as the `ask_brain` MCP tool).

| Layer | What it holds | How it is searched |
|---|---|---|
| **Memories** | Short durable facts about a person, with tags, category and validity dates | Vector search over pgvector |
| **Documents** | Everything the connectors bring in, chunked and embedded | **Hybrid**: pgvector cosine + PostgreSQL full-text, merged with Reciprocal Rank Fusion, then re-scored by a cross-encoder reranker |
| **Coding sessions** | A per-project journal of development work | Semantic search, newest first |
| **Journal** | Dated entries of what happened — including **voice notes**, transcribed and analysed on arrival | By date range or semantically |

The hybrid search matters more than it sounds: pure vector search is bad at
exact tokens. An invoice number, a surname, a serial — full-text finds those,
the vectors find the paraphrases, RRF merges the two rankings, and the
cross-encoder decides the final order.

---

## Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/architecture-requests-dark.svg">
  <img src="docs/img/architecture-requests-light.svg" alt="Architecture: how clients reach ERI Brain — browser and Android apps through your reverse proxy to the dashboard and brain-assist, WhatsApp through wa-bridge, AI clients through the MCP servers; all of them end at mem0-api and eri-rag-api on PostgreSQL with pgvector">
</picture>

<details>
<summary>Diagram source</summary>

Source: [`docs/img/architecture-requests.mmd`](docs/img/architecture-requests.mmd) — regenerate the images with
[`scripts/render-diagrams.sh`](scripts/render-diagrams.sh).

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
        DASH["mem0-dashboard<br/>web UI · nginx"]
        ASSIST["brain-assist<br/>assistant runtime"]
        MCP["mem0-mcp<br/>eri-coding-mcp"]
        API["mem0-api<br/>memories · /v1/ask"]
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
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/architecture-backends-dark.svg">
  <img src="docs/img/architecture-backends-light.svg" alt="Architecture: what ERI Brain calls — mem0-ingest pulls your services and feeds eri-rag-api, brain-assist calls agent tool servers with your credentials and ERI Code, and every service uses your OpenAI-compatible model endpoint">
</picture>

<details>
<summary>Diagram source</summary>

Source: [`docs/img/architecture-backends.mmd`](docs/img/architecture-backends.mmd) — regenerate the images with
[`scripts/render-diagrams.sh`](scripts/render-diagrams.sh).

```mermaid
flowchart LR
    ASSIST["brain-assist"]
    ING["mem0-ingest"]
    RAG["eri-rag-api"]
    API["mem0-api"]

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

`mem0-api` and `eri-rag-api` are the memory: they own the data and the
search. Everything else is a way in. The dashboard is the web UI and the
reverse proxy in front of the APIs; **brain-assist** is the assistant — it
holds the conversation, picks the tools, asks for approvals, and is the only
component that talks to agent tool servers on a person's behalf.

| Service | Role |
|---|---|
| `postgres` (pgvector) | The only stateful component that really matters: memories, chunks, users, tokens, chat history |
| `mem0-api` | Memories, journal, coding sessions, unified retrieval (`/v1/ask`), user registry and grants, connector registry |
| `eri-rag-api` | Document chunks, embeddings, hybrid search |
| `reranker` | Cross-encoder scoring for the RAG; runs fine on CPU |
| `mem0-ingest` | Pulls every connector on a schedule, writes chunks and a plain-Markdown mirror |
| `mem0-dashboard` | Web UI — plain ES modules, no build step — and the nginx in front of the APIs and of brain-assist |
| `brain-assist` | The assistant runtime: chat over WebSocket/REST, agents, tools, approvals, voice, history, schedules, notifications. Contract: [`docs/brain-assist/SPEC.md`](docs/brain-assist/SPEC.md) |
| `mem0-mcp` | MCP server for the personal world (memories, journal, documents, contacts, tasks) |
| `eri-coding-mcp` | MCP server for the code world (coding sessions, code graph) |
| `brain-auth` *(profile `auth`)* | [oauth2-proxy](https://github.com/oauth2-proxy/oauth2-proxy): OIDC login in front of the dashboard |
| `brain-mcp-oauth`, `coding-mcp-oauth` *(profile `auth`)* | The same two MCP servers, exposed with OAuth for remote clients |
| `codegraph` *(profile `code`)* | Code-graph tooling for the coding MCP |
| `searxng` *(profile `search`)*, `radicale` + `caldav` *(profile `calendar`)*, `gotenberg` *(profile `convert`)* | The bundled web search, CalDAV server (calendar and tasks) and file-to-PDF conversion that `--profile full` turns on |
| `browser-agent`, `browser-egress` *(profile `browser`)* | ERI's browser (opt-in, SPEC §157), see [The assistant](#the-assistant) |
| `chef-agent`, `finance-agent`, `health-agent` *(profiles)* | Tool servers of the packaged agents, **experimental** — see [Agents](#agents) |
| `wa-bridge` *(profile `whatsapp`)* | WhatsApp sidecar (Go, whatsmeow), [`docs/brain-assist/whatsapp-pairing.md`](docs/brain-assist/whatsapp-pairing.md) |
| `noop-bridge` | Optional: wearable data from the NOOP app into Open Wearables ([`noop-bridge/README.md`](noop-bridge/README.md)) |
| `code-runner`, `code-egress`, `code-docker-proxy`, `code-sandbox`, `code-hostd` *(overlay `docker-compose.code.yml`)* | **ERI Code**, experimental — see below |
| `monica`, `monica-db`, `vdirsyncer` *(overlay `docker-compose.contacts.yml`)* | Optional: a Monica CRM run by this stack, synced with your Nextcloud address book |

Every ingested document is also mirrored as Markdown with YAML frontmatter, so
your corpus stays greppable and portable even if you throw the vector database
away.

### A message to the assistant

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/message-flow-dark.svg">
  <img src="docs/img/message-flow-light.svg" alt="Sequence of one message: brain-assist resolves who you are, fetches memories and documents in your scope, asks the model, requests your approval on the phone for writes, calls the tool server with your credentials, and streams back an answer with citations">
</picture>

<details>
<summary>Diagram source</summary>

Source: [`docs/img/message-flow.mmd`](docs/img/message-flow.mmd) — regenerate the images with
[`scripts/render-diagrams.sh`](scripts/render-diagrams.sh).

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

---

## The assistant

`brain-assist` is a FastAPI service and the single gateway for the apps: one
host, one token. What it does today, all verifiable in
[`docs/brain-assist/SPEC.md`](docs/brain-assist/SPEC.md):

- **Agents, an agent gallery and the Agent Studio** — custom agents with their
  own prompt, model, tools and starters, private, shared or public; the Studio
  builds them (templates, «help me write it», tools grouped by source, a test
  chat on the unsaved agent, versions, export/import in the packaged-preset
  JSON) and manages their tool sources; Open WebUI agents can be imported (§17).
- **Tool routing** — a fast rule-based router prefetches predictable read-only
  answers and escalates hard questions (§1.4). By default every turn sees all
  the tools, in a stable order, to keep the prompt cache warm.
- **Lazy-loaded tool packs, for smaller prompts on local models** — with
  `TOOL_PACKS=on` the chat and the voice pill keep a small fixed core of tools
  and load the rest on demand: the router preloads the pack a request obviously
  needs, otherwise the model calls `load_tools(pack)` and then `use_tool(name,
  args)`. On a local model this matters because every tool schema is prompt:
  the plain chat offers 52 tools, about 12,000 tokens of schemas, and a cold
  prefix costs seconds of prefill on a consumer GPU; a small core is
  about half of that and each extra pack costs one index line (~15 tokens). The
  load never breaks the cached prefix and never grants a permission (a pack only
  makes visible a tool the person already has). Off by default and measured, not
  assumed: the A/B accuracy eval is still pending (§180).
- **Tool servers** — each person can connect remote MCP servers and OpenAPI
  tool servers; their tools become available to the assistant and to the agents
  that allow them, behind an SSRF guard and with secrets encrypted (§19).
- **Approvals** — anything that writes asks first: an approval card in the
  conversation or a notification on the phone; once decided, the conversation
  resumes by itself (§15, §26). `ask_user` lets the model ask a structured
  question mid-turn (§22.1).
- **Artifacts** — pages and documents the model produces, rendered as untrusted
  output (§18).
- **Long conversations** — a token budget per turn, a rolling summary of the
  oldest turns, context usage shown in the clients (§34).
- **Skills** — text-only guidance in the Agent Skills format that shapes how the
  assistant works for each person: built-in, install-wide or personal, always in
  the prompt or read on request; the built-in «ADHD / focus» skill (short, actionable,
  one step at a time, no guilt) is on by default and can be turned off; skills can be
  imported from a GitHub URL after review, text only (§42).
- **Sources and reasoning** — numbered inline citations pointing at what a tool
  really returned, and a collapsible reasoning block (§37).
- **Time** — in-chat timers (§33), scheduled tasks (§20), check-ins that re-ask a
  question until answered (used for medication reminders), and a morning brief
  with a planning agent, *ERI Agenda* (§35).
- **Tasks** — one task model behind a `TaskBackend`, per person: CalDAV VTODO
  on the bundled Radicale (`--profile calendar`), their Nextcloud or any CalDAV
  server, linked from *Connected modules*; shared household lists. A person
  who already runs Vikunja can use it instead (optional, per person, see the
  connectors table below); ERI does not ship or install it. ERI, the
  ERI Task app, the dashboard, `/v1/today` and the MCP task tools all read the
  caller's own store (§36, §36.11, [ADR 0001](docs/adr/0001-eri-task-backbone.md)).
- **Channels** — the web chat in the dashboard, the Android apps, an
  OpenAI-compatible API, and WhatsApp through `wa-bridge` (§8,
  [`whatsapp-pairing.md`](docs/brain-assist/whatsapp-pairing.md)).
- **Voice** — speech-to-text and text-to-speech through any OpenAI-compatible
  `/audio/transcriptions` and `/audio/speech` endpoint, streamed sentence by
  sentence, with barge-in on the phone.
- **Notifications** — UnifiedPush, no Firebase (§4.A).
- **Models you choose** — each person can add their own API key (Anthropic,
  OpenRouter and other OpenAI-compatible providers), keep it private or share it
  with the household with a monthly budget per person (§200); sampling profiles
  (precise / balanced / creative) tuned for local Qwen models in thinking and
  non-thinking mode (§199); when the local model is busy for more than 30 seconds
  the assistant offers, with a card, to answer on an API model instead — nothing
  leaves the server without a click.
- **Safe restarts and retries** — effectful tools carry idempotency keys, so a
  re-sent turn never repeats an email or a purchase (§218); a restart drains the
  turns in flight instead of cutting them (§217); suspended turns can survive a
  restart behind a flag (§219).
- **Fewer questions** — a deterministic approval policy (off by default, no
  model in the loop, destructive classes never auto-approved), an expiry reminder
  and de-duplication of repeated approval requests (§225).
- **Getting to know you** — import the facts another assistant already knows
  about you with an export prompt, check them one by one (right / wrong / old)
  before anything is saved, with every inference going to a review queue (§220).
- **Watch the memory think** *(opt-in)* — the **Live Brain View** lights up, on the
  dashboard's graph, the memories being recalled while the assistant answers:
  owner-only, ids and labels only, no text (§221).
- **A browser that can look** *(opt-in)* — the browser agent reads pages more
  completely (icon-only buttons, shadow DOM, covered elements) and, only after the
  page's structure fails, can look at a screenshot and point; the point is always
  resolved to a real element and goes through the same policy and approvals as
  any click; never for logins or payments (§223).

- **Projects you can share** — a work project can be shared with chosen people,
  with its own chats, tasks and tickets, and a project page that links its chat,
  Brain and wiki; each person keeps their own personal space
  ([`docs/guide/spaces-and-projects.md`](docs/guide/spaces-and-projects.md),
  §804, §809).
- **A native wiki** — pages, sub-pages and wikis with a visual editor, in the
  dashboard and the apps; content from SiYuan can be imported, and the SiYuan
  connector stays optional (§806).
- **ERI Architect** *(off by default)* — an owner-only agent that drafts other
  agents and registers tool servers from a chat, with an approval card for
  every change; Studio of the web dashboard and the desktop app only
  ([`docs/operate/eri-architect.md`](docs/operate/eri-architect.md), §811).
- **Offline technical docs search** *(experimental)* — `docs-index/`, a local
  index of public documentation for the coding agent; it never opens a socket
  to the internet (§781).

The assistant's display name defaults to *ERI* and is set with `ASSISTANT_NAME`.

### ERI Code *(experimental)*

A Claude-Code-like coding agent driven from the chat, local models by default
(§25, §27, §28). `brain-assist` never runs code: it talks to `code-runner`,
which starts one sandbox container per prompt (the Pi engine in RPC mode,
read-only root, no capabilities, network limited to a model egress) through
`code-docker-proxy`, the only container that touches the Docker socket and
which validates every create request against an allowlist. Host access, when
enabled, goes through a separate broker (`code-hostd`) with every mutating step
approved on the phone. It is restricted to the owners listed in `CODE_OWNERS`,
is not in `docker-compose.yml`, and has only run on one installation.

---

## Agents

Packaged agents are an agent preset plus a small **OpenAPI tool server**: the
model decides *what* to do, the server does the plumbing of one product and
answers in compact text. Each ships a `scripts/register.py` that registers the
server and the preset in brain-assist, and runs under its own compose profile.

The Chef, Finance and Health agents are **experimental** (see
[Stable and experimental](#stable-and-experimental)): their tools and data can
change between releases.

| Agent | Tool server | What it does |
|---|---|---|
| **Chef** *(experimental)* | [`integrations/mealie/`](integrations/mealie/) | A sous-chef on [Mealie](https://mealie.io/): recipes, meal plan, shopping list, scaling and cooking arithmetic, a cited cooking manual, recipes read from a video link (§30) |
| **Finance** *(experimental)* | [`integrations/wealthfolio/`](integrations/wealthfolio/) | Portfolio from [Wealthfolio](https://wealthfolio.app/), cash flow from a bank-transactions table read through a `SELECT`-only role, what-if arithmetic; one write (record an activity), always confirmed |
| **Health** *(experimental)* | [`integrations/open-wearables/`](integrations/open-wearables/) | Sleep, HRV, activity and trends from Open Wearables (optionally fed by `noop-bridge`), lab results, medications and supplements with interaction checks, a cited health manual, deterministic symptom triage. Per-person data encrypted at rest (AES-256-GCM, per-person derived keys) ([README](integrations/open-wearables/README.md)) |
| **Agenda** | built into brain-assist | Morning brief, free slots, events and tasks, meeting prep (§35) |
| **Media** | `media-agent` — separate project, not in this repository | Films, series, music and downloads across Jellyfin and the *arr stack; brain-assist already supports it as a broker client (§31.4) |

**Agents act only with the caller's own credentials.** No agent holds a
service account. On every call brain-assist sends a short-lived **signed
identity** (`X-Brain-Identity`: an Ed25519 JWS bound to that one server, two
minutes, public keys at `GET /v1/broker/jwks`) and, only to servers the operator
trusts, the caller's **own** connector configuration — never anybody else's.
A person who has not linked, say, their Mealie account gets "connect your
account", not the administrator's. Verifying the identity is a few lines with
[`packages/brain_core/broker.py`](packages/brain_core/broker.py); a minimal
server is in [`integrations/broker-example/`](integrations/broker-example/).
The contract is SPEC §32.

---

## Apps

One Gradle build, Kotlin Multiplatform with an Android target and, for the
shared core and the first app, an iOS target, several apps on a shared core —
[`apps/brain-android/`](apps/brain-android/README.md):

| App | What it is |
|---|---|
| **ERI Brain** | The full app (Today view, profiles, QR pairing) plus the **Assist**: a voice pill over the current app, opened with the side key as the device's digital assistant, with phone tools (timers, calls, messages, navigation…), screen and camera context on request, and an experimental fully offline mode (on-device model and voice) |
| **ERI Chat** | Chat by projects over the server history: agents gallery, streaming, branches, attachments, voice, Deep Search, artifacts, citations, ERI Code sessions, offline queue, and **Android Auto** (a voice call with ERI; the only ERI app in the car) |
| **ERI Note** | Offline-first notes on each person's Nextcloud Notes |
| **ERI Task** | Tasks on CalDAV through the server's task API |
| **ERI Message** | Messaging on your own Matrix server |
| **ERI Telefono** *(prototype)* | A secondary dialer with a call plan, a Brain card for the contact and experimental call recording |

CI builds each app on every change that touches it and produces a versioned,
consistently signed **debug APK**. Each version tag `v*` also builds the
apps in **release** (R8, signed with the project's release key) and attaches
them to a [GitHub Release](https://github.com/enricof64/eri/releases). Many
parts have been run on an emulator only — the app README has an honest
*compiles / tested / executed* table.

### Install the apps

There is no store listing yet. Install and update the apps from GitHub
Releases with [Obtainium](https://github.com/ImranR98/Obtainium):

1. In Obtainium, *Add app* → URL `https://github.com/enricof64/eri`.
2. Set *Filter APKs by regular expression* to the app you want:
   `^eri-brain-` (ERI Brain), `^eri-chat-`, `^eri-note-`, `^eri-task-`,
   `^eri-messaggi-` or `^eri-phone-`.
3. Repeat for each app. Obtainium then installs every new release.

Every Release lists the APKs' SHA-256 in `SHA256SUMS`; all the apps carry the
same release certificate. The apps need your own ERI server: the first launch
asks for its address (or a QR code from the dashboard).
**F-Droid:** coming.

### Desktop: macOS and Windows

**ERI Chat** and **ERI Brain** are two native apps (Tauri, Rust, one codebase) around the web
clients your own server already serves — [`apps/eri-desktop/`](apps/eri-desktop/README.md):

- **ERI Chat**: the chat (ERI Chat and ERI Code, without the control panel) plus a **quick
  chat** window, always on top, opened from anywhere with a global shortcut
  (`Cmd/Ctrl+Shift+Space`), and a tray icon;
- **ERI Brain**: the **full dashboard** with all its tabs, Chat included;
- both can be installed side by side, each with its own server address and session;
- **sign-in through the system browser**, so passkeys work (they do not inside an
  embedded web view); the app receives the session through a one-shot local
  hand-off.

There is no chat code in the app: it loads the pages the server serves, so a
server update is an app update, and the server address is asked at first run.
Installers (`.dmg`, `.msi`) are attached to the `desktop-v*`
[Releases](https://github.com/enricof64/eri/releases); the builds are **not
signed yet** (macOS: System Settings → Privacy & Security → Open Anyway; Windows:
SmartScreen → Run anyway). The passkey sign-in has been exercised on the server
side but not yet end-to-end on every platform.

### iOS *(in progress, simulator only)*

An iOS app family on the same Kotlin Multiplatform core and Compose
Multiplatform UI as Android, to share as much code as possible: **ERI Chat** runs
on the simulator today, with the shared voice orb, the onboarding, the chat
screen and the voice path (`AVAudioEngine`); a shared SQLite store for Notes,
Tasks and Messaggi is merged, and **ERI Note**, **ERI Task** and **ERI Brain** are
next. Not yet run on a physical iPhone, no store build, no push notifications
(the plan, pull-first and then direct APNs, is in
[`docs/design/2026-11-15-ios-push-and-background-sync.md`](docs/design/2026-11-15-ios-push-and-background-sync.md)).

---

## Connectors

A connector answers three questions — *what exists*, *what is it*, *whose is
it* — and nothing else. The incremental window, the change detection, the
deletion of stale documents, the Markdown mirror, the retries: all of that is
written once, in the pipeline.

**Per-user** connectors mean everyone connects their own account and owns what
they import. **Shared** connectors are one instance for the whole deployment,
where ownership is decided by a routing rule instead of by credentials.

### Sources the brain reads

| | Connector | What it brings in | Scope |
|---|---|---|---|
| ☁ | [Nextcloud](https://nextcloud.com/) | Files and folders over WebDAV | Per-user — folder rules still available on a shared account |
| 🗄 | [Paperless-ngx](https://docs.paperless-ngx.com/) | Scanned and archived documents | Shared — routed **by tag** |
| 📷 | [Immich](https://immich.app/) | Photo metadata day by day: places, people, captions | Per-user |
| 🌍 | [Dawarich](https://dawarich.app/) | Location timeline: where you were and when | Per-user |
| ☺ | [Monica CRM](https://www.monicahq.com/) | Contacts, notes, recurrences, reminders | Per-user |
| 📚 | [SiYuan](https://b3log.org/siyuan/en/) | Personal wiki | Shared — routed **by notebook**, each notebook decides whether it also distils memories |
| ▦ | [AFFiNE](https://affine.pro/) | Notes and whiteboards | Shared — routed **by workspace** |
| 🔗 | [Linkding](https://linkding.link/) | Bookmarks with their tags, descriptions and personal notes | Per-user |
| 📰 | [Miniflux](https://miniflux.app/) | Articles from the RSS feeds you follow, as readable text | Per-user |
| 📌 | [Karakeep](https://docs.karakeep.app/) | Saved links, text notes and the passages you highlighted | Per-user |
| 📁 | Folder of notes | An Obsidian vault, a Logseq graph, a NAS share or any folder of Markdown, text, PDF and Word files, read-only, with no other service | Per-user |
| 🎙 | HiNotes | Recordings and transcripts from the HiDock voice recorder | Per-user |
| € | Wealthfolio | Accounts, holdings, net worth | Per-user |
| ▦ | Calendar (CalDAV) | Past and upcoming appointments, anchored in time | Per-user |
| ❤ | Open Wearables | Sleep, activity and vitals from wearable devices | Per-user |
| 🔔 | Push notifications | Outbound webhook for proactive messages — the one connector that writes *out* instead of reading in | Per-user |
| 🧠 | Generative model | The model the brain thinks with: distillation, auto-tagging, summaries, entity extraction | Shared |
| 🧭 | Embedding model | Turns documents into vectors for semantic search | Shared |

### Accounts the assistant and agents act with

These ingest nothing: they hold each person's credentials so that the
assistant's tools and the agents work *as that person*, and the service itself
decides what they may see.

| Connector | Used by |
|---|---|
| E-mail (IMAP + SMTP, any number of mailboxes) | Mail tools in brain-assist (read, triage; send only after confirmation), and tool servers that declare the `email` connector |
| Home Assistant | Home tools: state, control, camera snapshots, with the person's own HA token |
| Mealie | The Chef agent |
| Jellyfin, Radarr, Sonarr, Prowlarr, SABnzbd, Deluge, Aurral, slskd, Navidrome, Jellyseerr, Audiobookshelf | The media agent |
| Tasks | Which task store a person uses: CalDAV VTODO by default (bundled Radicale, Nextcloud or any CalDAV server). Optional, for whoever already runs Vikunja: in *Connected modules*, connector `tasks`, set `backend = vikunja` plus `vikunja_url` and `vikunja_token`; it then takes precedence over CalDAV for that person only (the URL can also default install-wide through the `VIKUNJA_URL` env of brain-assist). The old install-wide Vikunja account (`TASKS_LEGACY_VIKUNJA`) was removed on 2026-10-13 |

Credentials go in the dashboard (**Settings → My connections**) or in the
environment. The resolution order is always registry first, environment second,
so an existing deployment configured through `.env` keeps working and can move
to the UI one service at a time. Secret fields are **encrypted at rest** with
AES-256-GCM once a key is configured (`CONNECTOR_KEY_FILE`; generate one with
`python -m brain_core.connector_crypto genkey`), bound to their owner, row and
field so a ciphertext copied elsewhere does not decrypt —
[`packages/brain_core/connector_crypto.py`](packages/brain_core/connector_crypto.py).

### Adding a connector is one file

Drop a `<service>.py` into `packages/brain_core/connectors/`. There is no list
to update, no compose file to touch, no UI code to change: the registry
discovers sibling modules and indexes the `Connector` subclasses, and the
settings form is generated from the field declarations.

A fully commented template, the house rules, and the traps worth knowing are in
[`packages/brain_core/connectors/CONTRIBUTING.md`](packages/brain_core/connectors/CONTRIBUTING.md).

> [!TIP]
> Point Claude Code, Cursor or Gemini CLI at `CONTRIBUTING.md` and an example such as
> [`miniflux.py`](packages/brain_core/connectors/miniflux.py), and ask: *«write a single-file ERI connector
> for `YOUR-SERVICE`»*. The template, the traps and the offline-test style are all in those two files.

Want to try ERI on your own notes with nothing else to install? The
[`local_folder`](packages/brain_core/connectors/local_folder.py) connector reads a plain
folder (an Obsidian vault, a Logseq graph, a NAS share) read-only:
[how to set it up](docs/install/quickstart.md#index-a-folder-of-notes-obsidian-logseq-nas).

---

## Bring your own model

**Any OpenAI-compatible endpoint works.** The code only needs
`/v1/chat/completions` and `/v1/embeddings` — plus `/v1/audio/transcriptions`
and `/v1/audio/speech` if you want voice — which is why this runs equally well
against OpenAI, Ollama, llama.cpp, vLLM, LiteLLM, OpenRouter, or whatever you
have behind a gateway. You configure it in the dashboard: base URL, key, model
name. You can even point the bulk work (distillation, auto-tagging) at a cheaper
model than the one used for answers, and the assistant keeps a small model
registry so each agent can use a different one.

> [!WARNING]
> The **embedding** model is different. Pick it at installation and leave it
> alone. Every chunk already indexed is a vector of a fixed width produced by
> one specific model; change the model and the width may no longer fit the
> column, and even at equal width the coordinates mean something else — search
> starts returning confident nonsense instead of failing loudly. Changing it is
> a migration: it means re-embedding the entire corpus.

---

## Authentication and multi-user

ERI Brain is genuinely multi-tenant, and the mechanism is worth understanding
before you expose anything.

**Login is OIDC**, handled by [oauth2-proxy](https://github.com/oauth2-proxy/oauth2-proxy)
sitting in front of the dashboard. Any provider works — Pocket ID, Authentik,
Keycloak, Auth0 are all fine; the project does not prescribe one. Apps, MCP
clients and agents use **per-person tokens** (`sbmcp_*`) minted in the
dashboard, each carrying the scope it may see; the Android apps can pair with a
QR code.

**Identity is decided by the port the request arrived on.** This is the part
that is not obvious. A proxy proves identity by *setting* headers like
`X-Forwarded-Email` — but those headers are exactly what an attacker would
forge, so no rule that inspects headers can tell an authenticated request from a
direct one. The only thing a client cannot lie about is which socket the request
came in through. So the dashboard listens on two ports: the LAN port never
produces an identity no matter what headers arrive, and a second port — not
published on the host, reachable only by the authenticating proxy — is the only
one where identity headers are believed. Everything else in that header family
is overwritten on the way through. The reasoning, and the nginx behaviours it
depends on, are documented at the top of
[`mem0-dashboard/nginx.conf`](mem0-dashboard/nginx.conf).

**Isolation is the default.** A newly created user sees themselves and nothing
else — they do not even know the others exist. Visibility is extended by
explicit grants, one row each:

- `member` — the user belongs to a shared container (a `family` scope holding
  the mortgage, the house, joint plans). Membership grants access to the
  container, **not** to the other members. Conversations of a shared account
  are stored once and visible to every member.
- `reader` — the user may read another account's *memories, journal and
  indexed documents*. Granted one person at a time. It is read-only, and it does
  not reach the grantor's live services (see below).

Neither is transitive. Access to a person's *services* is not a grant at all:
it lives in the services themselves, because every tool and agent acts with the
caller's own account (SPEC §31). The API enforces it: the CRM (Monica), the
calendar, finance (Wealthfolio), health (Open-Wearables), GPS location
(Dawarich), the live `ask` layers built on them, and the owner's own
integrations (wiki, projects, transformations) answer only to the person, the
groups they belong to, the agents they own, administrators and service
credentials. A `reader` grant gets `403 scope.services_not_shared` there.

**Administrators** create users and grants, can configure another person's
connected modules — every such action lands in an audit table (SPEC §32.6) —
and see the server's state, including a *System → Updates* view of which
containers are behind (an admin-only snapshot written by a host-side script;
no web-facing container gets the Docker socket). One non-negotiable exception:
other people's email addresses never appear in the "who can I see" listing, not
even for an admin.

**Agent users.** A user can be an AI agent with memories of its own, made
visible to selected people. This is precisely what the `reader` grant exists
for: an agent visible to one person and not to another used to be inexpressible
when visibility was inferred from shared group membership.

> [!CAUTION]
> The LAN port of the dashboard grants **project-administrator privileges** by
> design — it is the emergency access path for when OIDC is down. Do not expose
> that port beyond a trusted network, and do not port-forward it. Anything
> reachable from outside must go through the authenticating proxy.

**The dashboard's Chat tab** talks to the assistant as the signed-in person
without holding any token: nginx forwards `/assist/` with the OIDC e-mail and a
secret shared only with brain-assist (`ASSIST_PROXY_SECRET`), and refuses
cross-site requests. See SPEC §16.7.

The full model, including credential precedence (OIDC identity beats the admin
token, deliberately) is in
[`packages/brain_core/auth/README.md`](packages/brain_core/auth/README.md) and
[`packages/brain_core/scopes/README.md`](packages/brain_core/scopes/README.md).

---

## Connecting an AI client

Two MCP endpoints, both streamable-HTTP and both authenticated with a bearer
token you create in the dashboard:

| Endpoint | World |
|---|---|
| `http://<host>:8767/mcp` | Personal — memories, journal, documents, contacts, tasks |
| `http://<host>:8768/mcp` | Coding — session journal and code graph |

They work with Claude Code, the Claude desktop and web clients, and any other
MCP client. Remote clients that want OAuth with dynamic client registration use
the `auth` profile's `brain-mcp-oauth` and `coding-mcp-oauth` instead. A good
client calls `how_this_brain_works` once to learn the conventions,
`search_memories` at the start of a conversation, and `log_coding_session` at
the end of a development session.

Coding sessions of any coding CLI (Claude Code, Codex, Pi, QuERI...) are recorded
by [`integrations/eri-capture`](integrations/eri-capture/README.md) with a capture-only token (SPEC §810). Plugins for third-party agent hosts live in
[`integrations/`](integrations/README.md).

**Optional add-ons**

| Add-on | What it does |
|---|---|
| [Hermes memory provider](integrations/hermes/README.md) | Plugs ERI Brain into [Hermes Agent](https://github.com/NousResearch/hermes-agent) as its native memory: persona and relevant memories in every conversation, durable facts and conversation logs written back, identity→scope mapping fail-closed. Installed into a Hermes instance, never started by the compose. **ERI does not need Hermes**: `brain-assist` is the assistant harness; this add-on is only for people who already run Hermes |

**Optional / side services** — not published as images; you build them from
upstream on your machine, and ERI Brain works without them.

| Service | What it is | Why you would want it | How |
|---|---|---|---|
| [agentmemory](https://github.com/rohitg00/agentmemory) | Persistent memory of the coding agents (Claude Code, Pi, Hermes…): sessions, observations, lessons, context at session start. Runs on the [iii](https://github.com/iii-hq/iii) engine | It is the agents' long-term memory: `agentmemory-gateway` gives each person their own namespace, the dashboard's *AgentMem* tab and ERI Code's lessons read from it | Build it locally from upstream with the compose overlay, env vars and health check in [`docs/agentmemory.md`](docs/agentmemory.md). Not published because iii is Elastic-2.0 |

---

## Quickstart

**Guided install (recommended):** `./install.sh` sets up ERI on macOS (Docker
Desktop) or Linux. It asks for your OpenAI-compatible endpoint, generates the
internal secrets, starts the services and checks them end to end. Pick the
size when it asks, or up front with `--profile core|full|custom`: **core**
(default: ERI Brain alone, seven containers), **full** (core plus web search,
calendar and tasks on a bundled CalDAV server, file conversion: nothing of
yours behind them) or **custom** (asks about each piece; without a terminal
use `--with-search`, `--with-calendar`, `--with-convert`, `--with-rerank`).
With `-y` / `--non-interactive`, or when there is no terminal, it never asks and
installs **core** unless you pass `--profile` (or set `ERI_PROFILE`). Add
the rest piece by piece; *Settings → Features* shows what each row of the table
above still needs. The step-by-step guide is
[`docs/install/quickstart.md`](docs/install/quickstart.md). Platform notes (Linux, macOS, Unraid) and the ERI_HOST_PLATFORM profile: [`docs/install/README.md`](docs/install/README.md). The manual path follows.

> [!IMPORTANT]
> **One from-scratch install so far.** On 2026-10-21 the guided install ran on
> a clean Apple-Silicon Mac, following only the docs: about 7 minutes, every
> check green. One run is
> not many: expect to hit something on other hardware. Two things worth knowing
> in advance:
>
> - **The images live on GHCR and may still be private.** If `docker compose
>   up -d` reports `denied` while pulling, build them yourself — every service
>   also carries a `build:` section, so `docker compose build` needs no token.
> - **The reranker is optional** (`rerank` profile). On first start it
>   downloads roughly 2 GB of model weights (the image itself is about 5 GB, and
>   amd64 only). Search works without it; it just ranks worse.
>
> If you do run it, [say what broke](https://github.com/enricof64/eri/issues) —
> that report is the most useful contribution to this project right now.

```bash
git clone https://github.com/enricof64/eri.git
cd eri
cp .env.example .env
```

Fill in the handful of variables that are genuinely required:

| Variable | What it is |
|---|---|
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | The database. Any long password. |
| `BRAIN_ADMIN_TOKEN` | Administrative access to the APIs. Generate with `openssl rand -hex 32`. |
| `BRAIN_REST_TOKEN` | The service token containers use to talk to each other. Same generator. |
| `LLM_BASE_URL` / `LLM_MODEL` / `LLM_API_KEY` | Your OpenAI-compatible endpoint, reachable **from the containers** (behind a VPN such as Tailscale or WireGuard: keep it on, Docker Desktop uses it). Leave the key empty for local servers that do not ask for one. |
| `EMBED_MODEL` | The embedding model. Choose carefully — see the warning above. |

Then:

```bash
docker compose up -d
```

and open the dashboard at `http://localhost:8769`. From there: connect your
services under **Settings → My connections**, confirm the model configuration,
and trigger the first ingest.

That starts eight containers: PostgreSQL, the two APIs, the ingest
scheduler, the dashboard, the two MCP servers and brain-assist (port `8790`;
its model, voice and search settings go in an optional `brain-assist.env`, see
the comments in `docker-compose.yml`). The guided install's minimal profile
starts seven: the same without the coding MCP server (`eri-coding-mcp`).
Nothing else is needed to have a working brain. Optional profiles sit on top:

```bash
docker compose --profile auth up -d          # OIDC login + OAuth MCP endpoints
docker compose --profile code up -d          # code-graph tooling
docker compose --profile rerank up -d        # reranker (image ~5 GB, amd64 only, plus ~2 GB of weights at first start); also set RERANK_URL=http://reranker:7997
docker compose --profile search up -d        # web search (SearXNG); also set SEARXNG_URL=http://searxng:8080 in brain-assist.env
docker compose --profile calendar up -d      # bundled CalDAV server: calendar and tasks without Nextcloud
docker compose --profile convert up -d       # file conversion to PDF (Gotenberg); also set CONVERT_URL=http://gotenberg:3000
docker compose --profile chef up -d          # Chef agent tool server (experimental)
docker compose --profile finance up -d       # Finance agent tool server (experimental)
docker compose --profile health up -d        # Health agent tool server (experimental)
```

Each agent profile then needs its `scripts/register.py` run once, and its URL
trusted in brain-assist (`MCP_BROKER_TRUSTED` / `MCP_USER_CONNECTORS`, documented
in [`.env.example`](.env.example)). `wa-bridge` is the `whatsapp` profile; ERI
Code and the contacts stack are the overlays `docker-compose.code.yml` and
`docker-compose.contacts.yml` ([`docs/deploy/README.md`](docs/deploy/README.md));
`noop-bridge` has its own folder.

For anything reachable from outside your LAN, read
[`docs/deploy/`](docs/deploy/README.md) first: reverse proxy (Caddy, nginx,
Traefik), OIDC providers, backup and restore.

Leave `BRAIN_TRUST_IDENTITY_HEADER=0` until an authenticating proxy is actually
in front of the API. On an open network, trusting that header means anyone can
claim to be anyone.

Everything the containers keep lives in named Docker volumes — the database,
the semantic graph, the Markdown mirror. `docker compose down` leaves them
alone; `docker compose down -v` deletes them, which for the Markdown mirror is
not recoverable by re-running the ingest (it is incremental, and its watermark
does not move backwards).

> [!TIP]
> `SB_TAG` pins every image of the project at once. `./install.sh` on a fresh
> machine now writes an immutable one (a release, a `sha-` tag or `local-<commit>`
> for a local build) and only falls back to `latest`, with a warning, when it
> cannot resolve it. `latest` is wrong for anything that restarts by itself: a
> merge to `main` would change what you are running at the next reboot. Move
> to a newer version with `git pull && bash install/upgrade.sh` (backup first:
> [upgrade guide](docs/operate/upgrade.md)). The same installer generates the
> connector key (`secrets/connectors/connector.key`: back it up) and enforces
> REST auth; installs made before: `./install.sh --harden`.

### Environment variables

Every variable is documented inline in [`.env.example`](.env.example), grouped
by purpose and explaining which ones are worth setting versus configuring from
the UI. Nothing outside the core block is mandatory: a connector left empty is
simply skipped, and the system starts anyway.

---

## Where help is needed

Concretely, in rough order of usefulness:

1. **Somebody installing this on a machine that isn't the author's, and saying
   what happened.** One clean install on an Apple-Silicon Mac has worked;
   Linux hosts, Intel
   Macs and NAS boxes have no report yet. A bug report from such a run — the
   variable that was unclear, the container that never went healthy, the step
   the README skips — is worth more than any new feature. Same for the parts
   deliberately left out of the compose file (`vdirsyncer`, `agentmemory`,
   `wa-bridge`, ERI Code, the reverse-proxy setup in front of the `auth`
   profile): they are documented in place, not solved.
2. **New connectors.** One file, no plumbing — Readeck, Joplin, Obsidian
   vaults, Actual Budget are all natural fits, and Linkding, Miniflux and
   Karakeep are already in as worked examples to copy. Start from
   [`packages/brain_core/connectors/CONTRIBUTING.md`](packages/brain_core/connectors/CONTRIBUTING.md).
3. **New agents.** A tool server that verifies the broker's signed identity and
   works with the caller's own credentials —
   [`integrations/broker-example/`](integrations/broker-example/) is the
   smallest one, `integrations/mealie/` a complete one.
4. **A third language.** The dashboard is fully localised in English and
   Italian, with a linter in CI that fails on a missing key. Adding a language
   is a JSON file and an entry in the picker; [`docs/i18n.md`](docs/i18n.md) §4
   is the procedure. What is *not* localised, deliberately, is API error text:
   it is diagnostics, and it is English. The agents answer in the language
   of the person (English unless `ASSIST_LANG` says otherwise).
5. **Tests.** Offline suites — no network, no database, no containers — cover
   the auth and scope resolvers, the connector registry, the ingest pipeline,
   the RAG search path, brain-assist and every agent. Still bare: most
   ingestors other than Nextcloud, the multi-layer fusion behind `/v1/ask`, and
   everything whose semantics belong to PostgreSQL — queue leases, advisory
   locks, `websearch_to_tsquery` — which needs a container to mean anything.
6. **Documentation of real deployments.** [`docs/deploy/`](docs/deploy/) covers
   reverse proxies, OIDC providers and backup/restore, written by reading the
   code rather than by operating a cluster: every claim cites a file, and every
   procedure nobody has run says so. Corrections from someone who *has* run
   them are worth more than new sections.

See [CONTRIBUTING.md](CONTRIBUTING.md) for the practical details.

---

## Status

This is a working system that runs daily for a small household against a real
corpus, now being extracted into something anyone can install. The memory
layer (APIs, ingest, MCP servers, dashboard) is the most mature part. The
assistant runtime and the packaged agents are in daily use but move fast; the
Android apps are built and tested by CI but much of them has only been run on
an emulator; the desktop apps are unsigned pre-releases and the iOS app runs on
the simulator only; **ERI Code**, the **Finance**, **Health** and **Chef** agents,
the offline phone mode and the media agent integration are experimental (see
[Stable and experimental](#stable-and-experimental)). Expect rough edges, Italian-language comments and
SPEC sections, and a few modules under active migration — `packages/brain_core`
in particular is the new tree, integrated one piece at a time.

The design record lives in [`docs/brain-assist/SPEC.md`](docs/brain-assist/SPEC.md)
(the contract between server and apps, section by section),
[`docs/adr/`](docs/adr/) (architecture decisions) and each service's own README.

## Credits

ERI Brain builds on many open-source projects and on ideas from people who
shared them. [CREDITS.md](CREDITS.md) thanks the projects, people and work that
shaped its design; [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) lists the
third-party code, assets and dependencies with their licences and required
notices, including the optional services that are **not** open source
(noop_sync and NOOP are non-commercial) and the published images whose
dependencies carry copyleft terms.

## License

ERI is released under the **[GNU Affero General Public License v3.0 only](LICENSE)**
(AGPL-3.0-only); see also [NOTICE](NOTICE). Third-party components keep their
own licences: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

### Licensing

- **Today:** AGPL-3.0-only. If you run a modified ERI and let other people use
  it over a network, you must offer them the source of your modified version
  (plain-language note: [`docs/legal/licensing-notes.md`](docs/legal/licensing-notes.md)).
  Running it unmodified for yourself, your family or your company needs nothing.
- **Earlier releases stay MIT** for whoever already has them (text in
  [`LICENSES/MIT-pre-agpl.txt`](LICENSES/MIT-pre-agpl.txt)).
- **Commercial licences** (use without the AGPL obligations, for the code the
  author owns) may be available: open the
  [commercial licence request](https://github.com/enricof64/eri/issues/new?template=commercial-licence.yml).
- **Contributing:** sign off your commits (`git commit -s`), see
  [CONTRIBUTING.md](CONTRIBUTING.md) and [DCO](DCO).
