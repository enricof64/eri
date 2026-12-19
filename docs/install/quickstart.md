# Quickstart: ERI Brain on your computer (minimal profile)

*Platform-specific notes: [Install by platform](README.md)*

This guide installs the **core** (the minimal profile) of ERI Brain on one machine (a Mac
with Docker Desktop, or Linux) with one command. You bring a language model:
**any OpenAI-compatible API** (a cloud provider or your own server). No GPU and
no local model are needed.

Time: about 10 minutes when the images can be downloaded, 15-25 minutes when
they are built on your machine. Web search is optional and has its own page:
[web-search.md](web-search.md).

![The essential install in 30 seconds: ./install.sh -y, from the first check to "ERI is running" (synthetic demo run, no personal data)](../assets/install-essential.gif)

## Core, full, or one piece at a time

ERI is modular. Start from the **core** and add pieces; **full** is the
shortcut that adds every piece needing nothing of yours. If you only want the
memory layer for the AI tools you already use (no chat, no agents), see
[the memory profile](memory-profile.md): `./install.sh --profile memory`.

| | Services | What it gives |
|---|---|---|
| **essential** (default; `core` is the older name of the same profile) | `postgres`, `eri-brain-api`, `eri-rag-api`, `eri-mcp`, `brain-assist`, `eri-brain-dashboard`, `eri-brain-ingest` (7 containers: the default **split** topology) | Chat with ERI, agents, skills, timers, memories, journal, unified search, document search over what you connect, MCP server, weather. **No** web search, calendar or tasks store, file conversion; ERI says so instead of failing. |
| **full** (`./install.sh --profile full`) | essential + `searxng`, `radicale` + `caldav`, `gotenberg` | core + web search and deep research, calendar, «Today» and tasks (a bundled CalDAV server, so no Nextcloud is needed; phones sync over CalDAV), conversion of files to PDF. The memory limits of the added containers sum to about 1.9 GB (actual use not measured). |
| **custom** (`--profile custom`, or the questions at the first interactive install) | core + the pieces you pick | Any of the above, plus the reranker (`--with-rerank`: image ~5 GB, amd64 only, plus ~2 GB of model weights at first start). |

