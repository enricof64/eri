# Start here

ERI has many top-level folders because every service keeps its own folder, named like its compose service and its
published image. This page tells you which ones matter for what you want to do.

## 1. Pick your path

| You want to... | Read first | Then |
|---|---|---|
| **Use** ERI (chat, apps, voice) | [ERI Chat guide](guide/eri-chat.md) | [Using ERI](guide/using-eri.md), [Apps](../apps/README.md) |
| **Run** ERI on your machine | [Quickstart](install/quickstart.md) | [Install by platform](install/README.md), [Modular install](operate/modular-core.md), [Configuration](operate/configuration.md), [Upgrade](operate/upgrade.md) |
| **Use only the memory layer** from another MCP client | [Memory layer through MCP](how-it-works/memory-via-mcp.md) | [Memory profile](install/memory-profile.md), [Authentication](guide/authentication.md) |
| **Use only the memory layer** from Hermes | [Hermes as a memory layer](install/hermes-memory-layer.md) | [Memory profile](install/memory-profile.md) |
| **Understand** how it fits together | [Architecture](ARCHITECTURE.md) | [Architecture FAQ](ARCHITECTURE-FAQ.md), [the full stack](how-it-works/full-stack.md), [SPEC](brain-assist/SPEC.md), [ADRs](adr/) |
| **Contribute** code or docs | [CONTRIBUTING](../CONTRIBUTING.md) | [AGENTS.md](../AGENTS.md) (repo map, checks, hard rules), [Developer guides](dev/README.md), [Good first issues](dev/good-first-issues.md) |

**Products, status and how to switch them on:** the table "The products" in the [README](../README.md#the-products).
Per-product guides: [Files](guide/eri-files.md), [Share](guide/eri-share.md), [Archive](guide/eri-archive.md),
[Search](guide/eri-search.md), [Finance: Budget and cash](guide/finance-budget.md), [Mail](operate/mail-client.md),
[Hermes as memory](install/hermes-memory-layer.md). Each person names their own assistant (`Your name is X`);
ERI is the platform name ([ADR 15](adr/0015-per-person-assistant-name.md)).

All documentation by topic: [docs/README.md](README.md).

## 2. The three classes

ERI is built in three classes, and the install grows with them ([Modular install](operate/modular-core.md)):

1. **Core**: the memory layer. Memories, journal, document search, ingest, MCP servers, dashboard, authentication,
   on PostgreSQL. It runs without the assistant.
2. **Assistant**: `brain-assist`, the chat, voice, agents, tools and approvals on top of the core.
3. **Add-ons**: everything else, switched on one by one: native modules (Files, Share, Search, Mail, Contacts and
   calendar, Finance), agents, bridges and infrastructure (code sandbox, attachment scanning, browser, messaging).

## 3. Where each part lives

| Part | Server code | Rust (one workspace in [`rust/`](../rust/)) | Clients | Compose |
|---|---|---|---|---|
| Core memory | [`eri-brain-api`](../eri-brain-api/), [`eri-rag-api`](../eri-rag-api/), [`eri-mcp`](../eri-mcp/) + [`eri-brain-mcp`](../eri-brain-mcp/), [`eri-core`](../eri-core/), [`eri-brain-dashboard`](../eri-brain-dashboard/), library [`packages/brain_core`](../packages/brain_core/), [`shared`](../shared/) | `eri-authz`, `eri-pg`, `eri-config`, `eri-obs` | ERI Brain, the web UI | `docker-compose.yml` (+ `core`, `memory`, `core-mcp`, `mcp-split` overlays) |
| Documents | [`eri-brain-ingest`](../eri-brain-ingest/) | | | profile `documents` |
| Assistant | [`brain-assist`](../brain-assist/) | | ERI Chat, desktop, `eri` CLI | `docker-compose.yml` |
| Files | `packages/brain_core/files` | `eri-files-*`, `eri-sync-*`, `bins/eri-files-server` | Files apps (Android, iOS), ERI Archive (Android), Mac folder sync | image `eri-files` |
| Share | | `eri-share-core`, `bins/eri-share` | web link page, ERI Files apps | image `eri-share`; off until `ERI_FILES_PUBLIC_LINKS=1` ([operate](operate/eri-share.md)) |
| Search | | `bins/eri-search` | | profile `search-gateway` ([operate](operate/eri-search.md)) |
| Mail | [`attachment-gate`](../attachment-gate/), [`attachment-sandbox`](../attachment-sandbox/), [`attachment-clamav`](../attachment-clamav/) | `eri-mail-core`, `eri-mail-send`, `eri-imip-bridge`, `bins/eri-mail` | ERI Mail (Android) | profiles `attachments`, `attachments-image`, `mail-core`, `mail-worker` |
| Contacts and calendar | [`vdirsyncer`](../vdirsyncer/), vendored DAV server in [`third-party/`](../third-party/) | `eri-pim-*`, `bins/eri-pim` | ERI Task | `docker-compose.contacts.yml` |
| Finance | finance agent in [`integrations/`](../integrations/), [`tax-packs`](../tax-packs/) | `eri-finance-engine`, `eri-finance-match` | Finance (Android, iOS) | profiles `finance`, `finance-engine` |
| Messages | [`wa-bridge`](../wa-bridge/) (Go), [`matrix-login-proxy`](../matrix-login-proxy/) | `eri-wa-outbound` | ERI Message (Android) | `docker-compose.matrix.yml`, profile `whatsapp` |
| ERI Code | `code-runner`, `code-sandbox`, `code-docker-proxy`, `code-gateway`, `code-hostd`, [`codegraph`](../codegraph/), [`docs-index`](../docs-index/), [`eri-coding-mcp`](../eri-coding-mcp/), [`apps/eri-cli`](../apps/eri-cli/) | `bins/eri-docker-proxy` | `eri` CLI | `docker-compose.code.yml` |
| Browser | [`browser-agent`](../browser-agent/) | | | `docker-compose.browser-crawler.yml`, profile `browser` |
| Other agents | chef and health agents in [`integrations/`](../integrations/), [`noop-bridge`](../noop-bridge/) | | | profiles `chef`, `health` |

Clients: [`apps/`](../apps/README.md) holds one Kotlin Multiplatform Gradle build for Android and the iOS frameworks
(`apps/brain-android`), the Swift shells (`apps/brain-ios`) and the desktop apps.

## 4. Things that stay where they are

These paths are used by installs, releases or other tools, so they do not move casually:

- the compose files, `install.sh`, `get.sh`, `.env.example`, `.env.essential`, `install/`, `models/`,
  `secrets/connectors/`: they are the content of the install bundle and of every install directory;
- `docs/brain-assist/spec/NNNN-*.md`: code and tests cite the numbered SPEC sections;
- `rust/` is one Cargo workspace and `apps/brain-android/` is one Gradle build: their members move only inside them;
- image names on the registry and release tag names.

## 5. Before you push

Run `scripts/precheck.sh`; the checks CI runs are listed in [AGENTS.md](../AGENTS.md) and
[Testing and CI](dev/testing-and-ci.md). Use invented data only (see "Personal data" in AGENTS.md).
