<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/logo-orb-dark.png">
    <img src="docs/img/logo-orb-light.png" width="112" alt="ERI Brain: the ERI orb">
  </picture>
</p>

<h1 align="center">ERI Brain</h1>

<p align="center">
  <b>A private memory and an assistant that actually knows you. Self-hosted, local-first.</b>
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: AGPL-3.0-only" src="https://img.shields.io/badge/License-AGPL--3.0--only-blue.svg"></a>
  <a href="https://github.com/enricof64/eri/actions/workflows/pr.yml"><img alt="CI" src="https://github.com/enricof64/eri/actions/workflows/pr.yml/badge.svg"></a>
  <a href="https://docs.docker.com/compose/"><img alt="Docker Compose" src="https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white"></a>
  <a href="https://github.com/pgvector/pgvector"><img alt="PostgreSQL + pgvector" src="https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white"></a>
  <a href="CONTRIBUTING.md"><img alt="PRs welcome" src="https://img.shields.io/badge/PRs-welcome-brightgreen.svg"></a>
</p>

ERI Brain gathers what is already scattered across the services you run (files, scans, photos,
calendar, notes, contacts, mail) into one private memory you can question in plain language.
It serves that memory to any [MCP](https://modelcontextprotocol.io/) client and to its own
assistant, with a web chat, Android apps, desktop apps, voice and WhatsApp on top. It is built
for a person or a household that already self-hosts a few things: everything stays on your
machine, you pick the model (any OpenAI-compatible endpoint, local or cloud), and each person
gets an assistant that only ever touches *their* accounts.

> [!TIP]
> **Already use Hermes, Claude Code, Cursor or Open WebUI? Keep them.** ERI Brain is the document and
> multi-user memory layer you plug into them, not a replacement:
> - **Hermes Agent**: [`integrations/hermes`](integrations/hermes/README.md) is a native memory provider
>   (persona and relevant memories in every conversation, durable facts written back, per-person scopes).
> - **Claude Code, Cursor, Gemini CLI and any MCP client**: point them at `http://<host>:8767/mcp`
>   (personal memory and documents) and `:8768/mcp` (coding sessions), with a token from the dashboard
>   ([how](docs/guide/authentication.md#connecting-an-ai-client)).
> - **Open WebUI and any OpenAI-compatible client**: ERI's assistant is an OpenAI-compatible API
>   (`/v1/chat/completions` on `brain-assist`), and the MCP endpoints above also work as tool servers.
>
> ERI's own assistant, apps and voice are optional.

<p align="center">
  <img src="docs/assets/live-brain.webp" width="720" alt="The Live Brain View: memories lighting up on the graph while the assistant answers (synthetic demo data)">
  <br><sub><b>Live Brain View</b> (opt-in, owner-only): the graph lights up with the memories the assistant recalls. Synthetic demo data.</sub>
</p>

## What you can do in 30 seconds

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
- **No lock-in.** AGPL-3.0, standard Docker Compose, standard MCP, your model, your storage.

## Quickstart

You need Docker and an OpenAI-compatible model endpoint (or `--with-models`, below).

```bash
git clone --depth 1 https://github.com/enricof64/eri.git && cd eri
cp .env.essential .env        # fill the three model lines
./install.sh                # generates the secrets, starts the stack, checks it end to end
```

`.env.essential` is the whole first-install configuration (blank secrets are generated, blank user lines are asked; the embedding model cannot change after the first document):

```bash
LLM_BASE_URL=
LLM_API_KEY=
LLM_MODEL=
EMBED_MODEL=bge-m3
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

Choose the size when the installer asks, or with flags: `--profile essential` (default, `core` still accepted; seven or
eight containers), `--profile full` (adds web search, a bundled CalDAV calendar and tasks server,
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
| Chat, memories, journal, documents (hybrid RAG), MCP server, dashboard, Android apps | **Stable** | essential |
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
| iOS | in progress, simulator only |
| `eri` CLI, MCP clients (Claude Code, Cursor…) | endpoints `:8767/mcp` (personal) and `:8768/mcp` (coding), bearer token from the dashboard |

Details: [apps](apps/README.md), [connecting an AI client](docs/guide/authentication.md#connecting-an-ai-client).

## Documentation map

| I want to… | Read |
|---|---|
| Install and run it | [Quickstart](docs/install/quickstart.md), [Self-hosting](docs/self-hosting.md), [Upgrade](docs/operate/upgrade.md) |
| Know what it can do and what each feature needs | [What ERI can do](docs/guide/features.md), [Using ERI](docs/guide/using-eri.md) |
| Understand how it fits together | [Architecture](docs/ARCHITECTURE.md), [the assistant and agents](docs/guide/assistant.md), [SPEC](docs/brain-assist/SPEC.md), [ADRs](docs/adr/) |
| Configure it | [`.env.essential`](.env.essential), [`.env.example`](.env.example), [`.env.full`](.env.full), [environment reference](docs/operate/env-reference.md), [configuration](docs/operate/configuration.md) |
| Secure it and keep my data | [Privacy and security](docs/privacy-and-security.md), [authentication](docs/guide/authentication.md), [deploy and backup](docs/deploy/README.md) |
| Connect my services or my own model | [Connectors and models](docs/guide/connectors-and-models.md), [connector catalog](packages/brain_core/connectors/README.md) |
| Use the apps | [Apps](apps/README.md), [Android](apps/brain-android/README.md) |
| Contribute | [CONTRIBUTING.md](CONTRIBUTING.md), [developer guides](docs/dev/README.md), [where help is needed](docs/guide/help-wanted.md) |

## Status, credits, licence

A working system that runs daily for a small household against a real corpus, now being extracted
into something anyone can install. The memory layer (APIs, ingest, MCP, dashboard) is the most mature
part; the assistant runtime moves fast; many app features have only run on an emulator. Expect rough
edges and some Italian comments and SPEC sections from the project's early history.

ERI builds on many open-source projects: see [CREDITS.md](CREDITS.md) and
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) (including optional services that are not open source).

Licensed under the **[GNU Affero General Public License v3.0 only](LICENSE)** (see [NOTICE](NOTICE)):
run it unmodified for yourself, your family or your company with no obligations; if you run a modified
version for others over a network, offer them your source
([plain-language note](docs/legal/licensing-notes.md)). Earlier releases stay MIT for whoever has them
([text](LICENSES/MIT-pre-agpl.txt)); commercial licences may be available
([request](https://github.com/enricof64/eri/issues/new?template=commercial-licence.yml)).
Contributions: sign off your commits (`git commit -s`), see [CONTRIBUTING.md](CONTRIBUTING.md) and [DCO](DCO).
