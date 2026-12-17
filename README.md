<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/logo-orb-dark.png">
    <img src="docs/img/logo-orb-light.png" width="112" alt="ERI Brain: the ERI orb">
  </picture>
</p>

<h1 align="center">ERI Brain</h1>

<p align="center">
  <b>A self-hosted platform for your everyday personal agent, built on a portable memory. Local-first.</b>
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: MPL-2.0" src="https://img.shields.io/badge/License-MPL--2.0-blue.svg"></a>
  <a href="https://github.com/enricof64/eri/actions/workflows/pr.yml"><img alt="CI" src="https://github.com/enricof64/eri/actions/workflows/pr.yml/badge.svg"></a>
  <a href="https://docs.docker.com/compose/"><img alt="Docker Compose" src="https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white"></a>
  <a href="https://github.com/pgvector/pgvector"><img alt="PostgreSQL + pgvector" src="https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white"></a>
  <a href="CONTRIBUTING.md"><img alt="PRs welcome" src="https://img.shields.io/badge/PRs-welcome-brightgreen.svg"></a>
</p>

ERI Brain is a self-hosted platform for the personal agent you use every day: chat, agents, a
voice assistant, projects and tasks, on the web, Android, iOS and desktop. Underneath it sits a
memory layer that gathers what is already scattered across the services you run (files, scans,
photos, calendar, notes, contacts, mail) into one place you can question in plain language, and
that any [MCP](https://modelcontextprotocol.io/) client can use too. It is built for a person or a
household that already self-hosts a few things: everything stays on your machine, you pick the
model (any OpenAI-compatible endpoint, local or cloud), and each person gets an assistant that
only ever touches *their* accounts. It is aimed at daily use and small projects.

ERI is modular. Memory, tasks, notes, calendar and chat are native modules that work on their
own; for several of them you can instead plug in an external service (tasks run on ERI's own
store or on a tracker you already use, such as Vikunja). Connectors are single files and models
are interchangeable. More integrations are a direction, not a
feature: the [status table](#what-works-today) says what exists.

## History: how it started

ERI began as a portable memory layer and nothing more: a "brain" that connects over MCP to
whatever agent harness you use, so that changing platform means neither reconfiguring anything
nor losing what the system learned about you. That still works today, and it is still the most
mature part: Claude Code, Cursor, Hermes, Open WebUI or any MCP client can use the Brain without
ERI's own assistant. Over time it grew into the platform described above (its own assistant,
agents, voice, projects, tasks and apps), keeping the same principle: native modules plus
external services you can plug in. Why it is built this way, question by question: the
[Architecture FAQ](docs/ARCHITECTURE-FAQ.md) and the [architecture map](docs/ARCHITECTURE.md).

> [!TIP]
> **Already use Hermes, Claude Code, Cursor or Open WebUI? Keep them.** You can use ERI Brain only as
> the document and multi-user memory layer you plug into them:
> - **Hermes Agent**: [`integrations/hermes`](integrations/hermes/README.md) is a native memory provider
>   (persona and relevant memories in every conversation, durable facts written back, per-person scopes).
> - **Claude Code, Cursor, Gemini CLI and any MCP client**: point them at `http://<host>:8767/mcp`
>   (personal memory and documents) and `:8768/mcp` (coding sessions), with a token from the dashboard
>   ([how](docs/guide/authentication.md#connecting-an-ai-client)).
> - **Open WebUI and any OpenAI-compatible client**: ERI's assistant is an OpenAI-compatible API
>   (`/v1/chat/completions` on `brain-assist`), and the MCP endpoints above also work as tool servers.
>
> ERI's own assistant, apps and voice are optional. **Memory only, no assistant:**
>
> ```bash
> git clone --depth 1 https://github.com/enricof64/eri.git && cd eri
> ./install.sh --profile memory          # 5 containers: Postgres, API, search, dashboard, MCP
> # --with-documents adds the ingest container (connectors, a folder of notes); --with-coding-mcp the Coding MCP on :8768
> ```
>
> It asks for a model endpoint, checks the MCP endpoint end to end and prints the URL and how to mint a token.
> What runs and what is left out: [the memory profile](docs/install/memory-profile.md).

<p align="center">
  <img src="docs/assets/live-brain.webp" width="720" alt="The Live Brain View: memories lighting up on the graph while the assistant answers (synthetic demo data)">
  <br><sub><b>Live Brain View</b> (opt-in, owner-only): the graph lights up with the memories the assistant recalls. Synthetic demo data.</sub>
</p>

## What it does in daily use

- **Ask your documents.** «What does the boiler contract say about cancellation?» Hybrid search over your files and scans, answered with numbered citations.
- **Let it remember.** «Remember that Sam is allergic to peanuts.» Short durable facts, per person, searchable later by any client.
- **Start the day with a brief.** Calendar, tasks and reminders in one morning summary, planned by a small agent (*ERI Agenda*).
- **Use agents.** Packaged agents for recipes, portfolio and health data (experimental), or build your own in the Studio.
- **Talk to it.** Voice in and out over any OpenAI-compatible audio API; voice notes become journal entries.
- **Triage mail.** It reads and sorts your mailboxes; it sends only after you approve.
- **Take it with you.** Android apps, desktop apps, a WhatsApp channel and an OpenAI-compatible API.

## Why it is different

- **Local models first.** Any OpenAI-compatible endpoint works; `--with-models` can even run one for you. Cloud models are an opt-in, per person, with a click before anything leaves the server.
- **You own the data.** PostgreSQL in your Docker volumes, and a plain Markdown mirror of every document, so the corpus stays portable.
- **Per-person privacy.** A new user sees only themselves; sharing is an explicit grant. Agents act with the caller's own credentials, never a service account ([Privacy and security](docs/privacy-and-security.md)).
- **One-file connectors.** A connector is a single Python file; the pipeline does the rest ([catalog](packages/brain_core/connectors/README.md)).
- **Safe by design.** The design assumes something will go wrong: anything that writes or sends (mail, calendar, files, server actions) waits for your approval; connector secrets are encrypted per user at rest; and what comes from outside (web pages, mail, tool results) reaches the model as data to read, never as instructions ([Privacy and security](docs/privacy-and-security.md)).
- **No lock-in.** MPL-2.0, standard Docker Compose, standard MCP, your model, your storage.

## Why it works well with local models

- **Any OpenAI-compatible endpoint**: llama.cpp, llama-swap, Ollama, vLLM or a paid API; [`docs/install/models.md`](docs/install/models.md) sizes the hardware.
- **Tool packs** (`AGENT_TOOL_PACKS`, off by default): a scoped agent's big connector is loaded on demand instead of declaring all its schemas, which saves thousands of tokens per turn ([SPEC 745](docs/brain-assist/spec/0745-agent-tool-packs.md)).
- **Cache discipline**: the tool block is byte-identical between turns, the system prompt carries no date or time (they travel in the turn's context block) and its blocks come in a fixed order with the persona last, so llama.cpp reuses the prompt cache ([SPEC 17.3](docs/brain-assist/spec/0017-custom-agents-and-open-webui-import.md), [114](docs/brain-assist/spec/0114-the-system-prompt-follows-the-client-and-the-configuration.md)).
- **Less work for the model**: counting documents is an exact count over the index, not an estimate from search hits ([SPEC 118](docs/brain-assist/spec/0118-document-query-list-and-count-documents-not-chunks.md)).
- **Cloud only on your click**: when the local GPU is busy, the assistant shows a card offering an API model; nothing is sent off the machine unless you choose it ([SPEC 198](docs/brain-assist/spec/0198-everyday-driver-busy-offer-cloud-lane-crash-detector.md)).
- **Measure before you switch**: a fixed synthetic set compares two models or two prompts ([model A/B eval](docs/dev/eval-ab.md)).
- **Offline phone mode** exists, but is experimental (see the status table).

## Quickstart

You need Docker and an OpenAI-compatible model endpoint (or `--with-models`, below).

<p align="center">
  <img src="docs/assets/ui-demo.gif" width="800" alt="A 30-second tour: ./install.sh, the welcome assistant, the get-to-know-each-other interview, the Today page, a memory saved and recalled in the chat, and the Memories tab (synthetic data)">
  <br><sub>30 seconds, sped up, on a fresh throw-away install: three lines in <code>.env</code>, <code>./install.sh</code>, the interview, one memory saved and recalled. The real UI with synthetic data and a scripted stand-in model so it can be repeated: <code>scripts/readme-demo/record.sh</code> regenerates it.</sub>
</p>

```bash
git clone --depth 1 https://github.com/enricof64/eri.git && cd eri
cp .env.essential .env        # fill the three model lines
./install.sh                # generates the secrets, starts the stack, checks it end to end
```

Three env files: `.env.essential` (the minimum, start here), `.env.example` (the standard settings, the next step) and `.env.full` (every variable, generated, reference only). `.env.essential` is the whole first-install configuration (blank secrets are generated, blank user lines are asked; the embedding model cannot change after the first document):

```bash
LLM_BASE_URL=
LLM_API_KEY=
LLM_MODEL=
EMBED_MODEL=bge-m3           # must output 1024 dimensions
BRAIN_DEFAULT_USER=
BRAIN_PRIMARY_NAME=
BRAIN_PRIMARY_EMAIL=
TZ=
POSTGRES_PASSWORD=
BRAIN_ADMIN_TOKEN=
BRAIN_REST_TOKEN=
```

Open the dashboard at `http://localhost:8769`, connect a service under *Settings → My connections*
and trigger the first ingest. No services to connect? The
[`local_folder`](packages/brain_core/connectors/local_folder.py) connector indexes a plain folder
([Obsidian, Logseq, a NAS share](docs/install/quickstart.md#index-a-folder-of-notes-obsidian-logseq-nas)).

Choose the size when the installer asks, or with flags: `--profile essential` (default, `core` still accepted; seven
containers), `--profile memory` (no assistant: five, [details](docs/install/memory-profile.md)), `--profile full` (adds web search, a bundled CalDAV calendar and tasks server,
file conversion), `--profile custom` with `--with-search --with-calendar --with-convert --with-rerank`,
and `--with-models` to run local models (hardware tiers in [docs/install/models.md](docs/install/models.md)).
The reranker is optional and large (about 5 GB image, amd64 only, about 2 GB of weights at first
start). `-y` never asks and installs ERI essential. A casual visitor can keep the download small with
`git clone --depth 1` (or `--filter=blob:none`). Platform notes, manual path and compose profiles:
[Install](docs/install/README.md), [Manual install](docs/install/manual-install.md),
[Self-hosting](docs/self-hosting.md).

> [!IMPORTANT]
> **Honest status of the installer.** The guided install has been run from scratch once, on a clean
> Apple-Silicon Mac, following only the docs (about 7 minutes, every check green). Expect to hit
> something on other hardware, and [tell us what broke](https://github.com/enricof64/eri/issues).
> The images are on GHCR and may still be private: if `docker compose up -d` says `denied`, run
> `docker compose build` (every service has a `build:` section).

## What works today

**ERI essential** (the base package) needs only Docker and a model endpoint: chat, memories, documents, the MCP server and
weather. The rest needs a **provider** (a service each person links under *Settings → Connected
modules*) or an optional compose profile. Settings → Features shows what each row still needs.

| Area | Status | Needs |
|---|---|---|
| Chat, memories, journal, documents (hybrid RAG), MCP server, dashboard | **Stable** | essential |
| Android apps (core) | **Stable** | essential; many app features have only run on an emulator (see Status). iOS: see Apps and clients |
| Tasks (ERI Task) | Stable | CalDAV: the bundled `calendar` profile, Nextcloud or any CalDAV server. A person who already runs Vikunja can use it instead (optional, per person) |
| Calendar, files, notes, scans, photos, contacts, mail, home | Stable | the matching [connector](packages/brain_core/connectors/README.md) (Nextcloud, Paperless-ngx, Immich, Monica, IMAP/SMTP, Home Assistant…) |
| Web search, file conversion, reranking, WhatsApp, sign-in for several people | Stable | profiles `search`, `convert`, `rerank`, `whatsapp`, `auth` (any OIDC provider) |
| Chef, Finance and Health agents, ERI Code, offline phone mode | **Experimental** | their APIs and data can change between releases (ERI Architect is off by default); do not rely on them for decisions that matter |

Nextcloud is optional. Notes (ERI's own store), tasks and calendar (the bundled CalDAV server or any
CalDAV server) and chat work without it; files can be indexed from a plain folder with the
[`local_folder`](packages/brain_core/connectors/local_folder.py) connector (an Obsidian vault, a NAS share), and
contacts sync over CardDAV. What still needs a specific service: scanned documents (Paperless-ngx),
photos (Immich), the CRM view (Monica). Providers are pluggable and others can sit next to them. The full table
with every provider and the stable/experimental policy: [What ERI can do](docs/guide/features.md).

## Apps and clients

| Client | State |
|---|---|
| **ERI Chat**, **ERI Brain**, **ERI Note**, **ERI Task** (Android) | CI-built and signed; install from [GitHub Releases](https://github.com/enricof64/eri/releases) with [Obtainium](https://github.com/ImranR98/Obtainium) |
| Desktop (macOS, Windows): **ERI Chat**, **ERI Brain**, **ERI Note**, **ERI Task** | unsigned pre-releases, four native shells around the web clients your server already serves ([`apps/eri-desktop`](apps/eri-desktop/README.md)) |
| iOS apps | in internal TestFlight testing on physical devices; not on the App Store yet |
| `eri` CLI, MCP clients (Claude Code, Cursor…) | endpoints `:8767/mcp` (personal) and `:8768/mcp` (coding; both served by the one `eri-mcp` container), bearer token from the dashboard |

Details: [apps](apps/README.md), [connecting an AI client](docs/guide/authentication.md#connecting-an-ai-client).

## Documentation map

| I want to… | Read |
|---|---|
| Install and run it | [Quickstart](docs/install/quickstart.md), [Self-hosting](docs/self-hosting.md), [Upgrade](docs/operate/upgrade.md), [Record coding sessions](docs/install/code-session-capture.md) |
| Know what it can do and what each feature needs | [What ERI can do](docs/guide/features.md), [Using ERI](docs/guide/using-eri.md) |
| Understand how it fits together | [Architecture](docs/ARCHITECTURE.md), [Architecture FAQ: why it is built this way](docs/ARCHITECTURE-FAQ.md), [the assistant and agents](docs/guide/assistant.md), [SPEC](docs/brain-assist/SPEC.md), [ADRs](docs/adr/) |
| Configure it | [`.env.essential`](.env.essential), [`.env.example`](.env.example), [`.env.full`](.env.full), [environment reference](docs/operate/env-reference.md), [configuration](docs/operate/configuration.md) |
| Secure it and keep my data | [Privacy and security](docs/privacy-and-security.md), [erasure, export and compliance documents](docs/privacy/README.md), [authentication](docs/guide/authentication.md), [deploy and backup](docs/deploy/README.md) |
| Connect my services or my own model | [Connectors and models](docs/guide/connectors-and-models.md), [connector catalog](packages/brain_core/connectors/README.md) |
| Use the apps | [Apps](apps/README.md), [Android](apps/brain-android/README.md) |
| Contribute | [CONTRIBUTING.md](CONTRIBUTING.md), [developer guides](docs/dev/README.md), [where help is needed](docs/guide/help-wanted.md) |

## Status, credits, licence

Built for my own daily use and shared as-is under MPL-2.0. It is actively maintained as long as I rely on it every day, but it is a side project with no support SLA: if you need a feature or a connector, PRs are welcome. For company deployments or dedicated setup help, feel free to reach out.

A working system that runs daily for a small household against a real corpus, now being extracted
into something anyone can install. The memory layer (APIs, ingest, MCP, dashboard) is the most mature
part; the assistant runtime moves fast; many app features have only run on an emulator. Expect rough
edges and some Italian comments and SPEC sections from the project's early history.

ERI builds on many open-source projects: see [CREDITS.md](CREDITS.md) and
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) (including optional services that are not open source).

Licensed under the **[Mozilla Public License 2.0](LICENSE)** (see [NOTICE](NOTICE)): use it, modify it
and run it for yourself, your family or your company with no obligation. The copyleft is per file: if you
distribute a file of ERI you modified, that file stays MPL-2.0 and you share its source; your own new files can
have any compatible licence ([what it means in practice](docs/LICENSING.md)). Earlier releases stay MIT for whoever
has them ([text](LICENSES/MIT-pre-agpl.txt)).
ERI uses [Weblate](https://hosted.weblate.org/projects/eri/) for translations (project page: placeholder until the project is approved); see [CONTRIBUTING.md](CONTRIBUTING.md#translations).

Contributions need no signature: you offer them under MPL-2.0 and keep your copyright. See [CONTRIBUTING.md](CONTRIBUTING.md).
