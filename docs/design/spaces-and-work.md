# Spaces and Second Brain Work — one harness, two worlds

- Status: **accepted**, being implemented: Phase 1 PR 1 (schema and pure rules,
  SPEC §46), PR 2 (spaces/members API in mem0-api, SPEC §49), PR 3 (active space in
  mem0-api, document search and the agentmemory gateway; space-bound tokens, SPEC §50), PR 4
  (first-class projects, dual write, legacy copy, reads filtered by project, SPEC §51), PR 5 (repo
  inventory: primary/mirror proposals confirmed row by row, SPEC §52), PR 6 (space principal and
  turn assembly in brain-assist, skill scopes, SPEC §53), PR 7 (the space in every brain-assist
  store, project chats shared with the project, stored work re-checked, forge connections linked
  to a space, SPEC §54), PR 8 (the code world joins projects, SPEC §55), PR 9 (the space switcher in
  the dashboard and the apps, Sistema → Spazi, SPEC §56), PR 10 (moving a project to another space,
  SPEC §57); 2026-10-15
- Decision record: [ADR 0002](../adr/0002-spaces-and-native-ticketing.md)
- Scope: identity, visibility, data model, ticketing, automations, collaboration, UX,
  security and a phased plan. It is grounded in the code on `main` at the time of writing
  (`10c21b89`), and in the scale of a typical single-household install.

---

## Riepilogo in italiano

**Un solo harness, due mondi.** Second Brain resta un unico servizio (stessi container, stessa
ERI, stesse app), ma ogni cosa vive in uno **spazio**: lo spazio **Personale** (quello di oggi,
identico byte per byte per chi non crea altro) e uno o più spazi **Lavoro**. Un selettore in alto
nelle app (Second Brain web, ERI Chat; più avanti ERI Task e ERI Note) cambia lo spazio attivo, e
con esso le chat, i progetti, le memorie, gli agenti, gli strumenti e le notifiche che ERI vede.

- **Separazione dura.** In uno spazio Lavoro ERI non legge **mai** la memoria personale (né
  persona, né mail, né casa, né salute, né posizione). Dal Personale verso il Lavoro non passa
  niente; dal Lavoro verso il Personale passa solo ciò che chiedi esplicitamente (un'operazione
  di «collega» o «sposta», registrata). Le memorie di lavoro hanno un loro scope, come oggi
  `family`, ma **non** vengono fuse automaticamente nel token come i gruppi di casa.