**How many containers.** The profile says what you get; the *topology* says how it is packaged. A new
`--profile memory` install defaults to the **core** topology (`postgres` + one `eri-core` container that runs the API,
document search, dashboard and MCP as roles): **2 containers, 3 with `--with-documents`**. A new `essential` install (the
default profile) is core too: **4** (`postgres`, `eri-core`, `brain-assist`, `eri-brain-ingest`). `full` and `custom`, and any
install with `--with-models`, default to the **split** topology, one container per service. `./install.sh --topology split`
gives `essential` its 7 and memory its older 5 (6 with documents). An existing install keeps the topology
it has. Details: [modular-core.md](../operate/modular-core.md#counts).

Not in `full`, on purpose: login with your identity provider (`auth`, needs
an OIDC provider), the reranker (image about 5 GB, amd64 only, plus about 2 GB of weights), and everything that is **your**
service: files (any WebDAV server or a plain folder; Nextcloud is one provider among them), scanned documents (Paperless),
photos (Immich), contacts (Monica), e-mail, Home Assistant, WhatsApp, the
recipe / finance / health agents, ERI Code. Link them under *Settings →
Connected modules*. **Settings → Features** lists every row of the table below
for you: what works now, what is missing and the one thing to do.

**Which one?** On a terminal the installer recommends **full** when at least 8 GB of RAM
are free (and offers core otherwise); the question is never asked with `-y`, and
`-y` without `--profile` installs **essential**, on purpose: an unattended run does not
silently start more containers. Say `--profile full` to get web search and tasks unattended.
(The README calls the base package *ERI essential*; `core` is the older name of the same profile.)

Re-running `./install.sh` keeps whatever profiles `.env` already has
(`COMPOSE_PROFILES`); `--profile essential` never switches a piece off, it only
adds nothing. To remove a piece, edit `COMPOSE_PROFILES` and
`docker compose --profile <name> down`.

## What you get

The minimal profile is the **core**: it needs only Docker and a model
endpoint. The rest needs a **provider** (a service you run, linked by each
person under *Settings → Connected modules*) or an optional **module**.

| Feature | Needs | Provider |
|---|---|---|
| Chat with ERI, agents, skills, timers | core | — |
| Memories, journal, unified search | core | — |
| Document search (RAG, embeddings) | core; documents come from a source below | — |
| MCP server for AI clients | core | — |
| Tasks (ERI Task, task tools) | a task store | `calendar` profile (bundled CalDAV); or Nextcloud (CalDAV), or any CalDAV server; optionally your own Vikunja |
| Calendar | CalDAV | `calendar` profile (bundled, Radicale); or any CalDAV server |
| Files: «save this to my cloud», project folders, indexing of your files | a file provider: any WebDAV server, or a plain folder | `webdav` (generic, RFC 4918; passes the shared conformance suite against an in-memory server and a real `rclone serve webdav`; every other server is **untested**), `nextcloud` (what the owner uses) and `local_folder` (index only); a server folder as a writable provider with `FILES_LOCAL_ROOTS`; an own file system (ERI Files) comes later |
| Notes (ERI Note) | nothing (ERI's own notes store); Nextcloud Notes if linked | works without Nextcloud (SPEC §246) |
| Scanned documents / photos | Paperless-ngx / Immich | — |
| Contacts | Monica (CRM view), or any CardDAV server | contacts sync over CardDAV (bundled Radicale in the `calendar` profile); Monica is the only CRM view (SPEC §784) |
| E-mail | IMAP + SMTP | any mail provider |
| WhatsApp | `wa-bridge` | — |
| Home | Home Assistant | — |
| Recipes / finance / health *(experimental)* | `chef` / `finance` / `health` profile + Mealie / Wealthfolio / Open Wearables | — |
| Web search | `search` profile (SearXNG, bundled) or your own `SEARXNG_URL` | — |
| Voice | an STT/TTS endpoint | any OpenAI-compatible audio API |
| ERI Code *(experimental)* | `code-runner` stack | — |
| Login for several people; «Sign in with…» in the apps and CLI | `auth` profile + OIDC | any OIDC provider |

**ERI does not need Nextcloud.** Every provider-shaped feature is a *provider*, linked by each person: calendar,
tasks and contacts speak CalDAV/CardDAV (the bundled Radicale in the `calendar` profile works), notes have ERI's own
store, e-mail is IMAP/SMTP, sharing goes through Pingvin, notifications through ntfy. The one gap today is **files**:
files go through one interface (`FileStore`, SPEC §784 block B): link a **WebDAV** server under *Settings → Connected
modules* and «save to my cloud», project folders, agent backups and the search of your files work on it; a plain
folder can be indexed (`local_folder`) or, with `FILES_LOCAL_ROOTS`, used as a writable provider. A feature a provider
does not have (Nextcloud's tags, trash bin and previews) is switched off with a clear message, never an error. Nextcloud is one provider among the others, not a requirement. The stock compose mounts no writable folder into `brain-assist`, so on an `essential` install without Nextcloud the way to *save* files is a WebDAV server (a folder can be *indexed* with `local_folder`). Two things are still Nextcloud-only: shared task lists (`oc:share`) and the note folders of work projects.
Providers are pluggable (`TaskBackend`, connectors, OIDC providers). Full table and pointers: [What ERI can do](../guide/features.md#what-you-get),
[ADR 0001](../adr/0001-eri-task-backbone.md),
[ADR 0007](../adr/0007-pluggable-sign-in-for-apps-and-cli.md),
[CONTRIBUTING.md](../../CONTRIBUTING.md).

The services of the minimal profile:

| Service | What it does |
|---|---|
| `eri-brain-dashboard` | The web interface (http://localhost:8769), with the **Chat** tab |
| `brain-assist` | The assistant (ERI): chat, tools, tasks, reminders, agents |
| `eri-brain-api` | Memories, journal, users, `/v1/ask` |
| `eri-rag-api` | Document search |
| `eri-brain-ingest` | Pulls your connected services (calendar, files…) on a schedule |
| `eri-mcp` | MCP server (Brain, and with `--with-coding-mcp` the Coding one), to use your memories from Claude, Cursor… |
| `postgres` | The database (pgvector) |

Not in the minimal profile, and how to add them later: web search
(`--with-search`: a small SearXNG container, internal only, ~512 MB; without it
ERI has no web search tools at all, and says so instead of failing), the reranker
(`--with-rerank`), calendar and tasks without Nextcloud (`--with-calendar`), login with your identity provider (`docs/deploy/oidc.md`),
voice, web search, WhatsApp, the code tools (ERI Code), the Chef / Finance /
Health agents (experimental, profiles in `docker-compose.yml`).

## What you need

1. **Docker.**
   - macOS: [Docker Desktop](https://docs.docker.com/desktop/), running.
   - Linux: Docker Engine with the compose plugin.
   - Docker Compose **2.24 or newer** (`docker compose version`).
2. **At least 6 GB of RAM for Docker** and about 15 GB of free disk.
3. **curl** (or **git**, to clone the repository instead).
4. **An OpenAI-compatible endpoint** and four facts about it:

   | What | Example |
   |---|---|
   | Base URL, ending in `/v1` | `https://api.example.com/v1` |
   | API key (may be empty for a server of your own) | `sk-…` |
   | Chat model name, exactly as the provider calls it | `my-chat-model` |
   | Embedding model with **1024 dimensions** | `bge-m3` |

   Examples of endpoints:

   - a hosted provider (OpenAI, OpenRouter, Groq, Mistral…);
   - a gateway you run (LiteLLM);
   - a model server you run (vLLM, llama.cpp `llama-server`, Ollama).

   The endpoint must be reachable **from the containers**, not only from
   your browser. If it sits behind a VPN (Tailscale, WireGuard…), keep the
   VPN on: Docker Desktop uses it.

   Read the embeddings warning below before you choose.

> **Embeddings: 1024 dimensions, chosen once.** ERI stores vectors of exactly
> 1024 numbers, and the model cannot be changed after the first document is
> indexed (everything would have to be computed again). `bge-m3` is the
> reference model; many hosted providers do not serve it. Three ways out, all
> offered by the installer (full guide: [embeddings.md](embeddings.md)):
>
> - **OpenAI `text-embedding-3-small` / `-large`**: these accept a `dimensions`
>   parameter and ERI sends `dimensions=1024`, so they fit. Set
>   `EMBED_MODEL=text-embedding-3-small` (the installer offers it when your endpoint is OpenAI).
> - **A small bge-m3 on this machine**: `./install.sh --with-embeddings`
>   (about 1 GB download, about 1.5 GB RAM, CPU, no account). Chat stays on your endpoint.
> - **Another endpoint for the embeddings only**: `EMBED_BASE_URL` and `EMBED_API_KEY`
>   in `.env` (for example Ollama with `ollama pull bge-m3`).
>
> The installer checks the size and stops you before anything is indexed, with
> the exact setting to change.

## Install without git

You do not need the repository (about 100 MB): the installer only needs a small bundle (~120 KB).

```bash
curl -fsSL https://github.com/enricof64/eri/releases/latest/download/get.sh | sh -s -- --profile memory --topology core
```

`get.sh` (40 lines, POSIX `sh`, no sudo, writes only into `./eri`, or `ERI_DIR`) downloads
`eri-install.tar.gz` and `SHA256SUMS` over HTTPS, **verifies the checksum before extracting anything**, refuses
to unpack into a non-empty directory (`--force` to override), prints what it fetched and runs `./install.sh` with
your options (`--profile`, `--topology`, `--dry-run`, `--with-models`...). The two-step form:

```bash
curl -fsSLO https://github.com/enricof64/eri/releases/latest/download/get.sh
less get.sh && sh get.sh --dry-run
```

| Channel | What | How |
|---|---|---|
| **stable** (default) | release `install-vX.Y.Z`, the repository's *latest* release. Its images are pinned to ONE tested set (`SB_TAG` = `X.Y.Z` or `sha-xxxxxxx`), checked anonymously on GHCR before publishing | `get.sh`, or `--version 1.2.0` to pin |
| **dev** | rolling pre-release `install-dev`, rebuilt on every push to main that touches install files; follows the newest main images. The owner's test channel | `get.sh --channel dev` (or `--version dev`), from `.../releases/download/install-dev/get.sh` |

A pre-release is never GitHub's *latest*, so the one-liner above is always stable. The checksum is in the release
(`SHA256SUMS`, also in the release notes); verify by hand with `sha256sum -c SHA256SUMS`. Every install release's
bundle has the same file layout; `BUNDLE` inside records version, channel, commit and image tag.
The bundle pulls the published images: it has no Dockerfiles, so `--build` needs the clone below.
Maintainers: `scripts/make-install-bundle.sh` builds it (reproducible), `install-promote.yml` publishes stable.

## Install

```bash
git clone https://github.com/enricof64/eri.git
cd eri
./install.sh
```

The installer asks for:

- the endpoint, the key (typed hidden) and the chat model;
- optionally a reasoning model and a fast model (Enter = same as chat);
- the embedding model;
- what to install: core (default), full or custom;
- your user id, name and e-mail;
- your time zone (detected).

Then it:

1. writes `.env` and `brain-assist.env` (mode 600). The internal secrets are
   generated on your machine, and nothing secret is printed;
2. downloads the prebuilt images, or **builds them on your machine** (15-25
   minutes) if the download is refused, and tells you which and why ([images.md](images.md));
3. starts the services (4 containers in the default core topology, 7 with `--topology split`) and waits for their health checks;
4. runs the smoke checks:
   - the dashboard answers;
   - brain-assist is healthy;
   - the chat model answers;
   - the embeddings have 1024 dimensions (or are asked for them / refused with the fix);
   - a memory is written, found and deleted;
5. **hardens** the fresh install (default, `--no-harden` skips the second part):
   - generates the **connector key** in `secrets/connectors/connector.key`
     (mode 600) and makes eri-brain-api refuse to start without it
     (`CONNECTOR_ENCRYPTION=required`);
   - registers the internal service token, switches REST auth from `log` to
     `enforce` (a request without a valid token gets 401), probes it with real
     requests and **rolls back to `log` by itself** if a probe fails;
6. prints the address and the next steps.

The images are pinned too: a new `.env` gets `SB_TAG=<release or sha- tag of
this checkout>` (with `--build`, `local-<commit>`), not `latest`. If the
registry cannot be reached, or the packages are private, it falls back to
`latest` and says so.

> [!WARNING]
> **Back up `secrets/connectors/connector.key`** (a copy outside this machine,
> not next to the database dump). If it is lost, the credentials stored in
> *Connected modules* (tokens, passwords) cannot be recovered: you enter them
> again. Nothing else is affected. Details:
> [backup-restore.md §6](../deploy/backup-restore.md#6-secrets-live-in-the-dumps--unless-the-connector-key-is-configured).

If the last line of the installer says that REST auth is in `log` mode, a
request without a token is only logged. Do not expose the stack beyond this
machine until `./install.sh --harden` ends with `enforce`.

Everything non-interactively, for example the full preset:

```bash
LLM_BASE_URL=https://api.example.com/v1 LLM_API_KEY=sk-... \
LLM_MODEL=my-chat-model EMBED_MODEL=bge-m3 ./install.sh -y --profile full
```

`./install.sh --help` lists every option: `--profile essential|full|custom`, `--build`, `--pull`,
`--with-rerank`, `--with-search`, `--with-calendar`, `--with-convert`, `--lan`, `--skip-smoke`,
`--no-harden`, `--harden` (only the hardening, on a running stack), `--wait`.

**Look before you install.** `./install.sh --dry-run` (alias `--check`) takes the same options, validates them and
prints what the real run would do: profile, topology, project name, services, compose files, images, restart policy,
memory limits, host ports and the keys it would write to `.env`. It exits 0 and writes nothing, pulls nothing and starts
nothing. Example: `./install.sh --dry-run --profile memory --topology core`.

### Restart policy, memory limits and your own overrides

The installer lists the compose files it uses in `COMPOSE_FILE` (in `.env`), so Compose does **not** pick up
`docker-compose.override.yml` by itself. The installer now adds that file, **last**, whenever it exists next to
`docker-compose.yml`: put your changes there and re-run `./install.sh`.

For the two most common changes there is a setting, no override needed (all optional, in `.env` or the shell):

| Setting | Default | What it does |
|---|---|---|
| `SB_RESTART_POLICY` | `unless-stopped` | Restart policy of every service (`no`, `on-failure`, `always`, `unless-stopped`). `no` is handy on a laptop you do not want to start containers at boot. |
| `SB_POSTGRES_MEM_LIMIT` | `1g` | Memory limit of `postgres` (idle use measured ~0.15 GiB). |
| `SB_ASSIST_MEM_LIMIT` | `1g` | Memory limit of `brain-assist` (idle ~0.17 GiB). |
| `SB_INGEST_MEM_LIMIT` | `2g` | Memory limit of `eri-brain-ingest` (idle ~0.04 GiB; parsing a large file peaks near 1 GiB). |
| `ERI_CORE_MEM_LIMIT` | `3g` | Memory limit of `eri-core` (core topology; idle ~0.37 GiB). |

The limits are ceilings, not reservations: they are conservative and well above the measured idle use. Raise one
if a container is killed for memory (`docker inspect <container> --format '{{.State.OOMKilled}}'`).

### Ports and project name

Every published port is `127.0.0.1:<port>` (this machine only) and can be moved in `.env`:

| Setting | Default | Form |
|---|---|---|
| `SB_DASHBOARD_PORT` | `127.0.0.1:8769` | `ip:port` |
| `SB_BRAIN_ASSIST_PORT` | `127.0.0.1:8790` | `ip:port` |
| `SB_HOOKS_PUBLISH` | `127.0.0.1:8791` | `ip:port` (brain-assist's webhook port: if something already uses 8791, brain-assist does not start) |
| `SB_BRAIN_MCP_PORT` / `SB_CODING_MCP_PORT` | `127.0.0.1:8767` / `127.0.0.1:8768` | `ip:port` |
| `SB_API_PORT` | `8050` | **bare port** (the compose file fixes `127.0.0.1:`; a value with an address is wrong) |

A second stack on the same machine, or a clash: copy the folder (or run from another clone), set a different
`COMPOSE_PROJECT_NAME` (containers, networks and volumes are named after it) and different ports, and set
`CORS_ORIGINS` to the new dashboard address. `install.sh` reads these values: it checks the model endpoint
**from inside** brain-assist after the start, and a failed first start is retried with `--force-recreate`, so
a half-started container is replaced instead of left on the wrong network.

### The web chat and the LAN identity

The web chat, the setup chat and the interview need brain-assist to accept the dashboard's fixed identity
(`ASSIST_LAN_IDENTITY=1`, answering as `ASSIST_LAN_EMAIL`). `install.sh` turns it on **only when every
published port is loopback** (nobody but this machine can reach the dashboard) and there is no `auth` profile.
With `--lan`, a port bound to another address or the `auth` profile it stays off and the chat answers
`401 auth.lan_identity_off`: put sign-in in front ([../deploy/oidc.md](../deploy/oidc.md)) instead of turning it on.
A value you already wrote in `.env` is never changed.

### Connecting services by talking (setup chat)

The setup chat (Settings -> Connections) draws a secure card where you type the key, never in the chat. It is off
until `SECRET_CARD=1`, and it **needs a real sign-in** (the `auth` profile, or the app): the LAN identity of a
quickstart install may chat but is refused for secrets (SPEC §838.2), because a card would let anyone who reaches
the page replace the stored keys. On a quickstart install paste the keys in **Settings -> Connected modules**; the
setup chat says so if you ask it to connect something.

## First steps

1. Open **http://localhost:8769**.
2. In the **Chat** tab, ask something. Then tell ERI a fact about yourself
   ("remember that I prefer tea") and ask it back in a new chat.
3. Connect your services (calendar, files, notes) from the dashboard's
   settings, under the connected modules. Each person connects their own. For Gmail
   there are two routes: an app password (works everywhere, also sends), or
   **Connect with Google** (read only, no password; the operator sets up a Google Cloud
   OAuth client once: [`../operate/google-gmail.md`](../operate/google-gmail.md)).
4. Create a task ("remind me tomorrow at 9 to call the dentist"). This needs
   a linked task store (Nextcloud or another CalDAV server, or your own Vikunja): the
   minimal profile has none.
5. Fill an empty brain: **Settings → Import from another assistant** gives you
   a prompt for ChatGPT, Claude or Gemini and lets you check every fact it
   returns before anything is saved. No model reads what you paste.

> [!NOTE]
> **A fresh install saves what it learns from your chats.** At the end of a
> conversation ERI extracts durable facts (a preference, an address, a plan)
> and stores them as memories. `./install.sh` writes `MEMORY_END_SESSION_MODE=live`
> into `brain-assist.env` for a **new** database only: one owner, on your own machine,
> where a brain that forgets everything is the worse default.
>
> What is stored: short facts in your database, nothing leaves your machine except
> what your configured model endpoint already sees. Conversations that touched health
> tools are skipped. See and delete any memory in the **Memories** tab.
>
> **Prefer to approve first?** Set `MEMORY_END_SESSION_MODE=dry_run` in `brain-assist.env`
> and run `docker compose up -d brain-assist`: ERI then only logs what it *would* save.
> `MEMORY_END_SESSION=off` stops the extraction entirely. Memories saved by the
> `remember` tool, imported facts and the ones you add by hand are stored in either mode.
>
> The code default stays `dry_run`, and an install you made before this change is
> **never** switched by re-running `./install.sh`. This is the only switch that
> changes: mail auto-replies, check-ins, triage and every other `live`/`dry_run`
> setting keep their own defaults.

## Notes for macOS

- **Apple Silicon (M1-M4).**
  - The installer uses the multi-arch images (`SB_TAG=multiarch`) when they
    are published.
  - Otherwise you have two options. `./install.sh --build` builds native
    arm64 images: slower the first time, fastest afterwards. Without it,
    Docker Desktop runs the amd64 images emulated, which works but is slower.
  - For emulation, turn on *Settings → General → Use Rosetta for x86_64/amd64
    emulation*.
- **Docker Desktop resources.** Give it at least 6 GB of memory and 4 CPUs
  (*Settings → Resources*). The installer warns when it sees less.
- **A model server on the Mac itself** (Ollama, LM Studio, llama.cpp):
  - inside a container `localhost` is the container, not your Mac. Use
    `http://host.docker.internal:<port>/v1` (Docker Desktop resolves that name; **Linux does not**, see below).
  - The installer rewrites `localhost` / `127.0.0.1` to it.
  - Make the server listen on all interfaces if it only accepts loopback
    (for Ollama: `OLLAMA_HOST=0.0.0.0`).
- **bash.** macOS ships bash 3.2. `install.sh` is written for it, so
  `./install.sh` works with the system shell.
- **Sleep.** The containers stop while the Mac sleeps and resume when it
  wakes. The scheduled jobs (morning briefing, ingest) run at the next
  occasion.

## Notes for Linux: a model server on the same machine

`host.docker.internal` does **not** exist on Linux Docker Engine unless you add it, and `localhost` inside a
container is the container itself. For a model server running on the Linux host (Ollama, llama.cpp, vLLM, a test stub):

1. Make the server listen beyond loopback (`0.0.0.0`, or the `docker0` address), and mind your firewall.
2. Put one of these in `LLM_BASE_URL` (and `EMBED_BASE_URL` if it is separate):
   - the **`docker0` gateway address** of the host, as `http://<docker0 address>:<port>/v1`
     (`docker network inspect bridge --format '{{(index .IPAM.Config 0).Gateway}}'` prints it; a Compose project
     network has its own gateway, shown by `docker network inspect <project>_default`), or
   - `http://host.docker.internal:<port>/v1` **after** adding the name yourself: in `docker-compose.override.yml`
     give the services that call the model (`brain-assist`, `eri-brain-api`, `eri-core`, `eri-brain-ingest`)
     `extra_hosts: ["host.docker.internal:host-gateway"]` (the same as `docker run --add-host=host.docker.internal:host-gateway`).
     The installer includes that override file automatically (see above).
3. A LAN address of the machine, or a server on another host, needs none of this.

## Calendar and tasks without Nextcloud

`./install.sh --with-calendar` (or `COMPOSE_PROFILES=calendar` in `.env`, then
`./install.sh`) starts a small CalDAV server, Radicale, next to ERI and gives
every person an account and a calendar called **Personal** that holds events
and tasks, like Nextcloud's. The calendar in chat, the «Today» view and ERI Task
work on it with nothing else installed.

- **Accounts.** The installer creates one per active person who has no calendar
  yet (re-run it after adding someone). The password is random, kept hashed
  (bcrypt) by the server and sealed in the registry as the person's *CalDAV*
  connection (Settings → Connected modules); it is never printed. To use a
  phone, set a password you know there: Settings → Connected modules → Calendar
  (CalDAV), then change it in the server with
  `docker compose exec radicale htpasswd -B /var/lib/radicale/users <your id>`
  and save the same value in the connection.
- **Phones and other apps.** Publish the server on your network first
  (`SB_CALENDAR_PORT=5233` in `.env`, then `docker compose up -d`; read
  [docs/deploy/reverse-proxy.md](../deploy/reverse-proxy.md): these are
  people's calendars and the connection is plain HTTP on a LAN). Then add a
  CalDAV account: **DAVx5** on Android, *Settings → Calendar → Accounts → Add →
  Other → CalDAV* on iOS. Server `http://<this machine>:5233/dav/<your id>/`,
  your id and password. The same calendar then shows on the phone and in ERI.
- **What it is.** Radicale (GPL-3.0, separate container, official image), behind a
  small Caddy that serves it under `/dav/`; `eri-brain-api`'s CalDAV code reads that
  URL unchanged. Data lives in the `radicale-data` volume: include it in your
  backups. Memory limits: 256 MB and 128 MB (actual use not measured here).
- **What it is not.** No sharing between people, no web calendar, no
  invitations by e-mail; those need a fuller server (Nextcloud, or Radicale's
  rights file, which you can edit in the volume).

## Index a folder of notes (Obsidian, Logseq, NAS)

ERI can read a plain folder on the machine it runs on: an Obsidian vault, a Logseq
graph, a NAS share you have mounted, or any directory of Markdown, text, PDF and
Word (`.docx`) files. No other service is needed, nothing is written to the folder,
and nothing leaves your machine except what the model you configured already sees.

1. Set the folder in `.env`, as an **absolute path on the host** that already exists:
   `ERI_FOLDERS_DIR=/srv/notes`. A NAS share works once the host has mounted it
   (NFS or SMB) at that path. Then run `docker compose up -d` (or `./install.sh`).
   Docker mounts it read-only inside `eri-brain-ingest` as `/data/folders`.
2. Open *Settings → Connected modules → Folder of notes* and type the **sub-folder
   inside it** (for example `my-vault`; `.` means the whole folder). Save.
3. The next ingest cycle (every 6 hours) indexes it. To run it now:
   `docker compose restart eri-brain-ingest`. Then ask a question about a note.

What it does:

- **Markdown.** The front matter is read (`title`, `tags`, `date`), `[[wikilinks]]`
  keep their words, `#tags` are kept as tags, `![[embeds]]` and `%%comments%%` are
  dropped. Logseq `tags::` properties work too. Files with `.md`, `.markdown`,
  `.txt`, `.org` and `.rst` are indexed.
- **PDF and Word.** PDFs go through the same path as files from Nextcloud: the text
  layer, and OCR for scans when an OCR service is configured (`OCR_PROXY_URL`); with
  none, scans give no text. `.docx` is read as text.
- **Incremental.** A file is read again only when its modification time or size
  changes. A file you delete or move leaves the index at the next cycle.
- **What it skips.** Folders starting with a dot (`.obsidian`, `.git`, `.trash`),
  `node_modules`, NAS recycle bins, files over 25 MB (adjustable), and anything it
  cannot read. To keep a note out: put `nobrain: true` (or the tag `#nobrain`) in
  it. To keep a whole folder out: put an empty file called `.nobrain` inside it.
- **Safety.** The path is checked against the mounted folder: `..`, absolute paths
  outside it and symlinks that leave it are refused. The mount is read-only. Files
  named like secrets (`.env`, `*.pem`, `credentials*`, `*password*`...) are never
  indexed. The container runs as root, so it reads whatever the mount shows (files it
  cannot read, for example under NFS root-squash, are skipped with a warning in
  `docker compose logs eri-brain-ingest`). **Who may use it:** by default only the primary
  user (`INGEST_USER`); set `ERI_LOCAL_FOLDERS_USERS=alice,bob`, or `*` for everybody
  with an account. Those people can point at *any* sub-folder of what you mounted, so
  mount only what they may all read.
- **Limits.** If the folder holds more than 20,000 files the cycle stops with an error
  rather than index part of it: raise *Maximum files* or pick a smaller folder.

Not verified: a real Obsidian vault, a real SMB/NFS mount and OCR of a scanned PDF
through this connector have not been exercised end to end; the behaviour above is
covered by offline tests on a temporary directory.

## Demo mode

To see what ERI does before you connect anything of yours, load a small **invented**
household:

```bash
./install.sh --demo          # the normal install, then the demo data
./install.sh --demo-reset    # later: remove only what --demo created
```

It adds three scopes: **Alice** and **Bob** (`demo-alice`, `demo-bob`) and a shared **family** scope both
belong to, ten fictional documents (a service contract, a utility bill, appliance manuals, notes), a few
memories and a journal entry each. Everything is invented (contact data only in reserved ranges), and each
document sits in one scope only, so you can check the isolation yourself. The demo people have no password:
you ask **as** them from the terminal, which searches their own scope (plus the shared family scope) and prints
each hit with its source document. About a minute:

```bash
./install.sh --demo-ask alice "What does the boiler contract say about cancellation?"   # found, with its source
./install.sh --demo-ask bob   "What does the boiler contract say about cancellation?"   # nothing: not Bob's document
./install.sh --demo-ask bob   "Until when is the washing machine under warranty?"       # Bob's manual: June 2028
./install.sh --demo-ask alice "When is the family dinner on Sundays?"                   # the shared family scope
```

To see it in the dashboard instead, an administrator can use *Settings → Users → Configure as* on a demo
person. To watch the memories and documents light up while ERI answers, switch on the *Live* layer of the
*Graph* tab (opt-in, owner only).

Safety: the demo **refuses to run on an install that already holds other people's documents or memories**
(it prints counts, never ids). `--force-demo` lifts only that refusal, and it still touches nothing but the
`demo-*` accounts; a `demo-*` account it did not create stops it for good. `--demo-reset` deletes the demo
documents and memories and deactivates the three accounts (ERI has no hard delete of a person; a later
`--demo` re-activates them). Contacts, tasks and calendar events are not seeded: they live in separate
services (Monica, a CalDAV server). Running a public demo server for app-store review is a separate
instance: [docs/dev/demo-server.md](../dev/demo-server.md). Details: SPEC §831.

## Day 2

| I want to… | Do this |
|---|---|
| see the state | `docker compose ps` |
| read the logs | `docker compose logs -f brain-assist` (or another service) |
| stop / start | `docker compose stop` / `./install.sh` (start + checks) |
| change model, key or endpoint | edit `.env`, then `./install.sh` (it re-syncs `brain-assist.env`). A variable exported in your shell (`LLM_API_KEY`…) wins over `.env` (the installer warns when the two values differ): `unset` it first |
| free disk space after a build | `docker builder prune` (the build cache can take several GB) |
| update | `git pull && bash install/upgrade.sh` (shows the plan, asks for the backup, moves `SB_TAG`): [upgrade guide](../operate/upgrade.md) |
| keep a fixed version | the installer already pins `SB_TAG`; to choose another, `bash install/upgrade.sh <tag>` |
| harden an install made before this (connector key, REST auth) | `./install.sh --harden` after a database backup |
| open it to my LAN | read `docs/deploy/reverse-proxy.md` and `docs/operate/hardening.md` first, then `./install.sh --lan` |
| back up | `docs/deploy/backup-restore.md` |
| **start over (deletes ALL data)** | `docker compose down -v`, then delete `.env` and `brain-assist.env` |

Re-running `./install.sh` is always safe:

- it keeps `.env`, the generated secrets, the connector key and the database;
- it does not change `SB_TAG` or `REST_AUTH_MODE` (that is `install/upgrade.sh` and `--harden`);
- it fills only what is missing;
- it downloads or builds the images again and repeats every check.

## Troubleshooting

| Message | What it means / what to do |
|---|---|
| `Docker is installed but not running` | Open Docker Desktop and wait for "Engine running". |
| `the pull failed … building locally instead` | The registry gave no images (no network to it, packages still private, or none for your CPU). The build takes 15-25 minutes and the result is the same; why and how an owner fixes it: [images.md](images.md). |
| `FAIL chat … HTTP 401` / `refuses the key` | Wrong or expired API key: fix `LLM_API_KEY` in `.env`, then `./install.sh`. |
| `FAIL chat … HTTP 404` | Wrong model name for that provider (`LLM_MODEL`). |
| `FAIL chat … URLError` / `ConnectError` | The containers cannot reach the endpoint. Check the URL from the Mac, use `host.docker.internal` for a server on the Mac (on Linux use the `docker0` gateway address or add the name with `host-gateway`: [see above](#notes-for-linux-a-model-server-on-the-same-machine)), and check that a VPN or firewall is not in the way. |
| `FAIL embeddings … answers N dimensions, ERI stores 1024` | The message names the setting: [embeddings.md](embeddings.md). Fix it **before** indexing anything. |
| `FAIL embeddings … HTTP 404` | The endpoint has no such model (OpenAI has no bge-m3): pick the model or `--with-embeddings`, see above. |
| `not healthy: eri-brain-api …` | The installer prints the last log lines. `docker compose logs eri-brain-api` shows the rest. |
| `a postgres-data volume already exists` | You deleted `.env` but not the database. Restore the old `.env`, or start over (`docker compose down -v`). |
| port already in use | Change `SB_DASHBOARD_PORT` (e.g. `127.0.0.1:8780`) in `.env`, and `CORS_ORIGINS` with it. brain-assist also publishes `SB_HOOKS_PUBLISH` (8791): see [Ports and project name](#ports-and-project-name). |
| `brain-assist cannot reach the model endpoint` | The services run but the chat cannot reach the LLM from inside the container (wrong URL, or a half-started brain-assist). Fix the port clash or URL, then `docker compose up -d --force-recreate brain-assist`. |
| `auth.lan_identity_off` (401 in the web chat) | `ASSIST_LAN_IDENTITY` is off: see [The web chat and the LAN identity](#the-web-chat-and-the-lan-identity). |
| `no task store linked` / tasks list empty | No task store yet: link Nextcloud, CalDAV or Vikunja under *Connected modules*. |
| `eri` CLI on macOS: `EHOSTUNREACH` to a server on your LAN | macOS «Local Network» privacy. In *System Settings → Privacy & Security → Local Network*, turn your terminal app off and on again, then quit the terminal with Cmd+Q and reopen it. |

## What is not verified

- `install.sh` is exercised in CI on a clean Linux VM. The workflow
  `install-smoke.yml` builds the images, uses a fake OpenAI-compatible endpoint,
  runs the installer twice and checks the helpers under bash 3.2. It also
  checks the hardening: the connector key (mode 600, mounted read-only, in
  use), REST auth `enforce` with internal traffic still passing, 401 without a
  token, the automatic rollback (a failure injected on purpose) and that
  `SB_TAG` is not `latest`. Not covered: a registry pull of the pinned tag
  (CI builds locally), an install with the packages private, Docker rootless.
- A first install on a clean Apple-Silicon Mac, following only this page,
  succeeded on 2026-10-21: about 7 minutes, images built locally,
  every check green. Its findings are folded in here. Other hardware has no
  report yet.
