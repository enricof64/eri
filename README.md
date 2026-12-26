<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/logo-orb-dark.png">
    <img src="docs/img/logo-orb-light.png" width="112" alt="ERI Brain: the ERI orb">
  </picture>
</p>

<h1 align="center">ERI</h1>

<p align="center">
  <b>Your everyday personal agent (ERI Chat) on a portable, self-hosted memory (ERI Brain). Local-first.</b>
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: MPL-2.0" src="https://img.shields.io/badge/License-MPL--2.0-blue.svg"></a>
  <a href="https://github.com/enricof64/eri/actions/workflows/pr.yml"><img alt="CI" src="https://github.com/enricof64/eri/actions/workflows/pr.yml/badge.svg"></a>
  <a href="https://docs.docker.com/compose/"><img alt="Docker Compose" src="https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white"></a>
  <a href="https://github.com/pgvector/pgvector"><img alt="PostgreSQL + pgvector" src="https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white"></a>
  <a href="CONTRIBUTING.md"><img alt="PRs welcome" src="https://img.shields.io/badge/PRs-welcome-brightgreen.svg"></a>
</p>

ERI is a self-hosted personal agent built on a portable memory: chat, agents, voice, projects and tasks
on the web, Android, iOS and desktop, over a memory layer that gathers your files, scans, photos, calendar,
notes, contacts and mail into one place any [MCP](https://modelcontextprotocol.io/) client can question.
Everything stays on your machine, you pick the model (any OpenAI-compatible endpoint, local or cloud), and
each person gets an assistant that only touches *their* accounts, and names it as they like (*ERI* is the name
of the platform; the assistant's name is each person's choice, [ADR 15](docs/adr/0015-per-person-assistant-name.md)). It is built for a person or household that
already self-hosts a few things.

**New here? [Start here](docs/START-HERE.md)**: where to begin as a user, an admin or a contributor, and which
folders hold each part.

## Repository map

The folder list above is long because each service keeps its own top-level folder (folder = compose service =
image). This is the short version:

| Area | What it is | Where |
|---|---|---|
| **Core** (memory layer) | API, document search, ingest, MCP servers, dashboard, the core image | [`eri-brain-api`](eri-brain-api/), [`eri-rag-api`](eri-rag-api/), [`eri-brain-ingest`](eri-brain-ingest/), [`eri-mcp`](eri-mcp/), [`eri-brain-mcp`](eri-brain-mcp/), [`eri-core`](eri-core/), [`eri-brain-dashboard`](eri-brain-dashboard/), shared library [`packages/brain_core`](packages/brain_core/), [`shared`](shared/) |
| **Assistant** | chat, voice, agents, tools, approvals | [`brain-assist`](brain-assist/) |
| **Native add-ons** (Files, Share, Search, Mail, Contacts and calendar, Finance engine) | one Rust workspace | [`rust/`](rust/) (`crates/`, `bins/`) |
| **Add-on services** | ERI Code, attachments, browser, messaging bridges, contact sync, specialised agents | `code-*`, [`codegraph`](codegraph/), [`docs-index`](docs-index/), [`eri-coding-mcp`](eri-coding-mcp/), `attachment-*`, [`browser-agent`](browser-agent/), [`wa-bridge`](wa-bridge/), [`matrix-login-proxy`](matrix-login-proxy/), [`vdirsyncer`](vdirsyncer/), [`noop-bridge`](noop-bridge/), [`integrations/`](integrations/), [`tax-packs`](tax-packs/) |
| **Client apps** | Android and iOS (one Kotlin Multiplatform build), desktop, the `eri` terminal | [`apps/`](apps/README.md), [`apps/eri-cli`](apps/eri-cli/) |
| **Install and run** | installer, compose files, bundled models | [`install.sh`](install.sh), [`install/`](install/), `docker-compose*.yml`, [`models/`](models/), [`.env.essential`](.env.essential) |
| **Docs and design** | guides, operations, developer docs, numbered SPEC, ADRs, icons | [`docs/`](docs/README.md), [`design/`](design/) |
| **Repo tooling** | CI, scripts, tests, translations | [`.github/`](.github/), [`scripts/`](scripts/README.md), [`tests/`](tests/), [`tests-realdb/`](tests-realdb/), [`i18n/`](i18n/README.md), [`weblate/`](weblate/README.md) |

## Pick your entry point

| | **I use ERI** (user) | **I run ERI** (admin) |
|---|---|---|
| **Product** | **ERI Chat**: the assistant you talk to, with its projects, agents and ERI Code; `eri` is its terminal | **ERI Brain**: the memory, documents and MCP layer, and the modular install the assistant runs on |
| **Needs** | A server set up by the admin (you, on a home install). `eri` in a terminal and the phone's on-device mode work without one | A machine with Docker |
| **Start here** | [ERI Chat guide](docs/guide/eri-chat.md) | [Quickstart](#quickstart) below, then [Install](docs/install/README.md) |
| **Then** | [Apps and clients](#apps-and-clients), [Using ERI](docs/guide/using-eri.md) | [Self-hosting](docs/self-hosting.md), [Modular install](docs/operate/modular-core.md), [Configuration](docs/operate/configuration.md) |

> [!TIP]
> **Already use Hermes, Claude Code, Cursor or Open WebUI? Keep them.** Use ERI Brain only as the memory and
> document layer: point any MCP client at `http://<host>:8767/mcp` (memory, documents) and `:8768/mcp` (coding
> sessions) with a token from the dashboard ([how](docs/guide/authentication.md#connecting-an-ai-client)); Hermes has a
> native provider ([Hermes as a memory layer](docs/install/hermes-memory-layer.md)); the assistant is also an
> OpenAI-compatible API (`/v1/chat/completions`).

## The products

ERI is one server with optional modules. Labels are honest: **Stable** = used daily; **Beta** = works, thin real-world
testing; **Behind a flag** = built, off until you switch it on; **Early** = a slice exists, not a finished product.

| Product | What it is | Status | Docs | Enable |
|---|---|---|---|---|
| **ERI Brain** | The memory: memories, journal, documents, MCP, dashboard | **Stable** | [Features](docs/guide/features.md) | core, `--profile memory` |
| **ERI Chat** | The assistant: chat, voice, agents, approvals. Each person names their own (`Your name is X`) | **Stable** | [ERI Chat](docs/guide/eri-chat.md) | `--profile essential` (default) |
| **ERI Note, Task** | Small notes and tasks apps on the same server (Android, iOS) | Beta | [Apps](apps/README.md) | install the app |
| **ERI Files** | Your own drive: spaces, versions, trash, sync clients, Mac folder sync | Beta, runs next to your current file server | [Guide](docs/guide/eri-files.md), [server](docs/dev/eri-files.md) | operator, [migration](docs/operate/files-migration.md) |
| **ERI Share** | Link for people with no account: password, expiry, lockout, virus scan, public gateway | Behind a flag | [Guide](docs/guide/eri-share.md), [operate](docs/operate/eri-share.md) | `ERI_FILES_PUBLIC_LINKS=1` + gateway |
| **ERI Archive** | Android file manager: phone files, ERI Files, Downloads of all your devices | Early, Android only | [Guide](docs/guide/eri-archive.md) | install the app |
| **ERI Mail** | Mail client over any mailbox; a secretary answers strangers; owner intake; abuse flow; Rust core | Beta, read-only first, all off by default, not checked on a real mailbox | [Client](docs/operate/mail-client.md), [intake](docs/operate/mail-intake.md), [Rust core](docs/dev/eri-mail.md) | per mailbox; core: profile `mail-core` |
| **ERI Finance** | Budget and cash (envelopes, free margin, cash-flow, activity), bank Connections through a licensed aggregator, own store and ledger | Experimental. Native mode behind a flag | [Budget and cash](docs/guide/finance-budget.md), [native](docs/operate/finance-native.md), [Connections](docs/dev/eri-finance-connections.md) | profile `finance`, `FINANCE_NATIVE_ENABLED=1` |
| **ERI Search** | Web search gateway: provider chain, daily and monthly caps, cache | Optional, off until a provider is set | [Guide](docs/guide/eri-search.md), [operate](docs/operate/eri-search.md) | profile `search-gateway` |
| **ERI Code** | Sandboxed coding sessions, egress gateway, approval policy | Experimental | [Gateway](docs/operate/code-gateway.md), [ADR 4](docs/adr/0004-eri-code-read-only-auto-approval.md) | `docker-compose.code.yml`, profile `code-gateway` |
| **ERI Messaggi** | Messaging on your own Matrix server, with bridges | Early, Android | [Apps](docs/guide/modules/android-apps.md), [WhatsApp](docs/guide/modules/whatsapp.md) | `docker-compose.matrix.yml` |
| **Contacts and calendar (PIM)** | Native CardDAV/CalDAV store | Early: schema flag off, no import, no deploy | [Design](docs/dev/eri-pim.md) | not yet |
| **Hermes as memory layer** | Use ERI as the memory of an existing Hermes agent | Beta | [Guide](docs/install/hermes-memory-layer.md) | `--profile memory` |
| **Voice** | Speech in and out; custom wake word made from the assistant's name; per-person voice profile (Android) | Beta | [Wake word](docs/dev/wake-word-name.md), [profile](docs/dev/voice-profile.md) | profile `voice` |

Security in one line each ([SECURITY.md](SECURITY.md), [Privacy and security](docs/privacy-and-security.md)): text from
strangers in a tracker is quarantined until you approve it; mail and web text is classified for prompt injection and treated
as data; ERI Code full access goes out only through an allow-list gateway; anything that writes or sends waits for your
approval; a privacy guard checks what is published ([guard](docs/dev/privacy-guard.md)).

<p align="center">
  <img src="docs/assets/live-brain.webp" width="720" alt="The Live Brain View: memories lighting up on the graph while the assistant answers (synthetic demo data)">
  <br><sub><b>Live Brain View</b> (opt-in, owner-only). Synthetic demo data.</sub>
</p>

## What it does in daily use

- **Ask your documents.** Hybrid search over your files and scans, answered with numbered citations.
- **Let it remember.** Short durable facts, per person, searchable later by any client.
- **Start the day with a brief.** Calendar, tasks and reminders in one summary (*ERI Agenda*).
- **Use agents.** Build your own in the Studio; packaged Chef, Finance and Health agents are experimental.
- **Talk to it.** Voice in and out over any OpenAI-compatible audio API.
- **Triage mail.** It reads and sorts mailboxes; it sends only after you approve.
- **Let agents work in the background (opt-in).** Proactive agents react to mail, events and webhooks. They start in shadow mode (they log what they would do), a storm guard caps the triggers, and anything that writes or sends waits for your approval on a chat card or a phone notification. Crews (experimental) put several agents on one goal.
- **Work on projects and code.** Projects keep chats, tickets and folders together; ERI Code runs sandboxed coding sessions from the chat, and the `eri` terminal brings the same agent with the same approval policy (experimental).

Principles: local models first, cloud only on your click; you own the data (PostgreSQL plus a Markdown mirror);
per-person privacy; anything that writes or sends waits for approval; what comes from outside reaches the model
as data, never as instructions ([Privacy and security](docs/privacy-and-security.md)). MPL-2.0, Docker Compose,
standard MCP. More: [What ERI can do](docs/guide/features.md), [Architecture FAQ](docs/ARCHITECTURE-FAQ.md).

## Quickstart

You need Docker and an OpenAI-compatible model endpoint (or `--with-models`, below).

<p align="center">
  <img src="docs/assets/ui-demo.gif" width="800" alt="A 30-second tour: ./install.sh, the welcome assistant, the interview, the Today page, a memory saved and recalled in the chat, and the Memories tab (synthetic data)">
  <br><sub>30 seconds, sped up, on a throw-away install with synthetic data and a scripted stand-in model: <code>scripts/readme-demo/record.sh</code> regenerates it.</sub>
</p>

```bash
curl -fsSL https://github.com/enricof64/eri/releases/latest/download/get.sh | sh
```

This downloads a ~120 KB **install bundle** (the installer and its compose files, not the repository),
checks its SHA-256 **before unpacking anything**, unpacks it into `./eri` and runs `./install.sh`
(your options go after `sh -s --`, e.g. `| sh -s -- --profile memory --topology core`). `latest` is always
the newest **stable** install release: images pinned to one tested set. Rather read it first?

```bash
curl -fsSLO https://github.com/enricof64/eri/releases/latest/download/get.sh
less get.sh                                  # 40 lines of POSIX sh
sh get.sh --dry-run                          # same options as ./install.sh; --dry-run changes nothing
```

Pin a version with `--version 1.2.0`; the **dev** channel (newest main, the owner's test channel) with
`--channel dev`. Details, the checksum and what the bundle contains: [Install without git](docs/install/quickstart.md#install-without-git).
The bundle installs from the published images; to build them yourself, clone instead:

```bash
git clone --depth 1 https://github.com/enricof64/eri.git && cd eri
cp .env.essential .env        # fill the three model lines
./install.sh                  # generates the secrets, starts the stack, checks it end to end
```

`.env.essential` is the whole first-install configuration (blank secrets are generated, blank user lines are
asked; the embedding model cannot change after the first document). `.env.example` has the standard settings;
every variable is documented in [the configuration reference](docs/operate/configuration.md).

Open the dashboard at `http://localhost:8769`, connect a service under *Settings, My connections* and trigger
the first ingest. No services to connect? The [`local_folder`](packages/brain_core/connectors/local_folder.py)
connector indexes a plain folder ([Obsidian, Logseq, a NAS share](docs/install/quickstart.md#index-a-folder-of-notes-obsidian-logseq-nas)).

### Install sizes

ERI is three classes: the **core** (memory: API, document search, dashboard, MCP), the **assistant**
(`brain-assist`: chat, agents, voice, tasks) and **add-ons** (optional agents and services). Pick one with
`--profile`:

| Profile | What you get | Containers (core topology / split topology) |
|---|---|---|
| `memory` | Core only, no assistant; add `--with-documents` for ingest | 2 (3 with documents) on a new install; 5 (6) split |
| `essential` (default) | Core plus the assistant and ingest | **4** on a new install (core topology, the default); 7 with `--topology split` |
| `full` | Essential plus web search, CalDAV calendar and tasks, file conversion | 11 (split is the default for `full`); 8 with `--topology core` |

Install tested on 2026-12-18 from the published images on an Intel i7-14700K Unraid 7.3 (Linux x86_64) host with Docker 29.5.3: `--profile memory` reaches healthy in about 45 s with 2 containers and about 0.45 GiB RAM, and the default `essential` install in about 60 s with 4 containers and about 0.65 GiB RAM (both core topology, now the default for a new install), both against a stand-in model endpoint. Apple Silicon and other machines were not tested in this run.

`--with-models` runs local models for you (split topology only; [hardware tiers](docs/install/models.md)). The
reranker is optional and large (about 5 GB image, amd64 only) and adds one container. The counting rules and
the move between topologies: [Modular install](docs/operate/modular-core.md#counts),
[memory profile](docs/install/memory-profile.md). Platform notes: [Install](docs/install/README.md),
[Manual install](docs/install/manual-install.md), [Self-hosting](docs/self-hosting.md).

> [!IMPORTANT]
> **Honest status of the installer.** The guided install has been run from scratch once, on a clean
> Apple-Silicon Mac, following only the docs (about 7 minutes, every check green). Expect to hit something on
> other hardware, and [tell us what broke](https://github.com/enricof64/eri/issues). The images are public on
> GHCR; if a pull fails, `docker compose build` builds them locally.

## What works today

| Area | Status | Needs |
|---|---|---|
| Memories, journal, documents (hybrid RAG), MCP server, dashboard | **Stable** | core |
| Chat and the assistant | **Stable** | essential |
| Tasks, calendar, files, notes, scans, photos, contacts, mail, home | Stable | the matching [connector](packages/brain_core/connectors/README.md) |
| Android apps | **Released**, signed APKs | ERI Chat and Brain are used every day on a real phone; the satellite apps (Note, Task, Message, Phone) and other hardware are less proven: [testing status](apps/brain-android/docs/testing-status.md) |
| Chef, Finance and Health agents, ERI Code, offline phone mode, **Crews** | **Experimental** | APIs and data can change between releases |

The full table with every provider and the policy: [What ERI can do](docs/guide/features.md).

## Apps and clients

You do not need all of them. ERI is one server with a few small clients: start with **ERI Chat** or the web UI, and add the rest only if you want them.

| Tier | Clients | What they are |
|---|---|---|
| **Core** | **ERI Chat**, **ERI Brain**, the web UI (and its desktop wrapper) | Chat is the assistant you talk to every day. Brain is the hub app: it holds your server profile and the other apps can reuse it ("Use the ERI Brain profile", confirmed each time) instead of pairing again; it also has the Today view and the side-key assistant. Every app can also pair and run on its own. |
| **Light companions** (optional) | **ERI Note**, **ERI Task** | Small dedicated clients on the same server (notes in ERI's own store or in Nextcloud Notes, tasks on any CalDAV server), so the chat app stays lean. Each one works alone. |
| **Server-side add-ons** (optional) | **ERI Files**, **ERI Mail**, **ERI Finance**, **ERI Archive** | Android apps for the add-ons above (Files and Finance also on iOS), released like the others as dev pre-releases; each needs the matching module on your server. |
| **Personal extras** (optional) | **ERI Message**, **ERI Telefono** | Android only, and not part of the base stack. Message is a client for your own Matrix server (you need one); Telefono is a secondary dialer with a call plan and a Brain card for the contact. |

| Platform | State |
|---|---|
| Android (every app) | Signed APKs on [GitHub Releases](https://github.com/enricof64/eri/releases), one release per app (tags `<app>-v1.1.N`, for example `chat-v1.1.24`); install with [Obtainium](docs/guide/obtainium.md); stable by default, dev builds are pre-releases (opt in) |
| iOS (Brain, Chat, Note, Task; Files and Finance projects exist) | Internal TestFlight testing, built and signed in CI (upload only on an explicit request, [CI policy](docs/dev/ci-policy.md)); not on the App Store and not yet a daily driver |
| Desktop (macOS, Windows) | Unsigned pre-releases: [`apps/eri-desktop`](apps/eri-desktop/README.md) |
| `eri` CLI (QuERI), version 0.5.0 | [ERI CLI](docs/guide/modules/eri-cli.md) |
| MCP clients (Claude Code, Cursor...) | `:8767/mcp` and `:8768/mcp`, bearer token from the dashboard |

<p align="center">
  <img src="docs/assets/eri-chat.webp" width="720" alt="A short ERI Chat demo: a question, a memory search and a weather check, an answer that cites its memory source, the tool steps, and the projects page (synthetic data)">
</p>

The web client of ERI Chat, recorded from the real page with synthetic data
(`scripts/readme-gifs/run.sh`, see [its README](scripts/readme-gifs/README.md)).

> **Placeholder: phone screenshots** (ERI Chat and ERI Brain on Android) are not in the repository yet; they will go here, with synthetic data only.

## Roadmap

Full page: [ROADMAP](docs/ROADMAP.md). Next for the agents:

- Crews go from Experimental to Beta only after a real-runner proof ([checklist](docs/operate/crews-real-runner-check.md)).
- A cost cap for scheduled Crews (today they have none).
- Quiet hours for cron jobs and Crews (today only event triggers honour them).

## Documentation map

| I want to... | Read |
|---|---|
| Install and run it | [Quickstart](docs/install/quickstart.md), [Self-hosting](docs/self-hosting.md), [Upgrade](docs/operate/upgrade.md) |
| Use the assistant | [ERI Chat](docs/guide/eri-chat.md), [Using ERI](docs/guide/using-eri.md), [the assistant and agents](docs/guide/assistant.md) |
| Know what it can do | [What ERI can do](docs/guide/features.md) |
| Understand how it fits together | [Architecture](docs/ARCHITECTURE.md), [memory layer through MCP](docs/how-it-works/memory-via-mcp.md), [the full stack](docs/how-it-works/full-stack.md), [Architecture FAQ](docs/ARCHITECTURE-FAQ.md), [SPEC](docs/brain-assist/SPEC.md), [ADRs](docs/adr/) |
| Configure it | [configuration reference](docs/operate/configuration.md), [`.env.essential`](.env.essential), [`.env.example`](.env.example) |
| Secure it and keep my data | [Privacy and security](docs/privacy-and-security.md), [authentication](docs/guide/authentication.md), [deploy and backup](docs/deploy/README.md) |
| Connect my services or model | [Connectors and models](docs/guide/connectors-and-models.md), [connector catalog](packages/brain_core/connectors/README.md) |
| Contribute | [CONTRIBUTING.md](CONTRIBUTING.md), [developer guides](docs/dev/README.md), [where help is needed](docs/guide/help-wanted.md) |

## Status, credits, licence

Built for my own daily use and shared as-is, with no support SLA; PRs are welcome. The memory layer (APIs,
ingest, MCP, dashboard) is the most mature part; the assistant runtime moves fast. Expect rough edges and some
Italian comments and SPEC sections from the project's early history.

ERI builds on many open-source projects: [CREDITS.md](CREDITS.md), [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Licensed under the **[Mozilla Public License 2.0](LICENSE)** ([NOTICE](NOTICE), [what it means in practice](docs/LICENSING.md)):
the copyleft is per file. Contributions need no signature: you offer them under MPL-2.0 and keep your copyright
([CONTRIBUTING.md](CONTRIBUTING.md)). Translations: [Weblate](https://hosted.weblate.org/projects/eri/)
(placeholder until the project is approved).
