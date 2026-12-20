## 995. Modules and connectors: two layers, one settings model (2026-12-21, branch `feat/modules-connectors-spec`)

Status: specification, nothing implemented yet. Builds on §19 (connectable MCP servers), §32 and §311 (credential broker, connect
catalog), §182 (settings web first), §245 (agent tools by connector), §255 (core/full, Features) and the 17/12 three-class
decision (core / assistant / add-ons, manifest `/.well-known/eri-addon.json` owned by the core).

### 995.1 Two layers
1. **Connector**: a source plus credentials (a WebDAV-compatible file server, a calendar, a mailbox, a spreadsheet, a bank
   feed, an MCP server). Lives in the **core**: one catalog, one credential broker, one place to add, test and revoke.
   Connecting needs no add-on. A connected source feeds ingest and search (read-only index) with no further module.
2. **Module** (Files, Finance, Health; later others): a feature that **uses** connectors. Shipped as an add-on, declared by
   its manifest. Chat/Code are not modules: they belong to the core assistant world.

### 995.2 What a module declares (manifest, extends the add-on manifest)
- `id`, `title`, `version`, `needs` (core features it requires).
- `connectors`: the connector kinds it can use, each with a **role**:
  - `source` (read-only: indexed, searchable, shown in the module as a view), or
  - `backend` (the module reads and writes through it).
- `truth`: where the source of truth lives per data set: `connector` (wrapper) or `native`. One value per data set, changed
  only through the module's own switch (it can require a migration or a reconcile step, e.g. Finance cutover runbook).
- `capabilities`: what the module can do for each backend (`Capabilities`: e.g. `twoWaySync`, `shareLinks`, `semanticSearch`).
  Clients hide what a backend cannot do. The Files client `FilesBackend` + `Capabilities` (F5 plan) is the reference shape.
- `settings`: its own settings page (schema, not code), shown only when the module is installed.

### 995.2b Connector scope (decided 2026-12-21)
- **Default: per person.** Each person connects their own sources and credentials (as for mailboxes, §32); nobody else uses them.
- **Installation scope, by the admin.** An admin can (a) mark an existing connector as installation-wide, or (b) set that the
  connectors a chosen person or role adds are installation-wide from the start. An installation-wide connector is shared
  with the members the admin names, its credential is held by the installation (broker), and it shows in the catalog as
  shared with the person who owns it. Revoking it is an admin or owner action; modules using it fall back to native or to
  read-only and say so.
- The scope is a property of the connector, not of the module: the same module can use a personal and a shared connector.

### 995.3 Behaviour, without and with the module
| Situation | Result |
|---|---|
| Connector connected, module absent | Source indexed and searchable in the Brain, read-only. No module UI. |
| Module installed, no connector | Native mode only (nothing to wrap). |
| Module installed + compatible connector | Settings of the module offer wrapper or native per data set. Incompatible connectors are not offered. |
| Module removed | Connectors stay. Native data stays on disk and is exported through the module's export (§255 export/erase by module). |

### 995.4 Settings structure (extends §182, web first, apps in parity)
- **Core → Connectors**: the one catalog (add, test, revoke, who can use it). Replaces per-feature connection forms over time.
- **Core → Features** (exists, §255): the list of what is installed and what is missing; each installed module links to its page.
- **Module page**: appears with the module. Sections: Source of truth (wrapper/native), Connectors used (only compatible ones),
  Capabilities in effect, Data (export, erase), Advanced. No module setting lives in the core tabs.
- The wrapper/native toggle that is today in the Finance dashboard UI moves to the Finance module page.

### 995.5 Rules
- Credentials only through the broker; a module never stores a secret.
- Public repo describes connectors by standard (WebDAV, CalDAV, IMAP, MCP), never by product name; the concrete sources of a
  given installation stay in its private config.
- Defaults are secure and off: an installed module with no connector runs native and empty; flags default off.
- Everything a module shows from a connector carries its source and can be corrected (same rule as the file intelligence).

### 995.6 Rollout (each = commits on one branch, one PR)
M0 this SPEC + update §255.5 (files and notes are no longer connector-only once ERI Files is native).
M1 Core: Connectors page over the existing broker (no new storage); `GET /v1/app/connectors`.
M2 Manifest `modules[]` + `GET /v1/app/modules`; Features links to module pages.
M3 Finance: move wrapper/native switch to its module page (behaviour unchanged, flags unchanged).
M4 Files: module page with FilesBackend choice (native now, WebDAV later).
M5 Health, then others.

### 995.7 Open points
1. Does the manifest declare settings as a JSON schema rendered by the dashboard, or does each module ship its own tab? Recommended: schema first (apps get parity for free), custom tab only for exceptions.
2. Whether Health and Finance feeds (legacy, `ERI_LEGACY_FEEDS`) become connectors or stay add-on feeds (17/12 decision says add-on feeds). Recommended: stay as is until M5.