- **Persone e ruoli**: proprietario, amministratore, membro, ospite, servizio. I **membri** sono
  persone che hanno già un account sul server (per esempio il partner), invitate a tutto lo spazio
  o solo ad alcuni progetti, con pieni diritti lì dentro. Gli **ospiti** sono persone esterne con
  un account ristretto creato da un invito Pocket ID; i loro limiti (modelli, turni al giorno, ERI
  sì/no) si scelgono nell'invito. L'**amministratore del server** può leggere tutti gli spazi:
  è un'impostazione dell'installazione («l'amministratore legge tutti gli spazi»), attiva per
  default su un'installazione con un solo proprietario, con registro di ogni lettura; su
  un'installazione multi-tenant si spegne.
- **Un solo spazio «Lavoro»** con tutti i lavori come progetti; altri spazi di lavoro (per
  azienda o cliente) sono possibili ma facoltativi. Ogni chat di lavoro vive dentro un progetto
  e compare anche nei Recenti con l'etichetta del progetto.
- **Progetti di prima classe**: oggi «progetto» vuol dire tre cose (cartella di ERI Chat,
  registro `projects` di mem0-api col diario di coding, progetto/repo di ERI Code e del grafo del
  codice). Diventano **un'entità sola** in uno spazio: un contenitore con cartella di chat
  («Lavoro › Acme Care»), ticket, documenti, decisioni e memoria di progetto, a cui si
  **allegano facoltativamente** repo GitHub/Forgejo/locali (0..n), un tracker esterno, cartelle,
  un calendario. **Un progetto non richiede un repo**: sessioni ERI Code e grafo del codice
  compaiono solo se c'è almeno un repo. Le connessioni GitHub/Forgejo sono strumenti dello
  spazio Lavoro (un token per spazio; se ne hai già uno salvato si riusa). Un repo allegato è
  **primario** o **specchio**: oggi Forgejo è in gran parte uno specchio di GitHub, quindi
  GitHub vince quando un repo esiste in entrambi, e i repo solo su Forgejo sono primari. La
  migrazione riconosce gli specchi da sola e chiede conferma.
- **Skill**: ogni skill ha un ambito — solo personale, solo lavoro, ovunque (default «ovunque»
  per quelle incluse; per le tue scegli il default nelle impostazioni). Le informazioni di lavoro
  nel brief del mattino personale sono un'impostazione per persona, spenta per default. **Si riusa tutto ciò che esiste**:
  il catalogo di ERI Code, codegraph/graphify, agentmemory e il suo gateway, eri-coding-mcp, le
  connessioni GitHub/Forgejo, la categoria `code` della cronologia.
- **Ticket nativi** (bug, feature, task) con stati, priorità, assegnatario, etichette, commenti e
  collegamenti a PR/commit/chat/sessioni di codice; API REST, strumenti MCP ed eventi. Poi plugin
  «porta il tuo strumento»: prima **GitHub Issues** in sincronia bidirezionale (webhook firmati,
  polling come ripiego), poi Forgejo, Linear, Jira — come Vikunja oggi è un'integrazione
  facoltativa.
- **Automazioni**: ERI Code (o il tuo Claude Code via MCP) può essere programmato per smistare e
  lavorare i ticket (ticket → ramo → PR in bozza → ticket aggiornato), sempre con approvazione dal
  telefono per ciò che esce dal server.
- **Collaborazione**: prima ospiti sul tuo server (invito, gruppo Pocket ID, accesso per
  progetto), poi **federazione** fra server Second Brain (progetti condivisi, domande fra agenti
  con identità firmata, come il broker di oggi).
- **Piano**: Fase 1 spazi + appartenenze + progetti + migrazione + selettore (zero cambiamenti
  per chi ha un solo spazio), Fase 2 ticket + pagina progetto + MCP, Fase 3 GitHub Issues +
  automazioni, Fase 4 ospiti, Fase 5 federazione. La Fase 1 è divisa in 10 PR piccole, elencate
  in §9.1.

---

## Contents

0. [Inventory: what exists today](#0-inventory-what-exists-today)
1. [Concepts and glossary](#1-concepts-and-glossary)
2. [Data model per store, IDs, migration and `space_id` propagation](#2-data-model)
3. [Visibility and permissions](#3-visibility-and-permissions)
4. [Ticketing backbone](#4-ticketing-backbone)
5. [Automations](#5-automations)
6. [Collaboration: guests, then federation](#6-collaboration)
7. [UX](#7-ux)
8. [Security and privacy threats](#8-security-and-privacy-threats)
9. [Phased plan](#9-phased-plan)
10. [Owner decisions and remaining questions](#10-owner-decisions-and-remaining-questions)

---

## 0. Inventory: what exists today

The design's first rule is **build on what exists**: every component below keeps its job and
gets a place in the new model. No new service is introduced in Phases 1–3; Phase 5 adds one small
federation endpoint to brain-assist.

### 0.1 Identity, scopes and storage

| Component | Where | What it stores / keys | Typical scale (one household) |
|---|---|---|---|
| User registry `brain_users` | Postgres (mem0-api), `packages/brain_core/db/migrations/0001,0005` | `user_id`, `kind` (`human` \| `shared` \| `agent`), `is_admin`, `is_primary`, `owner_id` (agents), `persona_prompt`, `emails[]` | a few humans (one admin), a shared account, agent scopes |
| Grants `brain_scope_grants` | Postgres, migration 0003, `brain_core/scopes/resolver.py` | `(subject, object, mode member\|reader)`; `merge_scopes(user)` = self + every **member** container, one level | a handful of grants |
| Agent ownership | `brain_core/scopes/ownership.py` | agent scope `<owner>-agents`, owner reads/writes, others need a reader grant | — |
| Tokens `mcp_tokens` | Postgres | `user_scope` (`alice+family`, `all`, an agent scope), hash only | tens of tokens, some still legacy `all` |
| Actor / Principal | `brain_core/auth/actor.py` (core services), `brain-assist/assist/auth.py` (`Principal`: `user_id`, `scopes`, `writable`, `speaker`) | identity per request; `shared_principal()` runs a shared conversation with the shared scope only (SPEC §31 finding 14) | — |
| Roles authority | `brain-assist/assist/authz.py` (SPEC §39.5) | `primary_user`, `is_admin`, `can_administer`, `owners(...)` | — |
| Admin audit | `brain_admin_audit` (SPEC §32.6) | actions on another person, names only | — |
| Memories | Postgres `mem0_memories.payload` | `user_id` (= scope), `project` (indexed), `type`, `metadata.source_ui`, `fact_key` | a few scopes, tens of thousands of memories, a minority tagged with a project |
| Documents (RAG) | Postgres `jarvis_rag.payload` | `user_id`, `source`, `doc_id` | a few scopes, hundreds of thousands of chunks |
| Per-user connectors | Postgres `brain_user_services (user_id, service, config jsonb)` | per person, or per shared account; multi-account keys `email:<id>` | one row per linked service |
| Credential broker | brain-assist `mcp_client/` + `brain_core/broker.py` (SPEC §32) | Ed25519 JWS `X-Brain-Identity` (`sub`, `aud`, `conns`, `cred`), JWKS at `/v1/broker/jwks` | key at `/data/broker_ed25519.pem` |
| OIDC | Pocket ID → oauth2-proxy (`brain-auth`) → nginx 8770 | `X-Forwarded-Email` (+ `X-Forwarded-Groups` already passed by default, unused) | — |

### 0.2 brain-assist stores (SQLite under `/data`)

| Store | Tables | Ownership key | Notes |
|---|---|---|---|
| `history.sqlite` (SPEC §16) | `projects`, `conversations`, `messages`, `conversation_user_state`, `memory_episodes`, `turn_runs`, `conversation_context` | `owner` = user or shared account; `category` (`chat`, `assistant`, `whatsapp`, `secretary`, `api`, `code`, `imported`) | migration 9 |
| `agents.sqlite` (§17) | `agents`, `agent_prefs`, `agent_versions` | `owner`, `visibility private\|everyone` | — |
| `mcp.sqlite` (§19) | `mcp_servers` | `owner`, `slug` unique install-wide | — |
| `schedules.sqlite` (§20) | `schedules`, `schedule_runs` | `owner`, stored `principal` | — |
| `ops_approvals.sqlite` (§15, §26) | `approvals` | `owner`, `kind ops\|mcp\|code`, `conversation_id`, `app` | — |
| `bg_tasks.sqlite` (§7.5) | `bg_tasks` | `user_id`, `principal` | — |
| `artifacts.sqlite` (§18) | `artifacts`, `artifact_versions` | `conversation_id`, `owner` | — |
| `notifications.sqlite` (§11) | `notifications` | `user_id`, `deep_link`, `source` | — |
| `skills.sqlite` (§42) | `skills`, `skill_state`, `skill_defaults` | `owner` (user or `*`) | — |
| `tasks_shared.sqlite` (§36.9) | pending shares, notify prefs, external-change state | CalDAV list key | personal tasks live on CalDAV (ADR 0001) |

### 0.3 The «code world» (reused, not replaced)

| Component | What it does today | What it stores, keyed by | Owner gate today |
|---|---|---|---|
| **ERI Code API** `assist/code/` (SPEC §25, §27, §28) | sessions in modes worktree / new / direct / clone; approvals for `start`, `pr`, `publish` | `code_sessions (id, owner, principal, conversation_id, mode, path, branch, pr_url, summary, session_mode, first_context)`; history conversation with `category=code` | `CODE_OWNERS` + `CODE_TOKEN_NAMES` (only the owner's own clients) |
| **Forge connections** (§25.13) | GitHub / Forgejo tokens for push, draft PR, repo creation, clone | `code_connections (owner, provider, base_url, public_url, token_enc, login)` (Fernet) | owner only, add/remove from the dashboard identity |
| **Project catalog** `GET /v1/code/catalog` (§28) | joins local folders under `CODE_ROOT`, their remotes, forge connections and the graph index | row `identity` = repo/graph **slug**; badges `local`, `github`, `forgejo`, `graph`; `push_targets` | owner only |
| **code-runner** + **code-sandbox** + **code-docker-proxy** + **code-hostd** | runs Pi in per-prompt sandboxes; worktrees on `eri/code/session-<id>`; clone with one-shot `GIT_CONFIG_*` credentials | session dirs, `context.md`, event log | runner token |
| **Project memory** `assist/code/memory.py` (§25.14) | context block for the first prompt: earlier sessions of the same **project slug**, coding journal, project doc, graph query, agentmemory lessons; on close posts a summary to the coding journal | — (reads) / `POST /v1/sessions/` (writes) | — |
| **mem0-api `projects` registry** | slug, name, `github_url`, `forgejo_url`, `language`, `siyuan_doc_id`; project doc (`/v1/knowledge/project-doc/<slug>`) | PK `slug`, **no owner column** | any authenticated caller |
| **Coding journal** `POST/GET /v1/sessions/` | session summaries from Claude Code hooks, ERI Code, Hermes | memories with `metadata.project`, `user_id` | per scope |
| **eri-coding-mcp** (+ `coding-mcp-oauth`) | MCP for Claude Code & co.: graphify queries (`query_graph`, `explain_node`, `affected_by`, `path_between`, `get_graph_report`, `list_repos`), coding journal (`log/recall/search_coding_sessions`), `get_project_doc` | graphs `GRAPHS_DIR/<repo>.json`, repos `REPOS_DIR/<repo>` | `_require_owner()` |
| **graphify nightly** `update-graphs.sh` | pulls every repo under `$BASE/repos`, rebuilds graphs + `index.json` | per repo slug | host cron |
| **codegraph** container (`--profile code`) | `@colbymchenry/codegraph`, stdio MCP over the `repos` volume, wired into Claude Code with `docker exec` | per repo folder | host access |
| **agentmemory** + **agentmemory-gateway** | agent memory (sessions, observations, lessons); the gateway forces `agentId = <agent scope>` per token | namespace = agent scope (`<owner>-agents`) | registry ownership rules |
| **Scale**: | a handful of forge connections, ERI Code sessions, registry projects and graph-indexed repos. A registry's Forgejo URLs can be **pull mirrors of GitHub repos** (Forgejo used as a backup), so GitHub can look under-represented: see the primary/mirror model in §2.4 | | |

**Observation that shapes the design.** These pieces already agree, by convention, on **one
key: the project slug** (folder name under `CODE_ROOT` = graph repo slug = `projects.slug` =
`payload.project` of journal memories = the slug ERI Code's memory block looks up). What is
missing is (a) an **owner/space** on the slug, (b) an explicit link between the slug and the chat
folder, the repo URLs and the tickets, and (c) per-space access in the owner-only gates. That is
exactly what the Project entity adds (§2.4).

### 0.4 Clients

| Client | Navigation today | Relevant state |
|---|---|---|
| Dashboard (`mem0-dashboard/js/app.js`) | `NAV` groups `giornata`, `conoscenza`, `persone`, `vita`, `sistema`; Chat tab with side panel (Projects, Code, Artifacts, Scheduled, Agents, Studio) | no build step; `js/api.js` adds headers |
| Second Brain (Android `androidApp`) | `ShellNav`, `SectionNav`; profiles (`core/network/.../profile/Profiles.kt`: server + token) | one push registration per app (§26.1) |
| ERI Chat (`app-chat`) | Claude-style side panel (§22), Code screens, Studio | uses the Second Brain profile (`ShareProfileActivity`) |
| ERI Task (`app-tasks`), ERI Note (`app-notes`) | CalDAV tasks, Nextcloud Notes, both strictly personal | — |

---

## 1. Concepts and glossary

| Term | Definition |
|---|---|
| **Space** | A container of data and configuration with its own members, memory scope, projects, agents, tools, automations, notifications and audit. Two kinds: **personal** (exactly one per human, created implicitly, only its owner is a member; it *is* today's experience, household shared accounts included) and **work** (created by a person, any number, members with roles). |
| **Active space** | The space a request acts in. Chosen by the client (switcher), carried as `X-Brain-Space` / WS `hello.space_id`, **verified** by the server against memberships. Absent = the caller's personal space (backward compatible). |
| **Membership** | `(space, user, role, project_scope)`. Roles, from most to least powerful: **owner** (can delete/transfer the space, at least one), **admin** (members, integrations, automations, settings), **member** (read/write content), **guest** (an external person with a restricted account), **service** (a non-human principal: an automation, ERI Code run, an external agent token; capabilities declared, no UI login). `project_scope` is `all` (every project of the space) or `selected` (only the projects listed in `brain_project_members`): a member can be invited to a whole space or to some projects only, with full rights inside them. Guests are always `selected`. |
| **Member vs guest (people)** | A **member** is a person who already has an account on the server (a household member, a colleague with a full account): invited to a space or to specific projects, they keep their own Personal space. A **guest** is an external person who gets a **restricted account** through a Pocket ID invite: no Personal space features, limits chosen per invite (models, daily ERI turns, ERI on/off). |
| **Server roles** (unchanged) | primary user, administrator (`is_admin`), person. Plus a new **account type** `guest` for external people (Phase 4). Whether a server administrator can read work-space content is an **install-wide setting** (§3.3), on by default for a single-owner install. |
| **Household group** | Today's `kind: shared` account (e.g. `family`). Stays what it is: a group *inside* personal spaces (its conversations, lists and memories appear in each member's Personal space as now). It is **not** a work space. |
| **Project** | A first-class **container in one space** (the default work space «Lavoro» holds all of the owner's work as projects): name, slug, description, instructions, status, members (guests), its chat folder, tickets (native tracker always available) and project memory. Everything else is an **optional attachment** (0..n): repos (GitHub / Forgejo / local folder), an external tracker, docs and folders (SiYuan, Nextcloud), a work calendar, automations. A project **does not need a repo**: a non-code project (docs, tickets, chats, files, meetings) is a first-class case. Code features (ERI Code, code graph, coding journal, PR links) appear only when at least one repo is attached. |
| **Work-space tools** | Integrations configured **on the work space** and used by its projects: GitHub / Forgejo connections, external trackers, a work Nextcloud or calendar, MCP servers. Personal connections never serve a work space unless the person explicitly binds them (§3.5). |
| **Ticket** | A unit of work in a project: bug, feature, task, chore, question. Native store, optionally mirrored to an external tracker by a **sync plugin** (GitHub Issues first). |
| **Automation** | A schedule (§20) or an event rule (ticket created/labelled, PR merged…) in a space that runs ERI, an agent or an ERI Code session as a **service** principal, under guardrails and approvals. |
| **Link (cross-space)** | An explicit, audited operation that copies or moves *one* item across spaces (a project moved from Personal to Work, a memory copied, a chat moved). Nothing crosses spaces implicitly. |
| **Federation link** | A trust relationship between two Second Brain servers (keys exchanged out of band) that lets a work space share projects with members of another server, and lets agents query across with signed, scoped identity. |

---

## 2. Data model

### 2.1 Principles

1. **Additive and nullable.** Every existing table gets at most new nullable columns; `NULL`
   `space_id` means «the owner's personal space». No row has to be rewritten for Phase 1 to work,
   so deploys are zero-downtime and old images keep running against the new schema (rollback =
   redeploy the previous image).
2. **Personal space = today's scopes.** A personal space's memory scope set is exactly what the
   token resolves to today (`merge_scopes`: self + household groups + reader grants + owned agent
   scopes). Personal data is never rewritten or re-keyed.
3. **A work space is a scope, like `family`, but never merged implicitly.** Each work space has a
   registry row (`brain_users.kind = 'work'`) that is its memory/document/connector scope. Every
   service that already filters by `payload.user_id` therefore works unchanged; only the
   *resolution* (which scopes a request may use) changes: a `work` scope enters a request's scope
   set **only when that space is active**, never through `merge_scopes`.
4. **One authority per fact.** Spaces, memberships and projects live in Postgres (mem0-api is
   already the registry authority and every service caches its registry snapshot). Tickets live
   in brain-assist next to history (it is the harness; one process, SQLite, FTS5), behind a
   `TicketStore` interface like ADR 0001's `TaskBackend`.

### 2.2 IDs

| Object | Format | Why |
|---|---|---|
| Personal space | `personal:<user_id>` | deterministic: any service can compute it without a lookup; backfill is idempotent |
| Work space | `ws_<ulid>` (26 chars Crockford base32) | opaque, sortable, safe in URLs and federation (`ws_…@<server-id>`) |
| Work scope (registry row) | `w-<8 base32>` (fits the `_valid_uid` rule `[a-z][a-z0-9_-]{1,30}`) | the value stored in `payload.user_id`, `brain_user_services.user_id`, history `owner` |
| Project | `pr_<ulid>`; **slug** unique per space (`[a-z0-9][a-z0-9._-]{0,63}`, today's convention) | slug keeps the code world's key; the id survives renames and moves |
| Ticket | `tk_<ulid>`; human key `<PROJECTKEY>-<n>` (e.g. `ACME-12`), `n` per project | stable id for links/sync, readable key for people and commits (`Fixes ACME-12`) |
| Server (federation) | `srv_<ulid>` + Ed25519 public key | — |

### 2.3 Postgres (mem0 DB) — migration `0006_spaces.sql` (+ mem0-api `_ensure_*` mirror)

```sql
CREATE TABLE IF NOT EXISTS brain_spaces (
    id          text PRIMARY KEY,               -- personal:<uid> | ws_<ulid>
    kind        text NOT NULL CHECK (kind IN ('personal','work')),
    scope_id    text NOT NULL REFERENCES brain_users(user_id),  -- memory/doc/connector scope
    name        text NOT NULL,
    slug        text,                            -- unique among work spaces
    color       text, icon text,
    instructions text NOT NULL DEFAULT '',      -- space-level ERI instructions (user message)
    settings    jsonb NOT NULL DEFAULT '{}',    -- flags (allowed personal skills, guest ERI quota…)
    status      text NOT NULL DEFAULT 'active', -- active | archived
    home_server text,                            -- NULL = this server (federation, Phase 5)
    created_by  text, created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (scope_id)
);

CREATE TABLE IF NOT EXISTS brain_space_members (
    space_id   text NOT NULL REFERENCES brain_spaces(id) ON DELETE CASCADE,
    user_id    text NOT NULL REFERENCES brain_users(user_id) ON DELETE CASCADE,
    role       text NOT NULL CHECK (role IN ('owner','admin','member','guest','service')),
    project_scope text NOT NULL DEFAULT 'all' CHECK (project_scope IN ('all','selected')),
    limits     jsonb NOT NULL DEFAULT '{}',      -- guests (from the invite): eri, models, turns_per_day
    invited_by text, created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz,                      -- guests, service tokens
    PRIMARY KEY (space_id, user_id)
);

CREATE TABLE IF NOT EXISTS brain_projects (
    id          text PRIMARY KEY,                -- pr_<ulid>
    space_id    text NOT NULL REFERENCES brain_spaces(id),
    slug        text NOT NULL,
    key         text,                            -- ticket prefix, e.g. ACME
    name        text NOT NULL, description text, instructions text NOT NULL DEFAULT '',
    status      text NOT NULL DEFAULT 'active',  -- active | paused | archived
    legacy_slug text,                            -- row of the old `projects` table it absorbed
    created_by  text, created_at timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (space_id, slug), UNIQUE (space_id, key)
);

CREATE TABLE IF NOT EXISTS brain_project_links (
    project_id text NOT NULL REFERENCES brain_projects(id) ON DELETE CASCADE,
    kind       text NOT NULL,  -- repo | code_path | graph_repo | chat_folder | journal_slug
                               -- | siyuan_doc | nextcloud_folder | calendar | agent_scope | tracker
                               -- every kind is optional: a project with no row here is valid
    ref        text NOT NULL,  -- URL, path, slug or id (never a secret)
    meta       jsonb NOT NULL DEFAULT '{}',      -- provider, connection_id, default branch…
    role       text,                             -- repos only: 'primary' | 'mirror'
    mirror_of  text,                             -- repos with role 'mirror': ref of the primary
    PRIMARY KEY (project_id, kind, ref)
);

CREATE TABLE IF NOT EXISTS brain_project_members (  -- for project_scope = 'selected'
    project_id text NOT NULL REFERENCES brain_projects(id) ON DELETE CASCADE,
    user_id    text NOT NULL REFERENCES brain_users(user_id) ON DELETE CASCADE,
    role       text NOT NULL DEFAULT 'member',   -- admin | member | guest | guest_readonly
    PRIMARY KEY (project_id, user_id)
);

CREATE TABLE IF NOT EXISTS brain_space_audit (
    id bigserial PRIMARY KEY, space_id text NOT NULL, actor text NOT NULL, via text,
    action text NOT NULL,       -- member.add|role.change|project.move|breakglass.open|…
    target text, detail jsonb NOT NULL DEFAULT '{}',  -- names only, never values/secrets
    created_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE mcp_tokens ADD COLUMN IF NOT EXISTS space_id text;   -- token bound to one space
ALTER TABLE brain_users ADD COLUMN IF NOT EXISTS account_type text NOT NULL DEFAULT 'member';
                                                                 -- member | guest (Phase 4)
-- install-wide settings live in the existing brain_settings table (key/value):
--   spaces.admin_read_all  = true|false  (§3.3; default true when the install has one
--                                         human owner, false otherwise)
--   spaces.default_space   = 'Lavoro'    (name of the work space created on first use)
```

`kind` of `brain_users` gains the value `work` (used only by work-space scope rows; `ownership.py`
gets `KIND_WORK`). **Backfill** (idempotent, in the migration): one `brain_spaces` row
`personal:<uid>` per active human, `scope_id = <uid>`, member `owner`. No grant is written for
work scopes: membership lives only in `brain_space_members`, which is what keeps them out of
`merge_scopes` (and out of every token issued with `@me`).

**Legacy `projects` table** (global slug, no owner): kept as is. Its 14 rows are copied into
`brain_projects` in the **primary user's personal space** (`legacy_slug = slug`, links
`repo` from `github_url`/`forgejo_url`, `siyuan_doc`, `journal_slug = slug`, `graph_repo = slug`
when a graph exists, `code_path` when a folder exists under `CODE_ROOT`). `/v1/projects/*`
dual-writes both tables during Phase 1 and reads the new one; old images still read/write the old
table, so a rollback loses nothing. The old table is dropped no earlier than Phase 3.

### 2.4 Project = a container; attachments reuse what already exists

**Always present** (created with the project, whatever its kind): the chat folder, the native
ticket list, project memory (`payload.project` in the space scope), project docs/decisions.

**Optional attachments** (`brain_project_links`, 0..n each):

| Attachment | Kinds | Unlocks |
|---|---|---|
| Repository | `repo` (GitHub / Forgejo URL + `connection_id` of a **work-space** forge connection), `code_path` (local folder under `CODE_ROOT`) | ERI Code sessions, code graph (`graph_repo`, only if the repo is indexed), coding journal, PR/commit links on tickets, `work_ticket` automations |
| External tracker | `tracker` (GitHub Issues of an attached repo, Forgejo, Linear, Jira) | two-way sync (§4.5); without it, tickets are native only |
| Docs and folders | `siyuan_doc`, `nextcloud_folder` (a work-space Nextcloud connector, §21 project folders reused) | retrieval and files in project chats |
| Calendar | `calendar` (a list on the work space's CalDAV connector) | meetings in the project page and agenda tools in the space |
| Agent memory | `agent_scope` | agentmemory namespace for agents working on the project (defaults to the space's) |

UI and tools derive from the attachments: a project without a repo shows no «Codice» tab, no
graph, no «Lavora con ERI» on tickets; the catalog of ERI Code lists only projects with a repo.
GitHub/Forgejo connections are **work-space tools** (`code_connections.space_id`): attached
once to the space, picked per repo.

**Primary and mirror repositories.** On a typical self-hosted install Forgejo can be mostly a
backup of GitHub (pull mirrors refreshed every few hours), a few repositories exist only on
Forgejo, and the
legacy registry points several projects at the Forgejo mirror instead of GitHub. So a repo
attachment has a `role`:

| | `primary` | `mirror` (`mirror_of` = the primary's ref) |
|---|---|---|
| Issues sync (§4.5) | yes | never (a mirror's issues are ignored) |
| ERI Code clone / fetch / push / draft PR | yes | never pushed to; may serve as a read-only fallback clone source when the primary is unreachable |
| Code graph, coding journal, PR links on tickets | keyed on the primary | — |
| Shown in the UI | as the repo | as a «backup» badge on the primary |

Rules: exactly one primary per *codebase*; when a repo exists on both GitHub and Forgejo,
GitHub is the primary unless the owner says otherwise; a Forgejo-only repo is primary.

**Auto-detection (migration step M3b, then on every new attachment), confirmed by the owner:**

1. For each Forgejo repo reachable with the space's Forgejo connection: `GET /api/v1/repos/{o}/{r}`
   → `mirror: true` and `original_url` → it is a pull mirror of that URL (credentials stripped).
   `GET …/push_mirrors` → a Forgejo repo that pushes elsewhere is the primary of those targets.
2. Otherwise, same normalised name on GitHub and Forgejo **and** the same head commit of the
   default branch (`GET …/branches/{default}`) → «probably the same codebase»; GitHub proposed
   as primary.
3. The result is a **proposal list** (repo → GitHub? → Forgejo? → mirror-of → proposed primary)
   shown in «Collegamenti» (and returned by a dry-run of `scripts/migrate-projects-to-spaces.py`);
   nothing is written until the owner confirms each row. Registry rows whose `forgejo_url`
   points at a mirror get `github_url` filled from the mirror's `original_url`.

| Existing thing | Becomes | Link kind | Change needed |
|---|---|---|---|
| ERI Chat folder (history `projects` row) | the project's **chat folder** (1:1) | `chat_folder` | history migration 10: `projects.brain_project_id`, `projects.space_id`; creating a Project creates its folder; the folder's `instructions`, `knowledge_folders`, `default_agent_id` stay where they are |
| mem0-api `projects` row (slug, URLs, SiYuan doc) | the project's identity, repos and doc | `repo`, `siyuan_doc`, `journal_slug` | copied (§2.3); `/v1/knowledge/project-doc/<slug>` resolves the slug **within the active space** |
| ERI Code catalog row (`identity` slug, local path, remotes, badges) | the project's **workspace** | `code_path`, `repo`, `graph_repo` | catalog rows get `project_id` (match by slug or remote URL); «Nuova sessione» from a project pre-selects it; sessions get `space_id` + `project_id` |
| `code_connections` (GitHub / Forgejo token) | a **space connector** for forge access (push, PR, issues sync) | `repo.meta.connection_id` | add `space_id` (NULL = personal); a work space can own its connections; Phase 3 uses the same token for Issues |
| graphify graphs (`GRAPHS_DIR/<repo>.json`), `update-graphs.sh` | the project's **code graph** | `graph_repo` | eri-coding-mcp: access by project membership instead of `_require_owner()`; the nightly job is unchanged |
| codegraph container (stdio MCP over `repos`) | the same graph, for local Claude Code | `code_path` | unchanged (host tool); documented as the project's local graph |
| Coding journal (`/v1/sessions`, memories with `metadata.project`) | the project's **history of work** | `journal_slug` | written to the **space scope** (`user_id = <work scope>`) when the project is in a work space; ERI Code's `memory.py` reads the journal of the project's space |
| agentmemory namespace `<owner>-agents` | the space's **agent memory** | `agent_scope` | a work space gets its own agent scope `<work scope>-agents` (`kind agent`, `owner_id` = the work scope); `ownership.py`: members of the owning space read/write it; tokens minted for a work space are bound to it |
| `mem0_memories.payload.project` | project memory | — | unchanged key; plus `payload.space_id` on new writes (filter helper, not authority: the scope is the authority) |
| Artifacts, docs, decisions | the project's documents | via conversation / `siyuan_doc` / `nextcloud_folder` | Phase 2: a «Decisions» list (ADR-style records) stored as project docs |
| Tickets (new) | the project's work queue | `tracker` (external) | Phase 2 |

### 2.5 brain-assist SQLite stores

All columns nullable, `NULL` = personal space of the row's `owner`. Each store's list endpoints
filter by the **active** space; a row is never visible in another space.

| Store / table | New columns | Rule |
|---|---|---|
| history `projects` | `space_id`, `brain_project_id` | a work-space folder is owned by the **work scope** (like a `family` project today), so §16.6 sharing logic applies as is |
| history `conversations` | `space_id`, `visibility` (`private` \| `project`) | in a work space **every chat lives in a project** (a chat without a project is allowed but not offered by default, §7.3); the **author** is the `owner`; project chats are **shared by default** (`project`): every member of the project sees them and can continue them and act in them (new turns, regenerate, branch, approve their own requests); a member can still create a `private` chat |
| `agents` | `space_id` | agents of a work space are usable there only; `visibility: everyone` keeps meaning «every member of this space» |
| `mcp_servers` | `space_id`; `slug` unique per space | personal servers are never offered in a work space (their tokens may reach personal data) |
| `schedules` (+ runs) | `space_id`, `project_id`, `trigger` (`cron` \| `event`), `run_as` | §5 |
| `code_sessions` | `space_id`, `project_id`, `ticket_id` | ERI Code gate becomes «space member with code permission», §3 |
| `code_connections` | `space_id` | — |
| `approvals` | `space_id` | approvers are resolved per space (§3.2) |
| `bg_tasks`, `artifacts`, `notifications` | `space_id` | notifications carry it to the phone (§7.5) |
| `skills` | `space_id` (a skill installed for one space); `skill_state.scope` (`personal` \| `work` \| `everywhere`); `settings.skills_default_scope` per person | §3.5 |
| `memory_episodes` | — | the conversation's space decides where end-of-conversation memory is written |
| new `tickets.sqlite` | — | §4 |

### 2.6 Memories, documents, agent memory

| Store | Key used today | Work space | Change |
|---|---|---|---|
| mem0 memories, journal | `payload.user_id` | `user_id = <work scope>` | none in storage; resolution only |
| eri-rag documents | `payload.user_id` | a work space's connectors (e.g. a work Nextcloud folder) ingest with `user_id = <work scope>` | `mem0-ingest` iterates space scopes that have connectors (they are registry rows) |
| agentmemory | `agentId` | `<work scope>-agents` | gateway resolves namespaces with the space rules |
| Coding journal | memories with `metadata.project` | as above | — |

### 2.7 `space_id` propagation

```
client (switcher) ──X-Brain-Space / hello.space_id──▶ nginx (pass-through, never invented)
   ▶ brain-assist: Principal.space = verify(member(user, space))   ─┐
   ▶ mem0-api / rag-api: Actor.space = same check (registry snapshot) │ 403/404 if not a member
   ▶ tool servers: broker JWS claim `spc` (+ `srl` role)             ─┘
   ▶ stored rows: space_id column; runs/schedules store it with the principal
```

- **Header, verified.** `X-Brain-Space` is a *selector*, never an authority: the server
  intersects it with the caller's memberships (registry snapshot, 60 s cache). Unknown or not a
  member → `404 space.not_found` (no existence oracle). A token with `mcp_tokens.space_id` is
  **bound**: the header can only repeat it (else 403 `space.token_bound`).
- **Default.** No header = `personal:<user_id>`: every current client keeps working unchanged.
- **Principal.** `Principal` (brain-assist) and `Actor` (brain_core) get a frozen `space`
  (`id, kind, role, scope_id, readable, writable`). For a **work** space,
  `readable = writable = (scope_id, <scope_id>-agents)` (+ guests: filtered by project, §3.4);
  this mirrors `shared_principal()` exactly — which is already the proven pattern for «nothing
  personal of the speaker reaches a transcript others read».
- **Stored principals** (schedules, bg tasks, code sessions, approvals) store `space_id`;
  `current_scope()` re-checks membership **at run time** (finding 26 pattern): a removed member's
  automation stops with `space.member_gone`.
- **Broker.** `X-Brain-Identity` gains `spc` (space id) and `srl` (role) claims. Tool servers that
  ignore them keep working (claims are additive). `X-Brain-Connectors` in a work space carries the
  **space's** connectors plus the person's connectors they explicitly bound to that space (§3.6).
- **Push / deep links.** Payloads and deep links carry `space` (`brain://chat/<id>?space=ws_…`);
  opening one switches the app to that space after verifying membership.

### 2.8 Migration of existing data (zero-downtime, reversible)

| Step | What | Reversible by |
|---|---|---|
| M1 | `0006_spaces.sql`: new tables, nullable columns, personal-space backfill | tables unused by old images; `DROP` only after Phase 3 |
| M2 | history migration 10, other SQLite stores: nullable columns | old images ignore unknown columns (they select named columns) — verified per store before merge |
| M3 | legacy `projects` → `brain_projects` (personal space of the primary user) + links | dual-write keeps the old table current |
| M3b | **repo inventory**: detect primary/mirror pairs (§2.4) across the space's GitHub and Forgejo connections and the registry URLs; proposal list, owner confirms row by row | links are rows; delete them |
| M4 | link history chat folders to projects **by explicit owner action** (UI «Collega a progetto») or by exact slug/name match offered as a suggestion, never silently | unlink |
| M5 | owner creates «Lavoro», then **moves** projects into it (§3.7): moving re-keys the project's chat folder, conversations, code sessions, journal memories (`payload.user_id`), agentmemory namespace, tickets; preview first, audited | move back (same operation, reverse direction); the operation records every id it moved |

`SPACES_ENABLED` (mem0-api + brain-assist, default **off** until the clients ship): off = every
request resolves to the personal space, work spaces are invisible but intact.

---

## 3. Visibility and permissions

### 3.1 Space roles × resources (inside one work space)

R = read, W = create/edit, D = delete, A = approve/administer, — = invisible (404). «own» = rows
they authored. A **member** with `project_scope = selected` (e.g. a household member invited to
two projects only) has the member column **inside those projects** and sees nothing else of the
space (other projects, space-wide memory without a project tag, space settings → 404). Guests
are always project-scoped and additionally bound by their invite limits (§3.4).

| Resource | owner | admin | member | guest (invited projects only) | service (declared caps) |
|---|---|---|---|---|---|
| Space settings, instructions | R W D | R W | R | — | — |
| Members & roles | R W (incl. owners) | R W (not owners) | R | R (names in their projects) | — |
| Projects | R W D | R W D | R W | R (invited) | R |
| Project links (repos, folders) | R W | R W | R | R (no credentials ever) | R |
| Tickets | R W D | R W D | R W | R W (invited projects; no delete; no move) | R W per caps (no delete, no close by default) |
| Ticket comments | R W D | R W D | R W, D own | R W, D own | W (signed «via automation») |
| Chats: `project` visibility (default; read **and continue/act**) | R W | R W | R W | R W in invited projects | W (its own run chats) |
| Chats: `private` | own | own | own | own | own |
| Space memory (mem0 scope) | R W | R W | R W (selected scope: `payload.project ∈ invited`) | R only `payload.project ∈ invited` | R; W only if cap `memory_write` |
| Agent memory (`<scope>-agents`) | R W | R W | R W | — | R W (its namespace) |
| Documents (space RAG) | R | R | R | R (project folders only) | R |
| Agents (Studio) | R W D | R W D | R, W own | use only those the admin exposes to guests | — |
| Connectors of the space | R W (secrets write-only) | R W | — (used through tools) | — | — (used through broker) |
| MCP / OpenAPI servers | R W | R W | R (use) | use only allowlisted read tools | per caps |
| Approvals | A (any in space) | A (any in space) | A own requests | A own requests (never automations) | never approves |
| Automations / schedules | R W D | R W D | R, W own (non-code) | — | — |
| ERI Code sessions | R W | R W | R W if `code` permission | — (Phase 4 option: read-only diff/PR links) | runs as itself |
| Audit (`brain_space_audit`) | R | R | R (own actions) | — | — |
| Federation links of the space | R W | R | R (list) | — | — |

### 3.2 Approvals

- Every approval stores `space_id`. Who may decide: the requester (as today) **and** the space's
  owners/admins for requests raised by a **service** principal (automations). Guests never
  approve anything raised by an automation; a service never approves.
- The phone shows the space name and colour on the card and in the push; ERI Chat inline
  approvals (§26.3) work unchanged.
- Things that always need a human approval, whatever trust settings say: anything that leaves the
  server under the space's identity (push, PR, publishing a repo, outbound sync of an
  automation-authored comment, a federation share), deleting/closing tickets in bulk, moving
  a project across spaces, adding a guest.

### 3.3 The server administrator: an install-wide setting

Owner decision (2026-10-14): on a self-hosted install the person who runs the server sees
everything on it. That is made **explicit and configurable** rather than implicit:

`spaces.admin_read_all` (install-wide, in `brain_settings`, changed from *Sistema →
Spazi* by an administrator, every change audited and notified to every space owner):

| | `admin_read_all = on` (default for a **single-owner** install: one human `is_primary` admin and no other admin) | `admin_read_all = off` (recommended for **multi-tenant** installs: several unrelated people or companies) |
|---|---|---|
| See that a space exists, name, owners, members, storage | yes | yes |
| Read chats, memories, tickets, docs, agent memory of a space they are not a member of | **yes, read-only**, from an «Amministrazione» entry (never in their own ERI turns: an admin's ERI still runs in the admin's active space only) | **no** (404); break-glass only if `SPACES_BREAKGLASS=1`: time-boxed read-only session, reason required |
| Write in a space they are not a member of | no (they can add themselves as a member, which is audited and visible to the members) | no |
| Audit | every admin read of another space's content → `admin.read` in that space's audit (throttled to one row per 10 min per area, like §32.6 `view`), visible to its owners/admins; members see «un amministratore del server ha consultato questo spazio» | `breakglass.open` + notification to every owner/admin |
| Manage server users, deactivate a person | yes | yes |

Default selection at first start of Phase 1: `on` when the registry has exactly one active
human admin; `off` otherwise. The setting is shown in the space's «Membri» tab («Gli
amministratori del server possono leggere questo spazio: sì/no») so members and guests know.

**Trade-off.** `on` matches the reality of a home server (the operator can read the database
anyway) and makes support easy; it is wrong for an install hosting unrelated tenants or guests
who were promised confidentiality, which is why guests are told at invite time. Either way the
boundary is a product rule, not cryptography: whoever operates the machine can read the
database, and the admin page says so plainly, as «Accessi alle memorie» does for agent memory.

### 3.4 Guests

- Account type `guest` (Pocket ID group, §6.1). A guest has **no personal space features**: no
  connectors, no ingest, no mail/home/health/finance/location tools, no ERI Code, no paid models,
  no Studio. They log into the same apps and see only the work spaces/projects they are invited
  to.
- Their space role is `guest` + `brain_project_members` rows. Reads of space memory and RAG are
  filtered by `payload.project ∈ invited projects`; memories without a project are invisible to
  them. Writes they cause (end-of-conversation memory) are tagged with the project.
- **Limits are set per invite** and stored on the membership (`limits`): `eri` on/off, `models`
  (default: local models only; paid models never unless the space allows them), `turns_per_day`
  (default 50), `expires_at`. An admin can change them later; the guest sees their limits in
  their profile. Tool allowlist = the space's guest profile (read tools + ticket tools on
  invited projects).
- Members are not guests: an existing account invited to a space or to some projects keeps
  their own Personal space and full ERI; no limits apply to them.

### 3.5 Cross-space rules

| Flow | Rule |
|---|---|
| Personal memory → work turn | **never**: the work principal's scope set does not contain the person's scope; no persona, no personal skills unless allowed (below), no personal prefetch, no personal MCP servers, no personal connectors |
| Work memory → personal turn | **never implicitly**. Work info in the personal **morning brief** (e.g. «3 ticket assegnati a te in Lavoro», next work meetings) is a **per-person setting, off by default** (`agenda/prefs.work_in_brief`, per space): when on, the brief reads the work space with the person's own membership and renders counts/titles as brief lines — never written to personal memory, never in other personal turns |
| Household group ↔ work | never |
| Work space A ↔ work space B | never; each is its own scope |
| Explicit link/move | «Sposta in…» / «Copia in…» on a project, chat, memory or ticket: preview of everything that moves, approval when it leaves a space the person does not own, audited in **both** spaces |
| Skills | every skill has a **scope**: `personal` (only in the Personal space), `work` (only in work spaces), `everywhere`. Built-ins default to `everywhere` («Modalità ADHD / focus» included); for their own skills each person chooses the default scope of new skills in settings (`skills_default_scope`, initial value `personal`, because a personal skill may contain personal facts) and can change any skill's scope in Studio → Skill. Stored per person in `skill_state.scope`; the skills block of §42.2 is built from the skills whose scope matches the active space kind |
| Persona | the personal `persona_prompt` never enters a work space; the space's `instructions` do (in the user message) |

### 3.6 How ERI is scoped by the active space

| Turn ingredient | Personal (unchanged) | Work space |
|---|---|---|
| Principal | token's scopes | `space_principal()` = work scope (+ its agent scope), speaker kept |
| System prompt | `assistant` variant, persona, skills block (scope `personal`/`everywhere`) | same base text; persona replaced by a fixed «work» persona line; skills block with scope `work`/`everywhere` (§3.5) |
| Tool block | role's `CANONICAL` order | **the same block** (byte-identical up to the MCP tail), see cache note; ticket tools are appended to `CANONICAL` for everybody in Phase 2 |
| Tool permission | role's | role ∩ space profile (`SPACE_TOOLS`: memory/RAG/web/tickets/code/agenda-on-work-calendar; **never** mail, home, camera, location, health, finance, phone-device personal tools unless the space binds a connector for them), enforced **at execution** like agents (§17.3) |
| MCP/OpenAPI tools | personal servers | the space's servers only |
| Brain prefetch | personal scopes | the work scope (+ project filter for guests) |
| Project context | chat-folder instructions | project instructions + links summary, in the user message |
| End-of-conversation memory | personal scope | work scope, tagged with `project` |

**Prompt cache.** Qwen renders `# Tools` before the system prompt (§17.3 measurements). Keeping
the built-in tool block byte-identical across spaces means a switch Personal ↔ Work re-prefills
only the system prompt + history (~1–1.5k tokens, ≈1 s on the reference GPU), not the ~3k-token
tool block. Work spaces with their own MCP servers append them after the built-ins (as §19.4), so
each space has a stable prefix of its own; the cost is one cold prefill per space per cache
eviction. With two llama-swap slots, alternating two spaces stays warm; a third active space
competes — measured cost to be recorded in the Phase 1 PR that changes the prompt (acceptance
criterion).

### 3.7 Moving a project into a work space

`POST /v1/spaces/{target}/import` `{project_id, include: [chats, sessions, journal, memories,
agent_memory, tickets], dry_run}` → a preview with counts; the real run (owner of both spaces, or
owner of source + admin of target, plus phone approval) re-keys `owner/space_id` of the rows and
`payload.user_id` of the project's memories (`payload.project == slug` and
`metadata.project == slug`), moves the agentmemory sessions of that project, writes a reversible
move record (ids before/after) and audits on both sides. Owner decision (2026-10-14): **every
memory, journal entry, label and agent-memory session tagged with the project moves with it**
and is re-linked to the project in the target space (preview first). Memories without a project
tag never move automatically; the preview lists «possibly related» ones for manual choice.

*As built (PR 10, SPEC §57):* `POST /v1/spaces/{source}/projects/{pid}/move` on brain-assist
`{target_space_id, dry_run, share_chats, plan_id}`, driving mem0-api's internal phases
(`plan → begin → apply → finish`); owner/admin of both spaces; the dry run's `plan_id` is the
confirmation. What differs from the sketch above is listed under «Found by Phase 1 PR 10» (§10.2):
agent-memory sessions are counted but cannot move, the «possibly related» list is not built.

---

## 4. Ticketing backbone

### 4.1 Native vs embedding an OSS tracker

| Option | Licence (as published by the project; re-check at adoption) | Fit |
|---|---|---|
| Plane | AGPL-3.0 | heavy (several services), own users/workspaces; AGPL network clause on an MIT product |
| OpenProject, Redmine | GPL-3.0 / GPL-2.0 | heavy Ruby stacks, own auth |
| Leantime, Vikunja | AGPL-3.0 | Vikunja was just retired as the task store (ADR 0001) |
| Taiga | MPL-2.0 | Django + several services; own users |
| Huly | EPL-2.0 | large platform |
| Kanboard | MIT | PHP, separate service and users; licence-compatible but an extra stack to secure |
| Forgejo / Gitea issues | GPL-3.0+ / MIT | already running for many users — a great **plugin target**, not a backbone (issues live in repos; no cross-repo project view, no agent fields) |

**Decision: native.** What we need is small (one table family, FTS, events) and must be bound to
spaces, memberships, broker identities, approvals, untrusted wrapping and ERI's tools — which no
external tracker knows. Every listed tracker would add a service, a user directory to keep in
sync and a second permission model. External trackers are supported the other way round: as
**sync plugins** (§4.5), like Vikunja became an optional integration.

### 4.2 Entities (`assist/tickets/`, SQLite `TICKETS_STORE`, default `/data/tickets.sqlite`)

| Table | Fields |
|---|---|
| `tickets` | `id`, `space_id`, `project_id`, `number`, `type` (`bug\|feature\|task\|chore\|question`), `title` (≤ 200), `body` (markdown, ≤ 64 KB), `status_id`, `priority` (`none\|low\|medium\|high\|urgent`), `assignee` (user or service id), `reporter`, `reporter_external` (e.g. `github:octocat`), `labels` (via join), `parent_id`, `due`, `estimate`, `origin` (`native\|github\|…`), `trust` (`member\|guest\|external`), `version` (optimistic concurrency), `created_at`, `updated_at`, `closed_at` |
| `ticket_statuses` | per project: `id`, `name`, `category` (`backlog\|unstarted\|started\|review\|done\|cancelled`), `order`. Default workflow: Backlog → Da fare → In corso → In revisione → Fatto / Annullato |
| `ticket_labels`, `ticket_label_map` | per project; colours |
| `ticket_comments` | `id`, `ticket_id`, `author`, `author_external`, `body`, `origin`, `created_at`, `edited_at`, `remote_id` |
| `ticket_links` | `ticket_id`, `kind` (`pr\|commit\|branch\|conversation\|code_session\|artifact\|doc\|ticket`), `ref`, `relation` (for tickets: `relates\|blocks\|blocked_by\|duplicates\|parent`) |
| `ticket_events` | append-only: `seq`, `ticket_id`, `actor`, `kind` (`created\|field\|comment\|link\|status\|sync_in\|sync_out\|automation`), `diff` (field names + new values for non-secret fields), `at` — the audit trail, the event stream and the sync cursor |
| `ticket_external` | `ticket_id`, `provider`, `connection_id`, `remote_id`, `remote_key` (`owner/repo#12`), `remote_url`, `etag`, `remote_updated_at`, `synced_version`, `field_versions` (json) |
| `tickets_fts` | FTS5 over title, body, comments |

### 4.3 API (`/v1/tickets`, Bearer or dashboard proxy; always the active space)

| Method and path | |
|---|---|
| `GET /v1/tickets?project=&status=&assignee=me\|<id>&label=&type=&q=&updated_since=&cursor=` | list (cursor by `updated_at,id`) |
| `POST /v1/tickets` | `{project_id, type, title, body?, priority?, assignee?, labels?, parent_id?}` → 201 with `key` |
| `GET` · `PATCH` · `DELETE /v1/tickets/{id\|key}` | `PATCH` requires `If-Match: <version>` (409 `tickets.conflict` with the current row) |
| `POST /v1/tickets/{id}/comments` · `PATCH/DELETE …/comments/{cid}` | |
| `POST /v1/tickets/{id}/links` · `DELETE …/links/{lid}` | link PR/commit/chat/session/ticket |
| `POST /v1/tickets/{id}/transition` `{status}` | validated against the workflow |
| `GET /v1/tickets/{id}/events?after=` | event log; `GET /v1/tickets/stream` SSE per space |
| `GET/PUT /v1/projects/{id}/workflow` · `…/labels` | admins |

Errors follow the house format: `404 tickets.not_found`, `403 tickets.forbidden`,
`409 tickets.conflict`, `422 tickets.*_invalid`.

### 4.4 ERI tools and MCP

- **Built-in ERI tools** (appended to `CANONICAL`, so the tool block stays stable):
  `ticket_list`, `ticket_get`, `ticket_create`, `ticket_update`, `ticket_comment`. Writes use the
  two-step draft + `confirm_id` flow like every built-in write (hard rule 6). Ticket bodies and
  comments from `guest`/`external` authors reach the model inside `wrap_untrusted("ticket ·
  ACME-12 · github:octocat", …)` (§39); member-authored text is wrapped too when the ticket was
  synced from outside.
- **MCP for external agents** (Claude Code, Codex…): ticket tools are added to
  **eri-coding-mcp** (already the coding MCP, already behind `coding-mcp-oauth`), proxying to
  brain-assist `/v1/tickets` with the caller's own token, so authority stays in one place:
  `list_tickets`, `get_ticket`, `create_ticket`, `comment_ticket`, `claim_ticket` (assign to
  self + In corso), `link_pr`, `transition_ticket` (not to `done`/`cancelled` for service
  tokens unless the space allows it). Tokens for this are minted bound to one space (and
  optionally one project), via «Collega un agente» with a space picker.
- **Events**: `ticket.created|updated|commented|linked|transitioned|synced` in `ticket_events`,
  consumed in-process by automations (§5), notifications (§7.5) and sync (§4.5).

### 4.5 Sync plugins (bring your own tracker)

```python
class TrackerProvider(Protocol):
    key: str                                      # "github", "forgejo", "linear", "jira"
    def capabilities(self) -> Caps: ...           # webhooks?, labels?, assignees?, comments edit?
    async def pull(self, link, since, etag) -> PullResult: ...      # changed issues + comments
    async def push(self, link, change: OutboundChange) -> RemoteRef: ...
    def verify_webhook(self, link, headers, body) -> Optional[InboundEvent]: ...
    def map_user(self, link, remote_user) -> Optional[str]: ...     # → member id or None
```

**GitHub Issues (Phase 3).**

- **Credentials, now: one token per work space.** A project's `tracker` link names a forge
  connection of the **space** (`code_connections`, reused). Fine-grained PAT, selected repos:
  Contents RW + Pull requests RW (ERI Code, as §25.13), Issues RW, Metadata R (+ Webhooks RW to
  auto-create the hook). **Reuse**: when the person creating the space already has a GitHub (or
  Forgejo) token saved — an ERI Code forge connection or a GitHub connector in *Moduli
  collegati* — «Usa la connessione GitHub già salvata» **binds** that connection to the space
  (no copy of the secret; the binding is audited and can be removed); otherwise they paste a new
  token. The connection test of §25.13 also checks the Issues permission.
- **Credentials, before a public release: a GitHub App.** A GitHub App is an integration
  registered on GitHub with its own identity: it is *installed* on chosen repositories, gets
  fine-grained permissions, short-lived installation tokens (1 h, minted from the App's private
  key, so no long-lived personal token to leak) and webhooks configured once for all installed
  repos; actions appear as «second-brain[bot]». Each install creates **its own** App, because
  the App's private key and webhook secret must stay on that server. GitHub's **manifest flow**
  makes that one click: Second Brain posts a manifest (name, permissions, webhook URL) to
  github.com, the owner confirms in the browser **once** (this step cannot be automated: GitHub
  requires the logged-in owner), GitHub redirects back with a code, and Second Brain exchanges it
  for the App id, private key and webhook secret, stored encrypted like other secrets. Then the
  owner installs the App on the repos they want.
- **Inbound, webhooks.** `POST /hooks/github/{hook_id}` — the **only** new unauthenticated route:
  oauth2-proxy `--skip-auth-route=^/hooks/github/[A-Za-z0-9_-]+$`, nginx forwards that exact path
  to brain-assist, body ≤ 1 MB, rate-limited. brain-assist verifies `X-Hub-Signature-256` (HMAC
  with the hook's own secret, `hmac.compare_digest`), dedupes `X-GitHub-Delivery`, accepts only
  `issues`, `issue_comment`, `label`, `pull_request` (for links) events of the linked repo, and
  enqueues a pull of that issue (the webhook payload is a trigger, the API read is the truth).
  Without a public ingress the feature still works by polling.
- **Inbound, polling fallback.** Every `TRACKER_POLL_S` (300 s) per linked repo:
  `GET /repos/{o}/{r}/issues?state=all&since=<cursor>&per_page=100` with `If-None-Match` (a 304
  costs no rate limit), then comments `since`. Pull requests returned by that endpoint are skipped
  (they become links, not tickets).
- **Outbound.** Changes made in Second Brain to a synced ticket are pushed by a worker from
  `ticket_events` (at-least-once, idempotent by stored `remote_id`). Writes we made are recorded
  (like `task_eri_writes` in §36.9.1) so the echo webhook is recognised and ignored.
- **Conflicts.** Field-level: each mapped field (title, body, state, labels, assignees, milestone)
  keeps `field_versions`; a field changed on both sides since the last sync → **remote wins for
  remote-owned fields** (title, body, state, labels, assignees: GitHub is where outsiders work),
  the local value is kept as a comment-style event «local edit superseded», and the UI shows a
  badge. Native-only fields (priority if not mapped to a label, status within «open», links to
  code sessions, automation state) never conflict. Comments are append-only on both sides
  (edits sync, deletes become «[deleted]» locally).
- **Status mapping.** GitHub `open` ↔ categories `backlog|unstarted|started|review`; `closed`
  (`completed`) ↔ `done`; `closed` (`not_planned`) ↔ `cancelled`; the fine-grained status is
  native, optionally mirrored as a `status:*` label (setting).
- **Identity mapping.** Members link their GitHub login in their profile (verified through their
  own GitHub connector when present, else claimed + confirmed by an admin). Unknown remote users
  are `external` (`reporter_external = github:<login>`), never members; their text is untrusted.
  Outbound writes are made **as the connection's account**; text authored by someone else is
  prefixed «Alice (via Second Brain):».
- **Scope.** One repo ↔ one project (a project may link several repos; each issue lands in the
  project of its repo). Issues of an unlinked repo never enter.

**Forgejo** (same API shape, webhooks with `X-Forgejo-Signature`), **Linear** (GraphQL,
webhooks with signing secret), **Jira** (REST v3, webhooks with JWT/secret) follow the same
interface; each is a plugin file in `assist/tickets/providers/`, optional, enabled per project.

---

## 5. Automations

Automations **extend §20 schedules** rather than adding a new engine: same in-process scheduler,
same claim-before-run, same run history and notifications.

| | |
|---|---|
| Triggers | `cron` (as §20) or `event`: `ticket.created`, `ticket.labelled:<label>`, `ticket.transitioned:<status>`, `pr.merged`, `sync.inbound` — with filters (project, type, label, author trust) |
| Actions | `prompt` (ERI or an agent, as §20), `triage` (classify, label, prioritise, ask for missing info — writes only labels/comments), `work_ticket` (an ERI Code session on the project's repo) |
| Runs as | a **service** member `svc:<space>:<automation-id>` with declared capabilities (`tickets.comment`, `tickets.label`, `code.session`, `memory_write`…), created by an admin; its approvals go to the creator and the space admins |

**`work_ticket` flow** (ERI Code, reusing §25/§28 unchanged):

1. Guard: ticket in a project **with an attached primary repo** (the action is not offered otherwise), label `eri:auto` (or the owner pressed «Lavora con ERI»),
   author trust `member` (an `external`/`guest` ticket needs a member to add the label —
   that is the human approval of untrusted input), no other automation run on the project.
2. `POST /v1/code/sessions {mode: worktree (or clone), project, session_mode: task|plan,
   task: <ticket rendered with wrap_untrusted>, check}` → branch `eri/code/<ticket-key>`;
   `ticket_links += code_session`; status → In corso; comment «ERI ha iniziato».
3. Budget: `max_runtime_s`, `max_llm_calls`, local models unless the space allows paid ones.
4. Finish: `pr` → **phone approval** (unchanged §25.13) → draft PR whose body says `Refs ACME-12`;
   `ticket_links += pr`; status → In revisione; on GitHub-synced projects the issue gets the PR
   link through sync.
5. A merged PR (webhook/poll) moves the ticket to Fatto if the space enables it.

**External Claude Code** (the owner's own agent) does the same through the ticket MCP tools
(§4.4) with a space-bound token: `list_tickets(label: eri:auto)` → `claim_ticket` → work locally →
`link_pr`. A Claude Code routine on a schedule is just another client of the same tools.

**Guardrails**: never `direct` mode or host access (§27) for automations; never `publish`;
never trusted write tools without approval; one concurrent run per project and
`AUTOMATIONS_MAX_PER_SPACE`; a kill switch per space; untrusted ticket text wrapped; the loop
guard and budgets of §23/§25.7; every run, its approvals and links in `ticket_events` and the
space audit.

---

## 6. Collaboration

### 6.1 Guests on the same server (Phase 4)

0. **Members first (Phase 1, no invite flow needed).** A person who already has an account on
   the server is added directly: `POST /v1/spaces/{id}/members {user_id, role, project_scope,
   projects[]}` (e.g. the partner invited to two work projects with full rights in them). They
   get a notification and the space appears in their switcher.
1. A space admin invites an external person by e-mail: `POST /v1/spaces/{id}/invites {email,
   projects[], limits: {eri, models, turns_per_day}, expires_at}` → a single-use, expiring invite
   (hash stored); the limits become the membership's `limits`.
2. Accepting: the guest signs in through **Pocket ID** (the install's IdP). The operator either
   creates the Pocket ID user (one-time sign-up link) or enables self sign-up restricted to
   invited e-mails; the guest is placed in the Pocket ID group `SB_GUEST_GROUP` (default
   `second-brain-guests`). oauth2-proxy already forwards `X-Forwarded-Groups`; nginx passes it on
   port 8770 only (the same rule as the e-mail header).
3. mem0-api creates the registry row on first login: `kind human`, `account_type guest`, no
   personal space features (§3.4), membership `guest` + project rows.
4. Revocation: remove membership (immediate, 60 s cache) and/or remove from the Pocket ID group;
   guest tokens are bound to the space and expire (`expires_at`).
5. Apps: a guest can pair the Android apps like anyone (`/v1/me` says `account_type: guest`;
   the apps hide personal sections).

### 6.2 Federation (Phase 5)

**Protocol choice.**

| Option | For | Against |
|---|---|---|
| A2A (Agent2Agent) | emerging standard for agent ↔ agent tasks; agent cards | covers agent tasks, not data sync of projects/tickets; still evolving |
| MCP over mutual auth | we already speak MCP everywhere; tools are a natural query surface | MCP has no notion of federation identity or replication |
| **Signed broker tokens (our JWS) over HTTPS + MCP for queries** | reuses §32 (Ed25519, JWKS, `aud`, short `exp`, replay guard) end to end; one verifier library already exists (`brain_core.broker`) | ours, documented by us |

**Decision**: a small federation API in brain-assist (`/v1/fed/*`) authenticated by **server
JWS** (`typ: sb-fed+jwt`, `iss = srv_…`, `sub = user@srv`, `aud = peer`, `spc`, `scope`,
`exp ≤ 120 s`, `jti`) signed with the server's broker key, plus MCP for agent-to-agent queries
(the peer's ERI calls our project's ticket/graph/journal tools with that identity). An A2A
agent card can be published later as an adapter.

- **Link setup**: owner of space A creates an invite (peer URL + public-key fingerprint + one-time
  code); the peer's owner accepts; both store the other's JWKS URL and pin the key fingerprint.
- **Shared project scope**: a project (never a whole space) is shared with named remote users.
  The **home server** (where the project lives) is authoritative; peers keep a replica of
  tickets, comments, docs and decisions (event log replication, per-object versions; no memories,
  no chats, no code by default — repos are shared through the forge itself).
- **Agent-to-agent**: a remote ERI asks «what is the status of ACME-12?» → our MCP answers with
  the remote user's project role; the answer is wrapped untrusted on the receiving side.
- **Trust & revocation**: links are per space; revoking deletes the peer keys and stops sync at
  once; already replicated data on the peer cannot be recalled (the UI says so before sharing);
  key rotation = new `kid` announced over the link.

---

## 7. UX

### 7.1 Space switcher

> **Superseded (2026-10-29, [ADR 0008](../adr/0008-the-project-is-the-unit.md)):** the space is a
> property of the project, not a mode of the client. The switchers and the remembered active space are
> replaced by the «Modalità Lavoro» lens (SPEC §131); the server derives the space from the project
> (SPEC §128). The text below is the original design.

- **Where**: top of the side panel in the dashboard and ERI Chat («Personale ▾»), the Second
  Brain app's header. Shown only when the person has ≥ 2 spaces: single-space users see nothing
  new.
- **Start with one work space.** The first «Crea spazio di lavoro» creates **«Lavoro»** (name
  editable), meant to hold all of a person's work as projects. More work spaces (one per company
  or client, e.g. when a client needs guests of their own) are an advanced option in *Spazi*;
  the model supports any number, the UX never pushes it.
- **Signal**: each space has a colour; the active colour tints the header/accent and the composer
  placeholder says «Lavoro · Acme Care» so the active world is never ambiguous.
- **Persistence**: per device and per profile (`core:network` `SpaceStore`), sent as
  `X-Brain-Space`; deep links switch with a toast («Passato a Lavoro»).
- **ERI Task / ERI Note** stay personal in Phases 1–3 (CalDAV and Nextcloud Notes are personal
  stores). ERI Task gains a read-only «Lavoro: assegnati a me» list in Phase 2 when the person
  enables it.

### 7.2 Project page (web + ERI Chat)

Header (name, key, status, attachment badges: GitHub/Forgejo, local folder, graph, tracker,
folder, calendar), tabs:
**Panoramica** (open tickets by status, last sessions, last decisions, next meetings, running
automations), **Ticket** (list / board / «assegnati a me» / triage inbox for untrusted inbound),
**Chat** (the project folder), **Codice** (only when a repo is attached: ERI Code sessions;
«Nuova sessione» pre-filled; graph), **Documenti e decisioni** (and attached folders),
**Automazioni**, **Membri** (admins), **Collegamenti** (attach/detach repos, tracker, folders,
calendar from the space's tools). Creating a project asks only for a name; everything else is
«Aggiungi…» later.

### 7.3 ERI Chat folders ↔ projects

In a work space «Progetti» lists the space's projects; opening one shows its chat folder; the
breadcrumb reads «Lavoro › Acme Care». **Every work chat lives in a project**: «+ Nuova chat» in
a work space asks for the project (last used pre-selected); a chat without a project is possible
from a small «Senza progetto» link but not encouraged. Project chats also appear in the space's
**Recenti** list (the side panel's main list), each with a project label chip, so the newest
work is one tap away without opening the project. With ≥ 2 spaces a «Tutti gli spazi» filter in
Recenti lists the person's chats of every space with «Lavoro › Acme Care» labels (UI only: this
never puts work content into a personal ERI turn). A personal chat folder can be linked to a project (§2.8
M4) or moved to a work space (§3.7). Starting a chat inside a project binds `project_id`, so
tools, memory and tickets default to that project.

### 7.4 Ticket views

List with filters and saved views, board by status category, ticket detail with timeline
(comments + events + links + sync badges), «Lavora con ERI» button (starts `work_ticket`, asks
for approval when needed), quick create from chat («crea un ticket per questo bug»).

### 7.5 Notifications per space

`notifications.space_id`; the push carries `space`; the inbox filters by active space with an
«all spaces» toggle; per-space mute and quiet hours (`notify/prefs` gets a `spaces` map); work
notifications never on WhatsApp unless enabled per space.

---

## 8. Security and privacy threats

| Threat | Mitigation |
|---|---|
| **Leakage across spaces** through retrieval, prefetch, persona, skills, MCP, connectors, end-of-conversation memory | one constructor (`space_principal`) builds every work turn from the work scope only; tests per channel of leakage with a canary fact in Personal and in Work (both directions); work scopes never in `merge_scopes`; `@me` tokens never include work scopes |
| Header spoofing (`X-Brain-Space`) | selector only, intersected with memberships; bound tokens; 404 on non-membership |
| Wrong repository written (mirror instead of primary) | pushes, PRs and issue sync only on the `primary` attachment; mirrors are never write targets |
| Prompt injection from tickets/issues/comments | `wrap_untrusted` on every external/guest text; triage writes only labels/comments; `work_ticket` only after a member's label; code runs sandboxed with egress limits (§25.9); push/PR behind phone approval |
| Webhook forgery / replay | per-hook secret, HMAC, delivery-id dedupe, repo check, payload = trigger only (API re-read) |
| Sync loops / echo storms | write log + `synced_version`; per-repo rate limits |
| Guest escalation | account type `guest` cannot hold connectors, ERI Code, Studio, paid models; project-filtered reads tested; invites single-use; role changes audited |
| Service-principal abuse | capabilities declared and checked; never approves; re-checked at run time; kill switch |
| Admin overreach | `admin_read_all` explicit, visible to members, every read audited and visible to space owners; off on multi-tenant installs (then 404 + break-glass) |
| Federation spoofing | pinned key fingerprints, `aud` bound, short `exp`, `jti` replay guard, per-link scope, revocation |
| Credential exposure in work spaces | space connectors encrypted like today; secrets write-only; broker sends only declared ∩ granted connectors; personal connectors never flow unless bound by the person |
| Data left behind on revocation | stated in UI; guests' tokens expire; federated replicas documented as copies |

---

## 9. Phased plan

| Phase | Outcome | Behaviour change for single-space users |
|---|---|---|
| **1** | spaces + memberships + first-class projects + migration + switcher + move-to-space | none (flag off until clients ship; then nothing visible until a second space exists) |
| **2** | native tickets, project hub (page, links, decisions), ticket tools for ERI, ticket MCP in eri-coding-mcp, «assegnati a me» | ticket tools appended to the tool block (one cold prefill once) |
| **3** | GitHub Issues sync (webhook + polling), Forgejo plugin, automations (`triage`, `work_ticket`), event triggers | none unless configured |
| **4** | guests: invites, Pocket ID group, guest profile, quotas | none |
| **5** | federation links, shared projects, agent-to-agent queries | none |

### 9.1 Phase 1 PRs, in order

Each PR is small, has offline tests (hard rule 7) including a **second-person** refusal test, and
updates SPEC with a new non-colliding section when it changes the contract (next free number at
writing: §46).

| # | PR | Files touched | Tests | Rollout / rollback | Acceptance |
|---|---|---|---|---|---|
| 1 | `feat(core): spaces schema and pure rules` | `packages/brain_core/db/migrations/0006_spaces.sql`, `brain_core/scopes/spaces.py` (role → capabilities, `space_scopes`, `can`), `scopes/ownership.py` (`KIND_WORK`, work agent scopes), `resolver.py` (`merge_scopes` skips `work`); `brain_settings` keys `spaces.admin_read_all` (default from the registry: on with one human admin) | `test_spaces.py`, `test_migrate.py` (idempotent, additive only), `test_scopes.py` (work never merged) | migration is additive; old images unaffected | personal backfill idempotent; `merge_scopes` output unchanged on a fixture of today's registry |
| 2 | `feat(mem0-api): spaces, members and project membership API` | `mem0-api/spaces.py` (router: spaces, members with `role`/`project_scope`, project members), `server.py` (`_ensure_spaces_tables`, `registry()` adds spaces/memberships, `/v1/me` adds `spaces[]`, `default_space`), `memory_access.py` (work scopes listed for members), admin view + `admin_read_all` setting with `admin.read` audit | `tests/test_spaces_api.py`: create «Lavoro», add an existing account to two projects only (sees those, 404 on the third), roles, 404 for non-members, admin with `admin_read_all` off sees metadata only and with it on reads read-only with an audit row | `SPACES_ENABLED=0` default; rollback = previous image | `/v1/me` unchanged except additive fields |
| 3 | `feat(core,mem0-api,rag): active space resolution` | `brain_core/auth/headers.py` (`X-Brain-Space`), `actor.py` (`Actor.space`), `mem0-api/server.py` (memories, journal, search, sessions use the space's readable/writable), `mcp_tokens.space_id`, `eri-rag-api` filter, `agentmemory-gateway` namespaces | canary tests both directions; bound tokens; guest project filter (unit only) | flag; header ignored when off | no request without the header changes result (golden tests) |
| 4 | `feat(mem0-api): first-class projects` | `brain_projects`, links (all optional), `/v1/spaces/{id}/projects`, `/v1/projects/*` dual-write + backfill script `scripts/migrate-projects-to-spaces.py` (dry-run default) | `tests/test_projects_spaces.py`: a project with **no** attachment is valid; links CRUD; selected-scope members | dual-write; old table intact | the 14 legacy projects visible in Personal with their links; journal by slug unchanged |
| 5 | `feat(mem0-api,brain-assist): repos as attachments, primary and mirror` | link `role`/`mirror_of`; `assist/code/forges.py` (read-only inventory: GitHub `/user/repos`, Forgejo `/repos/search` + `mirror`/`original_url` + `push_mirrors`, head SHA compare), `GET /v1/spaces/{id}/repo-inventory` (proposal list), confirm endpoint; registry `github_url` filled from a mirror's `original_url` on confirm | fixtures: pull mirror, push mirror, same-name same-SHA, same-name different SHA, Forgejo-only; nothing written before confirmation; tokens never in responses | read-only until confirmed | the reference install's proposal matches the table in PR #226's description |
| 6 | `feat(brain-assist): space principal and turn assembly` | `assist/auth.py` (`Principal.space`, `space_principal`), `orchestrator.py` (`start_turn`), `prompt.py` (work persona line; skills block by **scope** `personal`/`work`/`everywhere`), `skills/` (`skill_state.scope`, `skills_default_scope` setting, API + Studio field), `authz.py`, `mcp_client/registry.py` (servers by space), `memory_end.py`, broker claims `spc`/`srl` | `tests/test_spaces_turns.py`: personal prompt **byte-identical** to before; canary leakage tests; tool refusal outside the space profile; memory written to the work scope; a `personal`-scope skill absent in work, a `work`-scope skill absent in Personal | flag; additive claims | measured cold/warm prefill on switch recorded in the PR |
| 7 | `feat(brain-assist): space_id in stores` | history migration 10 (`space_id`, `brain_project_id`, `visibility private\|project`), `agents/store.py`, `mcp_client/store.py`, `schedules/store.py`, `code/service.py` (+ `code_connections.space_id`, «use the saved connection» binding), `approvals.py`, `bgtasks.py`, `artifacts/`, `inbox.py` | per-store: list filtered by space, second person 404, NULL = personal; a work chat created without a project is flagged | nullable columns; old image ignores them | existing rows all appear in Personal |
| 8 | `feat(brain-assist): code world joins projects` | `code/routes.py` (catalog rows get `project_id`; ERI Code only on the **primary** repo; access by space role instead of `CODE_OWNERS` **only for work spaces**), `code/memory.py` (journal by project space), `eri-coding-mcp/server.py` (`_require_owner` → project membership via token space) | catalog mapping by slug/remote; mirror never a push target; non-member refused; owner path unchanged | personal path untouched | ERI Code in Personal behaves exactly as today |
| 9 | `feat(dashboard,android): space switcher` | `mem0-dashboard/js/spaces.js`, `js/api.js` (header), `js/tabs/chat.js`, `js/chat/*` (new work chat asks for the project; Recenti with project chip and «Tutti gli spazi» filter), *Sistema → Spazi* (admin setting), `locales/en.json`+`it.json`; Android `core/network/.../SpaceStore.kt`, interceptor, `app-chat` side panel, `androidApp` header | dashboard node tests; Android unit tests (store, header, deep link switch) | hidden with one space | switcher appears only with ≥ 2 spaces |
| 10 | `feat: move a project to a space` | `mem0-api/spaces.py` (`import` with dry-run), brain-assist history/code re-key, agentmemory move, UI «Sposta in…» | dry-run counts; reverse move restores ids; audit on both sides; approval required | reversible by design | the owner moves a project into «Lavoro» and back with identical data |

**Phase 1 rollout order**: PR1 → PR2 → PR3 → PR4 → PR5 deploy mem0-api (flag off) → PR6–PR8
deploy brain-assist (flag off) → PR9 clients → flip `SPACES_ENABLED=1` on mem0-api then
brain-assist → create «Lavoro» → confirm the repo inventory → PR10 move the work projects.
**Rollback** at any point: flag off (work spaces invisible, data kept), or previous images
(schema is additive).

**Phase 1 done when**: (1) a person with only Personal sees no difference (golden prompt and API
tests, plus a week of use); (2) in «Lavoro» ERI cannot retrieve a canary personal fact and in
Personal cannot retrieve a canary work fact, through chat, tools, MCP, prefetch and memory;
(3) another person who is not a member gets 404 on every space URL, and a member invited to two
projects sees exactly those two; (4) the server admin's access follows `admin_read_all`, with an
audit row per read when on; (5) every work project has its repos attached with the confirmed
primary/mirror roles; (6) a project with its chats, ERI Code sessions and journal has been moved
into «Lavoro» and back.

### 9.2 Phases 2–5 (PR outlines)

- **Phase 2** (detailed, and amended, in [work-phase2.md](work-phase2.md) / ADR 0003: tickets in
  mem0-api Postgres, GitHub Issues sync moved into Phase 2): `tickets` store + API (§4.2–4.3) → ERI ticket tools → project page (web) → ERI
  Chat project page (Android) → ticket MCP tools in eri-coding-mcp → decisions list →
  «assegnati a me» in ERI Task (opt-in) → `work_in_brief` setting for the morning brief (opt-in, per person).
- **Phase 3**: `TrackerProvider` + GitHub polling → webhook route (oauth2-proxy skip route,
  nginx, HMAC) → outbound sync + conflicts → Forgejo provider → automations: event triggers,
  `triage`, `work_ticket`.
- **Phase 4**: account type guest + Pocket ID group mapping → invites with per-invite limits
  (ERI on/off, models, turns per day, expiry) → guest profile and project filters → guest UI.
- **Phase 5**: server identity + link handshake → shared project replication → agent-to-agent
  MCP → revocation and key rotation.

---

## 10. Owner decisions and remaining questions

### 10.1 Decided by the owner (2026-10-14)

| # | Topic | Decision | Where |
|---|---|---|---|
| 1 | Work info in the personal morning brief | per-person setting, **off by default** | §3.5 |
| 2 | Skills across spaces | every skill has a scope `personal` / `work` / `everywhere`; built-ins `everywhere`; each person picks the default for their own skills | §3.5 |
| 3 | Work chats | every work chat lives in a project (a chat without a project is possible, not encouraged); project chats also in Recenti with a project label | §2.5, §7.3 |
| 4 | GitHub access | one token per work space now, reusing a saved connection when there is one; a GitHub App (manifest flow, one browser step) before a public release | §4.5 |
| 5 | People | **members** (existing accounts, whole space or selected projects, full rights there) vs **guests** (restricted Pocket ID accounts, limits per invite) | §1, §3.1, §3.4, §6.1 |
| 6 | Server admin | install-wide `admin_read_all`, default on for a single-owner install, every read audited; can be turned off for multi-tenant installs | §3.3 |
| 7 | How many work spaces | one «Lavoro» with all work as projects; more spaces optional (per company/client) | §7.1 |
| 8 | Repos on GitHub and Forgejo | attachments are `primary` or `mirror`; GitHub wins when a repo is on both; Forgejo-only repos are primary; mirrors auto-detected, owner confirms | §2.4, §2.8 M3b |
| 9 | Chat visibility in a project | shared by default with everyone in the project, who can read, continue and act in them; private chats remain possible | §2.5, §3.1 |
| 10 | Stale Forgejo copy of a GitHub repo | becomes a continuously updated **pull mirror** of GitHub (`role: mirror`); the inventory proposes the same for any similar case | §2.4 |
| 11 | Moving a project into a work space | its tagged memories, journal entries, labels and agent-memory sessions move too and are re-linked to the project (preview first) | §3.7 |

### 10.2 Still open

None blocking Phase 1. New questions found during implementation are added here by the PR
that finds them.

Found by Phase 1 PR 1 (decided in the PR, open to the owner's review):

- **`brain_spaces.scope_id` is `ON DELETE CASCADE`** (the sketch in §2.3 had no action):
  deleting a person must keep succeeding for old images; a work space with projects is still
  protected by `brain_projects.space_id` (no cascade).
- **«Single-owner install»** for the `admin_read_all` default = exactly one active
  administrator and it is a person (`is_primary` not required); decided once by the migration
  and stored, so adding a second administrator later does not flip it silently.
- **`migrate.py` on an install created before the depersonalisation** needs `--allow-checksum-drift`: the recorded
  `0001_baseline` predates the depersonalisation of its comments. Nothing runs `migrate.py` at
  container start yet, so 0006 reaches production either by hand or through PR 2's
  `_ensure_spaces_tables` mirror.

Found by Phase 1 PR 2:

- **Server admin who is not a member** may add only *themselves*, as `member` (audited
  `member.add.admin_self`); everything else needs a space role.
- **Roles `guest` and `service`** are refused by the members API until Phases 4 and 3
  (the schema and rules already know them).
- **Deleting a work space** needs its owner and no projects; the memberships go, the scope
  rows are **deactivated** (data kept), like a deactivated person.
- **Notifying space owners of an `admin_read_all` change** is, for now, an audit row in every
  work space (members see it); the push arrives with the clients (PR 9). The *Sistema → Spazi*
  page is PR 9 (dashboard), as listed in §9.1; PR 2 ships its API.
- **agentmemory**: work agent scopes are no longer listed by `agent-namespaces`, but the
  wildcard of administrators / `all` credentials still forwards unchanged — PR 3 binds the
  gateway to spaces.

Found by Phase 1 PR 3:

- **Service credentials** (the service token, an `all` MCP token named in
  `BRAIN_SERVICE_TOKEN_NAMES`) may select a work space without being members: it only narrows
  them. Every other credential — including the administrator and legacy `all` tokens — needs
  membership, and outside its space never reaches a work scope (`Actor.deny`).
- **Inside a work space the administrator is a member, not an admin** (`is_admin` false for
  that request); admin routes are reached without `X-Brain-Space`.
- **Project-scoped members** (`selected`) are fail-closed on data routes until reads filtered by
  project land (the pure rule exists, `spaces.project_visible`).
- **agentmemory wildcard**: while work spaces exist, an administrator / `all` credential without
  a namespace keeps the filterable lists (work namespaces removed) and loses the unfilterable
  endpoints (search without a namespace, graph, export): it must pick a namespace.

Found by Phase 1 PR 4:

- **Legacy reads stay on the old table** until it is dropped (Phase 3), against §2.3's «reads the
  new one»: only `projects` holds `language` and every row an older image may have written. Both
  directions write both tables, so the new table is complete for the new API; the copy script is
  idempotent and reconciles after a rollback.
- **A project of the primary user's personal space** owns its legacy row (created, renamed,
  deleted with it) and its slug cannot change while the coding journal keys on it
  (`project.slug_locked`).
- **Repo roles are left empty by the copy**: the primary/mirror proposal and the owner's
  confirmation are PR 5.
- **Project-scoped members**: memory list/search/get, journal, sessions and document search are
  filtered by project; `/v1/ask`, fact keys, the graph and the other routes stay closed for them
  until they get the same filter.

Found by Phase 1 PR 5:

- **The inventory runs in brain-assist** (it holds the forge tokens) and applies through mem0-api
  **as the person** (`/v1/internal/spaces/…?as_user=`, service credential): one set of project
  rules, no forge token ever leaves brain-assist.
- **Confirmation = row ids**: each row carries the exact link changes and an id hashed from them;
  confirming recomputes the report and refuses rows that changed (`stale`). No bulk «apply all».
- **A diverged Forgejo copy is still proposed as `mirror`** with the note to turn it into a pull
  mirror (decision 10): converting it is a Forgejo setting the owner changes, not something the
  inventory does.
- **Work-space forge connections** (`code_connections.space_id`) arrive with PR 7; until then the
  inventory uses the person's own connections, for any space they belong to.

Found by Phase 1 PR 6:

- **A work turn runs AS the work scope** (`space_principal` = `shared_principal`'s pattern):
  conversations, end-of-conversation memory, MCP servers and agents follow the work scope's
  ownership with no per-store code; PR 7 adds the explicit `space_id` columns, project binding and
  `private`/`project` visibility on top.
- **Tools that run later or elsewhere are off in work spaces for now** (background tasks, deep
  research, follow-ups, notifications): their stores and pushes learn the space in PR 7.
- **Agents in a work space**: only the space's own; a person's agents and the installed presets
  (Chef, Finance, Health) never run there.
- **Selected-project members cannot chat in a work space yet** (403): chats are not bound to
  projects until PR 7, so they would read every project's conversations.
- **A service credential cannot select a work space in brain-assist** (no person to be a member);
  mem0-api still lets it narrow (§50).

Found by Phase 1 PR 7 (decided in the PR, open to the owner's review):

- **The owner of a work row stays the work scope** (PR 6); the person is a column of its own
  (`author`, `created_by`, `run_as`, `requested_by`), not the owner as §2.5 sketched. The §16.6
  sharing logic, purge and the move of PR 10 then work on one owner per space, and a member who
  leaves does not orphan rows.
- **A chat started by a turn is `private`** (it has no project to be shared with) and is flagged
  `needs_project`; project chats are created in the project first. Refiling a private chat into a
  project keeps it private (sharing it is an explicit change); a `project` chat taken out of every
  project is visible to the whole space (not to project-scoped members).
- **Project-scoped members chat inside their projects but without the space-wide memory**
  (`ask_brain`, `remember`, `journal_note`, prefetch), MCP tools and agents: none of them is
  filtered by project yet. Their chats and every private work chat feed no end-of-conversation
  memory (a private chat's facts would become the space's; a project tag on episodes comes later).
- **Approvals of a work request** go to, and are decided by, the member who asked — also from
  their personal profile, where the phone gets the push (`?all_spaces=true` lists them). Owners and
  admins deciding for others (§3.2) waits for service principals (Phase 3).
- **Work tool calls use the space's connectors** (`caller.acting_user` = the work scope): PR 6
  still sent the person's own credentials to a space's tool servers.
- **MCP slugs stay unique install-wide** (§2.5 says per space): the slug names the tools
  (`mcp__<slug>__…`); per-space uniqueness would need a table rebuild for no gain now.
- **Managing a space's MCP servers** needs both a space owner/admin role and the install's
  `MCP_OWNERS` (who may connect external servers at all).
- **«Use the saved connection»** is a link row (`linked_from`), never a copy of the token; it
  goes with the person's connection, and is audited in the space through a new internal mem0-api
  route. The repo inventory of a work space uses only the space's connections (PR 5 used the
  person's own for any space).
- **Notifications of a work space never go to WhatsApp** (§7.5 «unless enabled per space»: the
  per-space switch arrives with the clients).


Found by Phase 1 PR 8 (decided in the PR, open to the owner's review):

- **The member's «code» permission is a flag on the membership** (`limits.code`, set by an owner/admin
  through the members API): no schema change. Owners and admins have ERI Code by role; a
  project-scoped member only in their projects. The switch in *Sistema → Spazi* / «Membri» is PR 9.
- **ERI Code in a work space is `worktree` or `clone` only**: no `direct` (in-place edits of a host
  folder) and no `new` (a repository outside every project). A work session never gets the host tools
  of §27, whatever `CODE_HOST_PROJECTS` says, and its graph tools read only its own repository's graph.
- **Primary until the inventory decides**: a project with a single repo link that the inventory has
  not classified yet counts as primary; two or more unclassified links, or mirrors only, give no
  codebase until the owner confirms the roles (§52). A local folder whose only remote is the mirror
  is not the project's (the session clones the primary).
- **The catalog's `project_id` is added in work spaces only**: the personal catalog stays byte-identical
  (golden). Personal projects get it when they can be moved (PR 10).
- **Approvals and pushes go to the driver** — the member who sent the latest message, resume or plan
  review — not to the author: whoever is driving the agent is who must approve what it asks. Paid-model
  spend is counted to the author.
- **A work session's conversation lives in its project's chat folder**, created with the project's name
  when the project has none yet (PR 7 left folder creation to the clients).
- **No personal sources in a work session's context**: the legacy project doc and the agentmemory
  lessons are the owner's; the journal is the space's, keyed by the project's slug. A private session
  writes no journal entry.
- **eri-coding-mcp stays owner-only** in this PR (§9.1 listed `_require_owner` → project membership):
  it needs space-bound MCP tokens on that server, which arrive with the ticket MCP tools (Phase 2).
  ERI Code itself reaches the graph through code-runner, locked to the session's repository.
- **Turning the flag off** stops the watchers of work sessions without aborting them; their rows rest
  until the flag is on again.

Found by Phase 1 PR 9 (decided in the PR, open to the owner's review):

- **The dashboard in a work space shows only the space-aware sections** (Chat, Cerca, Memorie,
  Documenti, Diario, Sessioni) plus Sistema; the others read personal data and are hidden instead of
  answering 403. Sistema stays personal (no `X-Brain-Space`), so an administrator keeps the admin pages
  while a work space is active. The dock and the voice chat follow the active space.
- **The dashboard's active archive in a work space is the space's scope** (`scope_id`, now in
  `GET /v1/spaces`): the person chips disappear there.
- **The apps reach the spaces API through brain-assist** (`/v1/app/spaces*`, SPEC §56.4) with **their own
  token** forwarded to mem0-api — not the service token with `as_user`: mem0-api applies its rules to
  the very credential the person holds, and brain-assist decides nothing.
- **Invite picker**: `GET /v1/spaces/{id}/candidates` lists the install's active people with a full
  account to the space's owners and admins (names only). On an install hosting unrelated tenants this
  reveals who has an account; the alternative (typing a user id) is kept in the apps' fallback.
- **«Work in the morning brief» is stored now and read later**: there is no work content for the brief
  until Phase 2 (tickets, work meetings); the switch exists so the owner's opt-in is in place. `/v1/agenda`
  always acts for the person, even with a work space active.
- **Guests are not offered** in *Spazi*: the server refuses the role until Phase 4; the page says so.
- **No «Tutti gli spazi» filter in Recenti yet** (§7.3): the history has no cross-space listing; it comes
  with a backend route (all spaces of the person, labels only), after PR 10.
- **The *Spazi* section exists only with the flag on**: with it off the administrator sets
  `admin_read_all` through the API (§49.1) if needed before the flip; the default is already right for a
  single-owner install.
- **A personal chat or session never shows the work chips**: they are drawn from fields only work rows
  carry (`space_id`), so the personal golden JSON (§54.9, §55.8) and the personal UI are unchanged.

- **The push to space owners on an `admin_read_all` change** (PR 2 left it to PR 9) is still the audit row
  every member sees in the space: mem0-api has no path to brain-assist's pushes, and adding one is a
  separate change (an internal route in brain-assist, called by mem0-api with the service token).

Found by Phase 1 PR 10 (decided in the PR, open to the owner's review):

- **One route, in brain-assist** (`POST /v1/spaces/{id}/projects/{pid}/move`), which drives mem0-api's
  internal phases as the person. mem0-api has no public move route: on its own it could move only half a
  project (its memories without its chats).
- **The confirmation is the preview**: the commit must carry the dry run's `plan_id`, and anything counted
  that changed meanwhile asks for a new preview. No phone approval, against §3.2's list: the move is a
  deliberate, reversible operation of an owner/admin of both spaces, made from the dashboard.
- **«Labels» are memories that carry the slug among their `tags`** without the `project` key; they move with
  the project (owner decision 11). Only `payload.user_id` changes on a moved memory: text, vector, hash, tags
  and the project key stay, so the same slug re-links it in the target.
- **What is not the space's stays**: memories of a household group or of an agent scope tagged with the
  project are counted as «left behind», never moved.
- **Personal chats arrive private** in a work space (their author only) unless «share the chats» is ticked:
  they were written for one person.
- **Fail-closed instead of «private to their author»**: a chat, ERI Code session or schedule whose author
  would not be a member of the target refuses the move (`move.blocked`). Leaving it behind would strand it in
  a space its project left; carrying it would put a colleague's chat in someone's personal space.
- **Only closed ERI Code sessions move**: code-runner keeps the space a session was started in (host tools,
  graph lock), so an open one blocks the move until it is finished. Personal sessions, which have no project
  id (PR 8), are recognised by the project's slug, code paths, graph and repository names.
- **agentmemory sessions are counted, never moved**: agentmemory has no way to change a session's namespace,
  and a work session never reads the owner's lessons (PR 8). Background tasks, notifications and RAG documents
  do not move either (logs; documents belong to their connector).
- **Schedules move with their stored principal rebuilt** for the new space; active follow-ups, running turns,
  pending approvals and a memory being distilled block the move; open memory episodes of moved chats are
  closed (nothing of them is distilled afterwards, in either space).
- **The legacy registry row stays** (older images read it) and the project keeps its `legacy_slug` (the way
  back), but while it is outside the primary user's personal space its edits no longer write that row.
- **Project members of a work source are removed** (the project leaves the space) and restored if the project
  comes back while they are still project-scoped members there.
- **A personal chat folder must be linked to its project first** (§2.8 M4; a «Progetto» field in the folder's
  form): on an existing install no folder may be linked yet, so a move carries memories, journal and sessions
  but no chat until the owner links the folders.
- **Android: web only.** The app's Spazi page lists no personal projects; a move is a rare operation, done
  from the dashboard.
