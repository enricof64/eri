# Second Brain Work, Phase 2 — tickets, sync, project hub, agents

- Status: **proposed** (2026-10-15). Implementation starts with Phase 2 PR 1 (ticket schema and
  CRUD API in mem0-api, §12).
- Decision record: [ADR 0003](../adr/0003-work-tickets-in-postgres-and-sync.md), which amends
  [ADR 0002](../adr/0002-spaces-and-native-ticketing.md) decision 3 (where tickets live) and the
  phase of GitHub sync.
- Builds on: [Spaces and Second Brain Work](spaces-and-work.md) (Phase 1, merged: SPEC §46,
  §49–§57) — especially §4 (ticketing sketch), §3.1 (roles matrix), §3.2 (approvals), §10.2 (what
  each Phase 1 PR found). Where this document and the Phase 1 sketch disagree, this document wins
  and says why.
- Examples use a fictional project, «Acme Care» (key `ACME`).

---

## Riepilogo in italiano

**Cosa porta la Fase 2.** Ogni progetto di uno spazio di lavoro ha i suoi **ticket nativi**
(bug, funzionalità, attività, domande), una **pagina di progetto** che mette insieme repo, chat,
sessioni ERI Code, ticket, decisioni, documenti e memoria del progetto, e gli **strumenti MCP**
con cui Claude Code, ERI Code o un'altra automazione possono leggere, smistare e lavorare i
ticket — con le **approvazioni** dal telefono che esistono già per ciò che conta.

- **Dove vivono i ticket**: in Postgres, accanto a spazi, membri e progetti (mem0-api,
  migrazione `0007_tickets`). La Fase 1 li aveva messi in SQLite dentro brain-assist; spostarli
  accanto ai progetti dà vincoli di integrità veri, una sola autorità sui permessi e uno
  spostamento di progetto che li porta con sé senza codice in più (ADR 0003).
- **GitHub Issues in sincronia bidirezionale, già in questa fase**. Il motore gira in
  brain-assist (dove stanno i token GitHub dello spazio) e scrive i ticket tramite mem0-api.
  **Polling di default** (funziona dietro Cloudflare/Caddy senza aprire nulla; le richieste
  condizionali con ETag non consumano il limite di GitHub), **webhook facoltativi** per avere
  gli aggiornamenti in pochi secondi. Regole dei conflitti campo per campo, nessun eco, una
  tabella di corrispondenza ticket ↔ issue, scrittura solo sul repo **primario**, mai sullo
  specchio. Forgejo, Linear e Jira arrivano poi come **plugin** della stessa interfaccia.
- **Token**: per ora un token GitHub per spazio, riusando una connessione già salvata; prima
  dell'uscita pubblica una **GitHub App** (il disegno la prevede già: il motore riceve una
  «credenziale», non sa se è un token personale o di un'App).
- **Agenti via MCP**: i token MCP legati a uno spazio (e ora anche a un progetto) aprono gli
  strumenti dei ticket in eri-coding-mcp; la porta d'ingresso per le scritture degli agenti
  è brain-assist, che applica una **politica per spazio** (consentito / con approvazione /
  vietato) configurabile dalla UI. Chiudere un ticket, modificare quello di un altro,
  assegnare a un altro, o scrivere fuori dal server (su GitHub) a nome dello spazio chiedono
  l'approvazione della persona a cui appartiene il token. Anche `_require_owner` di
  eri-coding-mcp diventa «membro del progetto con permesso codice».
- **Brief del mattino**: i ticket di lavoro entrano nel brief **solo** se la persona l'ha
  chiesto (`work_in_brief`, spento di default), come righe di conteggio e titoli, mai scritte
  nella memoria personale.
- **Tutto configurabile dalla UI**, per persona e per spazio; tutto facoltativo: un progetto
  senza tracker esterno ha comunque i suoi ticket nativi.

---

## Contents

1. [What changes from the Phase 1 sketch](#1-what-changes-from-the-phase-1-sketch)
2. [Ticket model](#2-ticket-model)
3. [Storage](#3-storage)
4. [API](#4-api)
5. [Permissions](#5-permissions)
6. [Sync engine](#6-sync-engine)
7. [Provider plugin interface](#7-provider-plugin-interface)
8. [Agents: ERI tools, MCP, approvals](#8-agents-eri-tools-mcp-approvals)
9. [Project hub (web and Android)](#9-project-hub-web-and-android)
10. [Morning brief and ERI Task](#10-morning-brief-and-eri-task)
11. [Security and privacy](#11-security-and-privacy)
12. [PR breakdown](#12-pr-breakdown)
13. [Decisions to review and open questions](#13-decisions-to-review-and-open-questions)

---

## 1. What changes from the Phase 1 sketch

| Topic | Phase 1 sketch (spaces-and-work §4, §9.2) | Phase 2 (this document) | Why |
|---|---|---|---|
| Ticket store | brain-assist SQLite `tickets.sqlite` behind a `TicketStore` | **mem0-api Postgres**, migration `0007_tickets` | owner decision; spaces, memberships, projects and links are already there (FKs, one transaction, one permission authority); the sync worker, the MCP gateway, ERI tools and the apps write concurrently; FTS and backups come with Postgres (ADR 0003) |
| `space_id` on tickets | a column | **derived through the project** (`brain_tickets.project_id → brain_projects.space_id`) | a project move (SPEC §57) carries its tickets with no extra code and no stale `space_id` can leak a ticket into the old space |
| GitHub Issues sync | Phase 3 | **Phase 2**, after the hub and the MCP tools | owner decision: «GitHub two-way sync first» |
| Sync worker | brain-assist, store local | brain-assist (it holds the forge tokens, SPEC §54.7), **writes through mem0-api internal routes** | the forge token never leaves brain-assist; the data stays in one place (the pattern of the repo inventory, SPEC §52) |
| Inbound transport | webhooks, polling as fallback | **polling by default, webhooks optional** | the server is behind Cloudflare and Caddy; a public unauthenticated route is an opt-in per install, not a prerequisite |
| MCP writes | eri-coding-mcp → brain-assist `/v1/tickets` | eri-coding-mcp → brain-assist **agent gateway** → mem0-api, with a **per-space policy** and approvals | approvals live in brain-assist; mem0-api stays the authority on data and permissions |
| Automations (`triage`, `work_ticket`) | Phase 3 | still Phase 3 | they need service principals; Phase 2 gives them the tools and the policy |

Nothing else of Phase 1 changes: roles (§3.1), cross-space rules (§3.5), the primary/mirror rule
(§2.4), the admin setting (§3.3).

---

## 2. Ticket model

A **ticket** belongs to exactly one **project** of a **work space**. Personal spaces have no
tickets (the API answers `422 tickets.work_only`; ERI Task stays the personal to-do list, ADR
0001).

| Field | Type | Notes |
|---|---|---|
| `id` | `tk_<ulid>` | stable id for links, sync and URLs |
| `number` | int, per project | from a per-project counter, never reused (a deleted ticket's number stays burnt) |
| `key` | computed | `<project.key>-<number>` (e.g. `ACME-12`); `#<number>` when the project has no key. Computed on read, so renaming a project key renames every ticket key (old keys in commit messages then need the id or the number; see §13) |
| `type` | `bug · feature · task · chore · question` | default `task` |
| `title` | text ≤ 200 | required, whitespace collapsed |
| `body` | markdown ≤ 64 KiB | |
| `status` | id of a workflow status | see «Workflow» below |
| `status_category` | `backlog · unstarted · started · review · done · cancelled` | denormalised from the workflow at write time; what sync, filters and the brief use |
| `priority` | `none · low · medium · high · urgent` | default `none` |
| `assignee` | a person id, or `NULL` | must be a **member who can read the project** at assignment time (§5); one assignee (GitHub's multi-assignees map to the first mapped member + the rest as `assignees_external`, §6.6) |
| `assignee_external` | text, e.g. `github:octocat` | a remote user with no member mapping |
| `reporter` | person id, or `sync:<provider>` | who created it here |
| `reporter_external` | `github:<login>` | the remote author of an imported issue |
| `labels` | `text[]` | names; a per-project label catalogue keeps colours (labels are matched by name across providers) |
| `parent_id` | ticket id, same project | sub-tasks; one level is enough for the UI, the model allows more |
| `due` | date | |
| `estimate` | small int (points or hours, the project decides the unit) | optional |
| `origin` | `native · github · forgejo · …` | where it was born |
| `trust` | `member · external` (`guest` in Phase 4) | decides whether its text is wrapped as untrusted for ERI (§11) |
| `version` | int | optimistic concurrency (`If-Match`) |
| `created_at`, `updated_at`, `closed_at` | timestamps | `closed_at` set when entering `done`/`cancelled`, cleared when leaving |
| `idempotency_key` | text, optional | per (project, reporter): a retried create returns the first ticket (phone outbox, agents) |

**Workflow.** Per project. Until a project customises it, the default applies (never stored):

| id | default name (it / en) | category |
|---|---|---|
| `backlog` | Backlog / Backlog | backlog |
| `todo` | Da fare / To do | unstarted |
| `in_progress` | In corso / In progress | started |
| `in_review` | In revisione / In review | review |
| `done` | Fatto / Done | done |
| `cancelled` | Annullato / Cancelled | cancelled |

A custom workflow keeps at least one status in `unstarted`, `done` and `cancelled` (sync needs a
target for «reopened», «closed as completed», «closed as not planned»). Any transition is
allowed (no state machine to configure); moving into `done`/`cancelled` needs `tickets.close`.
Deleting a status in use is refused (`409 tickets.status_in_use`).

**Comments.** `tc_<ulid>`, author (person or `sync:<provider>`), `author_external`, markdown ≤ 64
KiB, `origin`, `trust`, `created_at`, `edited_at`. Edits by the author only; deletion by the
author (`comments.delete_own`) or an owner/admin (`comments.delete`), into the 30-day trash with an
event (SPEC §74; «delete forever» from the trash is how a person removes at once something they
should not have pasted).

**Links** (ticket → something). `kind` ∈ `pr · commit · branch · conversation · code_session ·
artifact · doc · decision · ticket · url`, `ref` (URL, sha, id, ticket id; never a secret: same
rules as project links, SPEC §51), optional `relation` for `ticket` links (`relates · blocks ·
blocked_by · duplicates`), `meta` (small JSON: repo, title, state of a PR). One row per
(ticket, kind, ref). `conversation` and `code_session` refs are ids in brain-assist; mem0-api does
not check them (it cannot), brain-assist does before writing them and the hub hides the ones the
reader cannot open.

**Attachments.** Files on a ticket or a comment: metadata in Postgres (`name`, `mime`, `size`,
`sha256`, `uploaded_by`), bytes in brain-assist's existing attachment store under the space
(`/data/attachments/<space>/…`, same size limits and MIME sniffing as chat attachments).
Not synced to GitHub (its API has no upload for issues); inbound image links in bodies stay links.
Phase 2 PR 3.

**Events.** Append-only `brain_ticket_events` (`seq`, ticket, project, `actor`, `via`, `kind`,
`diff`, `at`): `created · field · status · comment · comment_edit · comment_delete · link ·
unlink · sync_in · sync_out · sync_conflict · approval`. `diff` carries field **names** and the new
values of non-text fields (status, priority, assignee, labels…); title/body changes are recorded
by name only (the text is in the row; the event log must not become a second copy of every body).
The log is the timeline of the ticket page, the cursor of the outbound sync and of the
notifications, and the audit trail; `via` says how (`oidc`, `token:<name>`, `mcp:<token name>`,
`sync:github`, `approval:<id>`).

**Notifications.** A person is notified (existing `notify`, with the space, SPEC §54.6) when a
ticket is assigned to them, when someone comments on a ticket they report or are assigned to, and
when a ticket they report is closed. Per-space mute stays the Phase 1 rule. Phase 2 PR 2.

---

## 3. Storage

All in the mem0 database (Postgres 16), as numbered, additive, idempotent migrations with a
rollback file and a start-up mirror in mem0-api (`ensure_*_tables`, probe first, the 0006
pattern of SPEC §49.4). Migrations that only **create** tables take no lock on existing ones.

| Migration | PR | Tables |
|---|---|---|
| `0007_tickets` | 1 | `brain_ticket_counters`, `brain_ticket_statuses`, `brain_ticket_labels`, `brain_tickets`, `brain_ticket_comments`, `brain_ticket_links`, `brain_ticket_events` |
| `0008_project_docs` | 3 | `brain_project_docs` (decisions and docs), `brain_ticket_attachments` |
| `0009_token_binding` | 6 | `mcp_tokens.project_id`, `mcp_tokens.capabilities text[]` (nullable: old rows unchanged) |
| `0010_ticket_sync` | 9 | `brain_ticket_remote`, `brain_comment_remote`, `brain_sync_state`, `brain_sync_outbox`, `brain_sync_deliveries` |

`0007_tickets` (abridged; the file is the reference):

```sql
CREATE TABLE brain_tickets (
    id text PRIMARY KEY,                                   -- tk_<ulid>
    project_id text NOT NULL REFERENCES brain_projects(id), -- no cascade: see below
    number int NOT NULL,
    type text NOT NULL DEFAULT 'task' CHECK (type IN ('bug','feature','task','chore','question')),
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
    body text NOT NULL DEFAULT '' CHECK (octet_length(body) <= 65536),
    status text NOT NULL, status_category text NOT NULL CHECK (status_category IN (...)),
    priority text NOT NULL DEFAULT 'none' CHECK (...),
    assignee text, assignee_external text,
    reporter text NOT NULL, reporter_external text,
    labels text[] NOT NULL DEFAULT '{}',
    parent_id text REFERENCES brain_tickets(id) ON DELETE SET NULL,
    due date, estimate smallint,
    origin text NOT NULL DEFAULT 'native', trust text NOT NULL DEFAULT 'member',
    version int NOT NULL DEFAULT 1, idempotency_key text,
    created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
    closed_at timestamptz,
    search tsvector GENERATED ALWAYS AS (to_tsvector('simple', title || ' ' || body)) STORED,
    UNIQUE (project_id, number)
);
-- + indexes: (project_id, status_category, updated_at DESC), (assignee) WHERE assignee IS NOT NULL,
--   GIN(labels), GIN(search), UNIQUE (project_id, reporter, idempotency_key) WHERE key IS NOT NULL
```

- **No `space_id` column**: the space is the project's. Every query joins `brain_projects` and
  filters `space_id = <the space of the URL>`; a ticket id from another space is simply not found.
- **Projects with tickets cannot be deleted** (`brain_tickets.project_id` has no cascade): the
  projects API answers `409 project.has_tickets` (archive the project instead, or delete the
  tickets first — an owner/admin decision, never a side effect).
- **Moving a project** (SPEC §57) moves its tickets implicitly. Moving it to a personal space
  hides them (the API is work-only) and moving it back shows them again; the move preview counts
  them (PR 2 adds the count to the plan). Assignees who are not members of the target keep their
  id on the ticket and show as «non più membro» until reassigned.
- **Search**: `simple` text configuration (no language stemming: the content is mixed Italian and
  English); comments are searched with their own `tsvector` and joined.
- **Counters**: `UPDATE brain_ticket_counters SET next_number = next_number + 1 … RETURNING`
  inside the create transaction (row lock per project, no gaps on rollback, no reuse after delete).

**Why not a JSON document per ticket**: filters by status/assignee/label and the GitHub mapping
need columns and indexes; the model is small and stable.

---

## 4. API

mem0-api, under the space in the path (like projects, SPEC §51). Errors carry `X-Error-Code`.
`SPACES_ENABLED` off → every route answers `404 spaces.disabled`; a personal space →
`422 tickets.work_only`; a non-member → `404 space.not_found`; a ticket the caller cannot read
(another project, another space) → `404 tickets.not_found`.

| Method and path | Capability | Notes |
|---|---|---|
| `GET /v1/spaces/{sid}/tickets` | `tickets.read` per project | filters `project`, `status`, `category`, `assignee=me\|<id>\|none`, `label`, `type`, `q`, `updated_since`, `limit` ≤ 200, `cursor` (keyset on `updated_at,id`); a project-scoped member sees only their projects |
| `POST /v1/spaces/{sid}/projects/{pid}/tickets` | `tickets.write` | `{title, body?, type?, priority?, status?, assignee?, labels?, parent_id?, due?, estimate?}`; header `Idempotency-Key` optional → `201` with `key` (`200` with the first ticket on a replay) |
| `GET /v1/spaces/{sid}/tickets/{id\|key}` | `tickets.read` | the ticket, its comments, links and `can` (what the caller may do: edit, close, delete, comment) |
| `PATCH /v1/spaces/{sid}/tickets/{id\|key}` | `tickets.write` (+ `tickets.close` into done/cancelled) | `If-Match: <version>` (or `version` in the body) **required**: `428 tickets.version_required`, `409 tickets.conflict` with the current row |
| `DELETE /v1/spaces/{sid}/tickets/{id\|key}` | `tickets.delete` | into the 30-day trash (SPEC §74), space audit `ticket.trash` (key only); restore / delete forever under `/v1/spaces/{sid}/trash` |
| `POST /v1/spaces/{sid}/tickets/{id}/transition` `{status, version?}` | as PATCH | convenience for boards and agents |
| `POST /v1/spaces/{sid}/tickets/{id}/move` `{project_id}` | `tickets.move` in both projects | new number in the target; old key kept in an event (PR 2) |
| `GET · POST /v1/spaces/{sid}/tickets/{id}/comments`; `PATCH · DELETE …/comments/{cid}` | `comments.*` | edit own; delete own or any (owner/admin) |
| `GET · POST /v1/spaces/{sid}/tickets/{id}/links`; `DELETE …/links?kind=&ref=` | `tickets.write` | `ticket` links must point into the same space |
| `GET /v1/spaces/{sid}/tickets/{id}/events?after=` | `tickets.read` | timeline |
| `GET /v1/spaces/{sid}/projects/{pid}/workflow` · `PUT` | read: `tickets.read`; write: `links.write` (owner/admin) | `PUT` validates the categories rule of §2 |
| `GET /v1/spaces/{sid}/projects/{pid}/labels` · `PUT …/labels/{name}` · `DELETE` | read: `tickets.read`; write: `tickets.write` (create on use), rename/delete: `links.write` | rename rewrites the arrays of that project |
| `GET /v1/me/work` (PR 2) | the person | across their work spaces: tickets assigned to them (open), due soon, in review where they are the reporter — for the brief, ERI Task and the apps; respects per-space mute |
| `GET /v1/spaces/{sid}/tickets/feed?after=<seq>` (PR 2) | `tickets.read` | events of the space the caller may read, for the hub and the apps (long-poll ≤ 25 s; SSE later) |

**Tokens bound to a space** (SPEC §50.4) may only call ticket routes of that space
(`403 space.token_bound` for another space in the path; spaces and projects routes get the same
check in PR 2, see §13). From PR 6 a token may also be bound to one project.

**Internal routes for brain-assist** (service credential, as the person, the SPEC §52 pattern):
`/v1/internal/spaces/{sid}/tickets…?as_user=` for the agent gateway's approved replays (PR 7) and
`/v1/internal/tickets/sync/…` for the sync worker (PR 9; actor `sync:<provider>`, never a person).

---

## 5. Permissions

The §3.1 matrix of Phase 1 already has the capabilities (`brain_core.scopes.spaces`:
`tickets.read|write|delete|move|close`, `comments.read|write|delete|delete_own`). Phase 2 adds
rules, not roles:

| Action | owner | admin | member | project-scoped member (in their projects) | guest (Phase 4) | service (Phase 3) |
|---|---|---|---|---|---|---|
| read tickets, comments, events | ✓ | ✓ | ✓ | ✓ | ✓ invited projects | per caps |
| create, edit, comment, link | ✓ | ✓ | ✓ | ✓ (project role `guest_readonly`: read only) | create + comment | per caps |
| close / cancel | ✓ | ✓ | ✓ | ✓ | — | only if declared |
| move between projects | ✓ | ✓ | ✓ (write in both) | ✓ if write in both | — | — |
| delete a ticket | ✓ | ✓ | — | project role `admin` | — | — |
| delete any comment | ✓ | ✓ | own | own | own | — |
| workflow, label rename/delete, tracker settings, agent policy | ✓ | ✓ | — | project role `admin` (workflow/labels only) | — | — |
| be an assignee | ✓ | ✓ | ✓ | ✓ (only on their projects) | Phase 4 option | Phase 3 (`svc:` ids) |

- **The server administrator** follows `admin_read_all` (Phase 1 §3.3): with it on, the admin
  view of a space gains a read-only ticket list (audited `admin.read area=tickets`, PR 4); never
  write, never in their own ERI turns.
- **A person removed from a space** keeps their name on what they wrote; their assignments stay
  (shown as «non più membro») and the hub offers «riassegna». Their tokens stop at once (SPEC
  §50.4).
- **Guests later** (Phase 4): the matrix column exists; the API refuses guest memberships until
  then, so no guest code path ships untested.

---

## 6. Sync engine

### 6.1 Shape

```
GitHub ──poll (ETag) / webhook──▶ brain-assist sync worker ──internal API──▶ mem0-api (tickets, mapping)
                                   ▲  forge credential (space connection)        │
                                   └──────────── outbox (events) ◀───────────────┘
```

- **Where**: an in-process worker of brain-assist (`assist/tickets/sync/`), like the schedules
  loop: one task, claim-before-run per tracker link, kill switch `TICKETS_SYNC_ENABLED`
  (default off until PR 10 is deployed) and a per-space switch in the UI.
- **Credentials**: the project's `tracker` link names a forge connection **of the space**
  (`code_connections`, SPEC §54.7, including a linked personal connection). The worker resolves it
  to a `Credential` (PAT today, GitHub App installation token later, §6.8) at each run; nothing is
  copied or stored in Postgres.
- **Data**: tickets, comments and the mapping live in Postgres; the worker writes them through
  `/v1/internal/tickets/sync/*` in **one transaction per remote issue** (ticket + comments +
  mapping + cursor), so a crash replays at most one issue and the replay is idempotent.

### 6.2 Which repo, which project (primary vs mirror)

- A tracker is a project link `kind: tracker`, `ref` = the **primary** repo URL,
  `meta {provider, connection_id, direction, export, import_closed_days}`. A `tracker` on a repo
  whose link is `role: mirror` is refused (`422 project.tracker_on_mirror`); a repo marked mirror
  later pauses its tracker with a visible error.
- One repo ↔ one project (unique across the install: a repo already tracked by another project is
  refused). A project may track several repos (several codebases); new native tickets go to the
  link marked `meta.default` or stay native.
- Issues of an unlinked repo never enter; pull requests returned by the issues API are skipped
  (they become `pr` links when they reference a ticket, §6.7).

### 6.3 Inbound: polling by default, webhooks optional

The server is behind Cloudflare and Caddy (+ oauth2-proxy). A webhook needs one public route that
skips the login, a Cloudflare rule that does not challenge GitHub's deliveries, and a secret per
hook. That is an install choice, so:

| | Polling (default) | Webhooks (opt-in per install, then per tracker) |
|---|---|---|
| Latency | `TICKETS_SYNC_POLL_S` (default 120 s per tracker, min 60) | seconds |
| Setup | none | Edge-proxy (Caddy/nginx/Traefik) route `/hooks/github/<hook_id>` straight to brain-assist, **around** oauth2-proxy (no `--skip-auth-route`: GHSA-7x63-xv5r-3p2x, SPEC §70.4), Cloudflare WAF skip rule for that path; documented in `docs/deploy/tracker-webhooks.md` with a self-test button |
| Cost | `GET /repos/{o}/{r}/issues?state=all&since=&sort=updated&direction=asc&per_page=100` and `GET /repos/{o}/{r}/issues/comments?since=` with `If-None-Match`: a `304` does **not** count against GitHub's primary rate limit | one delivery per change, no polling except a reconcile every 30 min |
| Truth | the API response | the payload is a **trigger only**: the worker re-reads the issue through the API |

Webhook handling: HMAC `X-Hub-Signature-256` with the hook's own secret (`hmac.compare_digest`),
body ≤ 1 MiB, `X-GitHub-Delivery` deduplicated (`brain_sync_deliveries`, 7 days), only `issues`,
`issue_comment`, `label`, `pull_request` of the tracked repo, rate-limited per hook; anything else
is `204` without work. The hook is created through the API when the token has the permission
(`admin:repo_hook` / fine-grained «Webhooks: RW»), otherwise the UI shows the URL and secret to
paste once.

### 6.4 Idempotency and the mapping table

`0010_ticket_sync` (PR 9):

| Table | Key | Holds |
|---|---|---|
| `brain_ticket_remote` | `ticket_id` PK; UNIQUE (`provider`, `repo_key`, `remote_number`) and (`provider`, `remote_id`) | `project_id`, `link_ref`, `remote_url`, `remote_updated_at`, `etag`, **`synced`** (JSON snapshot of the mapped fields as of the last successful sync: the base of the three-way merge), `last_pushed_hash` |
| `brain_comment_remote` | `comment_id` PK; UNIQUE (`provider`, `remote_id`) | same, per comment |
| `brain_sync_state` | (`project_id`, `link_ref`) | cursors (`issues_since`, `comments_since`), ETags, `paused_reason`, last error (code only), rate-limit reset |
| `brain_sync_outbox` | `id` | `ticket_id`, `op` (`create_issue`, `update_issue`, `create_comment`, `update_comment`, `delete_comment`), `fields`, `state`, `attempts`, `next_at`, `approval_id` |
| `brain_sync_deliveries` | `delivery_id` | received at (dedupe, pruned after 7 days) |

- **Inbound**: upsert by (`provider`, `remote_id`); an issue already mapped is a merge (§6.5),
  an unknown one a new ticket (`origin: github`, `trust` by author mapping). Re-reading the same
  page is a no-op (same `remote_updated_at` and same field hash).
- **Outbound**: a local change to a synced ticket writes an outbox row **in the same transaction**
  as the change (at-least-once). The worker sends it, then records `synced` and
  `last_pushed_hash`. Creating an issue has no idempotency key on GitHub, so the body carries a
  hidden marker `<!-- second-brain:tk_… -->`; after a timeout (unknown outcome) the worker looks
  for the marker among the repo's issues updated since the attempt before creating again.
- **Echo suppression**: an inbound change whose field hash equals `last_pushed_hash` is our own
  write coming back: it only advances the cursor.

### 6.5 Conflicts

Field by field, three-way, with `synced` as the base:

| Field | Changed only here | Changed only there | Changed on both sides |
|---|---|---|---|
| title, body | push | apply | **remote wins**; the local value is kept in a `sync_conflict` event («modifica locale sostituita») and the ticket shows a badge until someone dismisses it |
| state (category) | push | apply | remote wins (same) |
| labels | push the added/removed names | apply | **set merge**: union of both sides' additions, both sides' removals applied; no conflict |
| assignee | push if the member has a mapped login with access, else stays native | apply if the login maps to a member, else `assignee_external` | remote wins |
| comments | append / edit own | append / edit | never conflict (append-only); a remote delete removes the local copy, a local delete deletes the remote one only for comments we created |
| priority, workflow status within a category, estimate, due, parent, links | native only (optionally mirrored as `priority:*` / `status:*` labels, a tracker setting) | — | — |

Why «remote wins» for shared fields: outsiders work on GitHub and cannot see Second Brain; a
member who loses an edit still has it in the timeline.

### 6.6 Mapping rules (GitHub)

| GitHub | Second Brain |
|---|---|
| `open` | keeps the local status if its category is `backlog · unstarted · started · review`; a reopened issue goes to the project's first `unstarted` status |
| `closed`, `state_reason: completed` | first `done` status |
| `closed`, `not_planned` (or `duplicate`) | first `cancelled` status |
| labels | labels (catalogue entries created on first sight, colour from GitHub) |
| assignees | the first one that maps to a member → `assignee`; the others → `assignee_external` (comma list) |
| author | mapped member → `reporter`, `trust: member`; else `reporter: sync:github`, `reporter_external: github:<login>`, `trust: external` |
| milestone | not mapped in Phase 2 (kept in `meta` of the remote row) |
| issue type / `bug` label | `type` from a label map (`bug`, `enhancement` → `feature`, `question`), editable per tracker |

**Identity**: a member links their GitHub login in their profile, verified through their own
GitHub connection when they have one, or confirmed by a space owner/admin. Unmapped logins are
never members.

**Outbound authorship**: writes are made by the connection's account (later the App's bot).
Comments by someone other than that account start with «**Alice** (via Second Brain):».

### 6.7 What goes out (export) and privacy

A work ticket can contain things that must not reach a public repository, so export is explicit:

- `direction`: `two_way` (default) or `inbound_only`.
- `export` of **new native tickets**: `ask` (default: the create form has «Pubblica su GitHub»,
  pre-ticked for private repos, **unticked for public ones**), `all`, `none`.
- Imported tickets always sync back (they are already public where they came from).
- Comments on a synced ticket: synced, except those marked «interno» (a per-comment switch,
  default off; on by default for comments written by an agent until a human approves them, §8.3).
- First link of a repo: **import preview** (dry run with counts: open issues, closed in the last
  `import_closed_days` days (default 30), labels, unmapped authors), then «Importa».
- PRs that say `Fixes ACME-12`, `Refs ACME-12` or `#12` of a tracked repo become `pr` links; a
  merged PR with `Fixes` moves the ticket to `done` only if the tracker setting says so (default
  off in Phase 2; Phase 3 automations own it).

### 6.8 Rate limits, errors, credentials

- Respect `X-RateLimit-Remaining/Reset` and `Retry-After` (secondary limits: `403`/`429`);
  exponential back-off with jitter, capped at 15 min; a tracker paused by repeated errors shows
  why (code only, never the response body) and resumes from its cursor.
- Content-creating requests are **serial per connection, ≥ 1 s apart** (GitHub's guidance for
  secondary limits); a budget per connection per hour (`TICKETS_SYNC_MAX_WRITES_H`, default 300).
- `401/403` on a token pauses every tracker of that connection and notifies the space admins.
- **GitHub App (before the public release)**: the `Credential` interface already separates «who
  signs» from «what is called». The App path adds the manifest flow of Phase 1 §4.5, installation
  tokens (1 h, minted per call batch), and one webhook for all installed repos; trackers then name
  `connection: app:<installation id>`. Nothing in the engine or the mapping changes.

---

## 7. Provider plugin interface

```python
@dataclass(frozen=True)
class ProviderCaps:
    webhooks: bool; labels: bool; multi_assignees: bool; comment_edit: bool
    state_reasons: bool; max_body: int; conditional_requests: bool

@dataclass(frozen=True)
class RemoteRepo:            # parsed from the tracker link's ref
    provider: str; host: str; owner: str; name: str; key: str      # key = "host/owner/name"

@dataclass(frozen=True)
class RemoteIssue:
    remote_id: str; number: int; url: str; title: str; body: str
    state: str                       # "open" | "closed"
    state_reason: Optional[str]      # "completed" | "not_planned" | None
    labels: Tuple[str, ...]; assignees: Tuple[str, ...]; author: str
    created_at: datetime; updated_at: datetime; is_pull_request: bool

@dataclass(frozen=True)
class RemoteComment:
    remote_id: str; issue_number: int; author: str; body: str
    created_at: datetime; updated_at: datetime

class TrackerProvider(Protocol):
    key: str                                         # "github", "forgejo", "linear", "jira"
    caps: ProviderCaps
    def parse_ref(self, ref: str) -> RemoteRepo: ...
    async def check(self, cred: Credential, repo: RemoteRepo) -> CheckResult: ...
        # permissions (issues RW? hooks?), visibility (public/private), default labels
    async def changed_issues(self, cred, repo, cursor: Cursor) -> Page[RemoteIssue]: ...
    async def changed_comments(self, cred, repo, cursor: Cursor) -> Page[RemoteComment]: ...
    async def get_issue(self, cred, repo, number: int) -> RemoteIssue: ...
    async def find_by_marker(self, cred, repo, marker: str, since: datetime) -> Optional[RemoteIssue]: ...
    async def create_issue(self, cred, repo, fields: OutboundIssue) -> RemoteIssue: ...
    async def update_issue(self, cred, repo, number: int, fields: OutboundIssue) -> RemoteIssue: ...
    async def create_comment(self, cred, repo, number: int, body: str) -> RemoteComment: ...
    async def update_comment(self, cred, repo, remote_id: str, body: str) -> RemoteComment: ...
    async def delete_comment(self, cred, repo, remote_id: str) -> None: ...
    def verify_webhook(self, secret: bytes, headers: Mapping[str, str], body: bytes) -> Optional[WebhookHint]: ...
    async def install_webhook(self, cred, repo, url: str, secret: bytes) -> Optional[str]: ...
    async def remove_webhook(self, cred, repo, hook_id: str) -> None: ...
```

- **Providers are pure transport**: they never see Postgres, the mapping or the conflict rules;
  the engine (`assist/tickets/sync/engine.py`) owns those, so a new provider is one file plus its
  fixtures (`assist/tickets/providers/<key>.py`, recorded HTTP fixtures, no network in tests).
- **`Credential`** is opaque to the engine: `headers()` and `account()`; PAT, GitHub App
  installation, Forgejo token, Linear API key, Jira API token/OAuth all fit.
- **Registry**: built-in providers are enabled by `TICKET_PROVIDERS` (default `github`); the UI
  offers only enabled ones that have a connection type. Third-party providers are Python packages
  exposing the entry point group `second_brain.tracker_providers` (loaded only when listed in
  `TICKET_PROVIDERS`: installing a package never enables it by itself).
- **Next providers**: Forgejo/Gitea (same REST shape, `X-Forgejo-Signature`), Linear (GraphQL,
  signed webhooks, workflow states map to categories directly), Jira (REST v3, statuses by
  category). Each declares its caps; the engine skips what a provider cannot do.

---

## 8. Agents: ERI tools, MCP, approvals

### 8.1 ERI's built-in tools (Phase 2 PR 2)

`ticket_list`, `ticket_get`, `ticket_create`, `ticket_update`, `ticket_comment` — work spaces only
(`SPACE_TOOLS`), writes through the existing two-step draft + confirm (SPEC §47: the approval is
the confirmation). Bodies and comments with `trust: external` reach the model inside
`wrap_untrusted("ticket · ACME-12 · github:octocat", …)`. In the personal space the tools are
**not offered** (see §13 on the tool block and the prompt cache).

### 8.2 MCP tools for Claude Code, ERI Code and other agents

In **eri-coding-mcp** (already the coding MCP for Claude Code, behind `coding-mcp-oauth`), with
a token bound to one space and optionally one project (PR 6):

| Tool | Does | Default policy (§8.3) |
|---|---|---|
| `work_context()` | the token's space, projects (with key, primary repo, workflow) and the caller's role | allow |
| `list_tickets(project?, status?, assignee?, label?, q?, limit?)` | list | allow |
| `get_ticket(key)` | ticket, comments, links; external text marked untrusted | allow |
| `create_ticket(project, title, body?, type?, priority?, labels?)` | create | allow |
| `comment_ticket(key, body, internal?)` | comment | allow (internal by default, §6.7) |
| `claim_ticket(key)` | assign to self + first `started` status | allow |
| `transition_ticket(key, status)` | to a non-terminal status | allow |
| ↳ into `done`/`cancelled` | | **approve** |
| `update_ticket(key, title?, body?, priority?, labels?, assignee?)` | edit | allow on tickets the token's person reported or is assigned to; **approve** otherwise; assigning **someone else**: approve |
| `link_ticket(key, kind, ref)` | PR / commit / branch / URL | allow |
| `wait_approval(approval_id, timeout_s ≤ 60)` | wait for a pending decision | — |
| delete, move, workflow, labels admin, tracker settings | not exposed over MCP | deny |
| graph and journal tools (existing) | as today, now allowed by **project membership** (below) | allow |

Plus the burst rule: more than `agent_max_writes_10m` (default 20) writes in 10 minutes from one
token → every further write needs approval. And §3.2 of Phase 1 still holds: anything that leaves
the server under the space's identity on an agent's behalf (an agent-authored issue or comment
synced to GitHub) waits for a human approval — in practice an agent's comments stay «interno»
until a member approves their export.

**`_require_owner` → project membership.** eri-coding-mcp's gate becomes:

- personal path unchanged (a token whose primary scope is in `CODING_OWNERS`, or `all`);
- a **space-bound** token: allowed when the repo/graph/journal slug belongs to a project of the
  token's space (its primary repo name, `graph_repo` or `journal_slug` link) — and to the token's
  project when it has one — and the person has the code permission there (SPEC §55: owner/admin
  by role, member with the `code` flag, project-scoped member in their code projects). The
  journal tools then write to the space scope (mem0-api already does for bound tokens).
- everything else: refused, as today.

### 8.3 Where the policy runs, and the approvals

```
Claude Code ─MCP─▶ eri-coding-mcp ─(caller's token)─▶ brain-assist /v1/work/agent/*
                                                         │ verify token (mem0-api), space, project
                                                         │ policy(space, token, op) →
                                                         ├─ allow   → mem0-api with the caller's token
                                                         ├─ approve → approvals (kind "tickets") ─push─▶ phone
                                                         │             └─ on approve: replay through
                                                         │                mem0-api /v1/internal/…?as_user=
                                                         └─ deny    → 403 agent.denied
```

- **Policy** per space, owner/admin from the UI (*Spazio → Agenti*): for each operation class
  `allow · approve · deny`, defaults as in §8.2. A token can carry a **narrower** policy (its
  `capabilities`, e.g. read-only), never a wider one.
- **Approvals** reuse `assist/approvals.py` (`create_custom`, kind `tickets`): requester = the
  token's person (`created_by`), `space_id` set, card text built from the frozen operation
  («Claude Code vuole chiudere ACME-12 «Login lento»»), push to the person's phone, inline in ERI
  Chat when they are watching. The operation is frozen (hash of op + ticket id + version + fields)
  and replayed exactly; if the ticket changed meanwhile the replay fails with `tickets.conflict`
  and the agent is told. TTL 30 min (the agent waits with `wait_approval` or moves on).
- **Who approves**: the token's person. Space owners/admins approving for others arrives with
  service principals (Phase 3, Phase 1 §10.2 PR 7 finding).
- **Audit**: every agent write is a ticket event with `via: mcp:<token name>`; approvals add an
  `approval` event; the space audit gets `agent.policy.change`.

---

## 9. Project hub (web and Android)

**One page per project**, in work spaces (personal projects keep today's views; they get the hub
without the tickets tab later if wanted):

| Tab | Content | Source |
|---|---|---|
| **Panoramica** | open tickets by status category, assigned to me, last activity (events feed), last ERI Code sessions, last decisions, running/pending approvals | hub API |
| **Ticket** | list (filters, saved views per person), board by category (drag = transition with `If-Match`), detail with timeline (comments, events, links, sync badges, «modifica locale sostituita»), quick create; «Lavora con ERI» reserved for Phase 3 | mem0-api tickets API |
| **Chat** | the project's chat folder (shared and private chats, SPEC §54.2) | brain-assist history |
| **Codice** | only with a repo: primary/mirror repos, ERI Code sessions of the project, «Nuova sessione» pre-filled, graph | brain-assist code |
| **Decisioni e documenti** | ADR-style decisions (`proposed · accepted · superseded`, supersedes links) and docs (markdown), attached SiYuan/Nextcloud folders | mem0-api `brain_project_docs` (0008) |
| **Memoria** | the project's memories in the space scope (`payload.project = slug`), add/forget | mem0-api memories (project filter) |
| **Collegamenti** | repos (primary/mirror), tracker (status, last sync, errors, import preview, export setting), folders, calendar | project links + sync state |
| **Membri** | project members and roles, code flag, «riassegna» for former members | spaces API |
| **Impostazioni** (owner/admin) | key, workflow, labels, agent policy, notifications | various |

- **Hub API**: `GET /v1/app/projects/{pid}/hub` in **brain-assist** (the apps already reach
  spaces through it, SPEC §56.4): one call, sections built in parallel from mem0-api (with the
  caller's own token) and brain-assist's stores; each section can fail alone (`partial: true`,
  `errors: {section: code}`), so a slow tracker never blanks the page.
- **Web**: dashboard `js/tabs/project.js` + `js/tickets/*` (no build step, as today), i18n in
  `locales/{it,en}.json`, opened from the space switcher's project list and from Recenti's
  project chip.
- **Android**: Second Brain app — «Progetti» in a work space opens the hub (Panoramica, Ticket,
  Decisioni, Collegamenti read-only); ERI Chat — the project's side panel gains «Ticket» (list,
  detail, comment, create) next to its chats. Both through `core:network` (`TicketsApi`,
  `ProjectHubApi`), offline read cache of the last hub, the existing outbox for comments
  (idempotency keys, §2).
- **Configurable from the UI**: tracker connect/disconnect and settings, export default, agent
  policy, «Collega un agente» (mint a space/project-bound MCP token with capabilities, shown once),
  per-person notifications and the brief switch; nothing needs an env var except the install-wide
  kill switches.

---

## 10. Morning brief and ERI Task

- **Opt-in per person** (`agenda/prefs.work_in_brief`, already stored, default off — owner
  decision 1). Phase 2 adds the per-space choice the Phase 1 design described:
  `work_in_brief_spaces` (list of space ids; empty = all the person's work spaces) — both from the
  *Agenda* settings and the space's page.
- **What**: from `GET /v1/me/work` (mem0-api, as the person, with their own membership): «Lavoro:
  3 ticket assegnati a te (1 urgente), ACME-12 in revisione da 2 giorni, 2 in scadenza oggi».
  Counts and keys + titles, max 5 lines; titles of `trust: external` tickets are shown as data
  (never interpreted) and, if the brief goes through the LLM, wrapped as untrusted.
- **Never**: written to personal memory, used in other personal turns, sent to WhatsApp, or read
  when the person is not (or no longer) a member — the call is made at brief time with the
  person's current membership.
- **ERI Task**: an optional read-only list «Lavoro: assegnati a me» (same endpoint, opt-in in the
  app's settings), tap → opens the ticket in the Second Brain app.

---

## 11. Security and privacy

| Threat | Mitigation |
|---|---|
| A ticket of space B read through space A's URL, or by a member of A only | space derived from the project in every query (`JOIN brain_projects … space_id = $path`); tests in both directions; bound tokens refused outside their space |
| Project-scoped member reaches another project's tickets (list, get by key, links to `ticket:` of another project, assignee lookups) | `can(…, project_id)` on every row; list filtered in SQL by the readable project ids; `ticket` links checked in the same space and readable project |
| Prompt injection through issues and comments | `trust` per ticket/comment; `wrap_untrusted` for ERI and in MCP responses (marked fields); agents' writes go through the policy; automations (Phase 3) only on member-labelled tickets |
| A work ticket leaks to a public GitHub repo | export explicit per ticket, default off on public repos (visibility checked by `check`), agent comments internal until approved |
| Webhook forgery / replay | per-hook secret, HMAC, delivery dedupe, repo check, payload = trigger only; route disabled unless configured |
| Sync loops / echo storms | `last_pushed_hash`, serial writes, per-connection budget, pause on repeated errors |
| Token leakage | forge tokens stay in brain-assist (Fernet), never in Postgres, logs or responses; sync errors store codes, not bodies |
| Approval spoofing by an agent | the agent never decides: approvals use the existing nonce + approver-device flow; the replayed operation is frozen and version-checked |
| Lost history | events append-only; deletes audited in the space audit (key only) |
| Personal data into work (or back) | tickets exist only in work spaces; the brief reads work data only on opt-in and never stores it |

---

## 12. PR breakdown

Each PR: offline tests with a second-person refusal test, leak tests in both directions where it
reads data, a SPEC section (next free: §58), golden «flag off = no change» where it touches an
existing surface, and a real-Postgres check (`pg_*_check.py` through
`scripts/db-migration-rehearsal.sh`) when it adds SQL.

| # | PR | Main files | Tests / acceptance |
|---|---|---|---|
| 1 | `feat(mem0-api): tickets — schema and CRUD` | `packages/brain_core/db/migrations/0007_tickets.sql` (+ rollback), `brain_core/scopes/tickets.py` (pure rules: ids, keys, workflow, validation), `mem0-api/tickets.py` (store + routes), `projects.py` (`409 project.has_tickets`) | in-memory + real Postgres scenario; leak tests both ways; project-scoped member; bound token; flag off = 404 everywhere and existing routes golden-unchanged |
| 2 | `feat(mem0-api,brain-assist): ERI ticket tools, /v1/me/work, feed, notifications` | `assist/tickets/` (client + tools, two-step), `SPACE_TOOLS`, `notify`; mem0-api `/v1/me/work`, feed, ticket move; bound-token check on spaces/projects routes; move preview counts tickets | canary tests: no ticket tool in Personal; untrusted wrapping; second person 404 |
| 3 | `feat(mem0-api,brain-assist): project hub API, decisions and docs, attachments` | `0008_project_docs`, mem0-api docs routes, brain-assist `/v1/app/projects/{pid}/hub`, attachments | partial sections; selected member sees only their projects |
| 4 | `feat(dashboard): project hub and tickets on the web` | `mem0-dashboard/js/tabs/project.js`, `js/tickets/*`, locales; admin read-only ticket view (`admin_read_all`) | node tests; ui-lint; i18n-lint |
| 5 | `feat(android): project hub and tickets` | `core:network` `TicketsApi`/`ProjectHubApi`, Second Brain «Progetti», ERI Chat project panel | unit tests; deep links with `?space=` |
| 6 | `feat(mem0-api,dashboard): MCP tokens bound to a project, with capabilities` | `0009_token_binding`, token mint/verify, «Collega un agente» (space + project + capabilities) | project-scoped members can mint for their projects; bound token outside its project 403 |
| 7 | `feat(brain-assist): agent gateway, ticket approvals and per-space policy` | `assist/tickets/agent_gateway.py`, approvals kind `tickets`, policy settings + UI | frozen-op replay; conflict after approval; burst rule; deny; approvals only by the token's person |
| 8 | `feat(eri-coding-mcp): ticket tools, project-membership gate` | `eri-coding-mcp/server.py` (`_require_coding(repo)`), tools of §8.2 | owner path unchanged (golden); member without code flag refused; graph of another project refused |
| 9 | `feat(brain-assist,mem0-api): tracker sync — provider interface, GitHub inbound polling, import` | `0010_ticket_sync`, `assist/tickets/sync/` (engine, worker), `providers/github.py`, internal sync routes, import preview | recorded fixtures; idempotent replays; ETag 304; mirror refused; PRs skipped |
| 10 | `feat(brain-assist): outbound sync, conflicts, echo suppression` | outbox worker, three-way merge, marker recovery, export settings | conflict matrix; echo ignored; public repo default off; rate-limit back-off |
| 11 | `feat(brain-assist,deploy): GitHub webhooks (optional)` | `/hooks/github/{hook_id}`, HMAC, dedupe, hook install, `docs/deploy/` (Caddy, oauth2-proxy skip route, Cloudflare rule), UI self-test | forged/replayed deliveries refused; disabled when not configured |
| 12 | `feat(brain-assist,android): work in the morning brief and ERI Task (opt-in)` | `agenda/brief.py`, prefs `work_in_brief_spaces`, ERI Task list | off by default (golden brief unchanged); non-member / removed member gets nothing |
| 13 | `feat: GitHub App (manifest flow)` — before the public release | `assist/code/github_app.py`, connection type `app`, installation tokens, single webhook | no PAT needed; tokens never stored long-lived |

**Rollout**: PR 1–3 deploy mem0-api/brain-assist with nothing visible (no client calls the routes)
→ PR 4–5 clients → PR 6–8 agents → PR 9–11 sync with `TICKETS_SYNC_ENABLED=0`, then on for one
private repo → PR 12 brief. **Rollback**: previous images (all migrations additive; the ticket
tables are ignored by older images), or the kill switches.

**Phase 2 done when**: (1) a member creates, edits, comments and closes tickets of «Acme Care»
from the web and the phone; a project-scoped member sees only their projects' tickets and a
non-member gets 404 on every ticket URL; (2) the project hub shows repos, chats, sessions,
tickets, decisions and memory of the project, each section failing alone; (3) Claude Code with a
space-bound token lists, claims, comments and links a PR to a ticket, and closing it waits for the
phone; (4) a private GitHub repo's issues sync both ways for a week without duplicates or echo,
and a conflicting edit shows the badge; (5) the brief shows work lines only for a person who
turned it on.

---

## 13. Decisions to review and open questions

Decided here, open to the owner's review:

1. **Tickets in mem0-api Postgres**, space derived from the project (no `space_id` column): moves
   carry tickets for free; a project with tickets cannot be deleted (`409 project.has_tickets`).
2. **Ticket routes under the space in the path** (`/v1/spaces/{sid}/tickets…`), like projects —
   not `/v1/tickets` with `X-Brain-Space` as the Phase 1 sketch had.
3. **Keys are computed** from the current project key: renaming `ACME` → `ACM` renames every
   ticket key (old keys in commits stop resolving; the number still works). Alternative: freeze
   the key at creation.
4. ~~**Hard delete** of tickets (owner/admin, audited by key) and of comments; no trash.~~
   **Changed by the owner (2026-10-15): a 30-day trash** for tickets and comments (and for chats and
   notes): delete moves to the trash, restore or delete forever by who deleted it or an owner/admin,
   gone for good after `TRASH_RETENTION_DAYS` (30). A synced ticket keeps its mapping while in the
   trash; the purge drops it, never the remote issue. SPEC §74.
5. **Polling by default**, webhooks opt-in; sync runs in brain-assist, data in Postgres.
6. **Remote wins** on fields changed on both sides; labels set-merged; local loser kept as an event.
7. **Export of new native tickets is explicit** (`ask`), unticked for public repos; agent comments
   are internal until a human approves their export.
8. **Agent policy defaults** of §8.2 (close, edit others', assign others → approve; delete/move →
   deny over MCP; burst > 20 writes / 10 min → approve).
9. **No ticket tools in the personal tool block** (the Phase 1 sketch appended them for
   everybody): the personal prompt stays byte-identical; the work tool block grows by 5 tools
   (one cold prefill per work space after deploy).
10. **Tokens bound to a space are refused on other spaces' path routes** (tickets now, spaces and
    projects routes in PR 2): Phase 1 checked the binding on the header only.

Open:

- Should a **personal** project get tickets too (a «Personale» tracker for side projects), or
  stay with ERI Task? This design says no (work only).
- Several assignees per ticket (GitHub allows 10)? This design keeps one, plus external names.
- Should merged PRs close tickets in Phase 2 (`Fixes ACME-12`), or wait for Phase 3 automations?
  Default off here.

Found by Phase 2 PR 1: see SPEC §58.6.

Found by Phase 2 PR 2 (SPEC §59, decided in the PR, open to the owner's review):

- **ERI's ticket tools go to mem0-api AS the person** (internal routes with `as_user`), not as the space's
  scope: project scope and capabilities are the person's.
- **Notifications** come from a brain-assist worker reading the service-only event log (mem0-api cannot
  push); at most once, starting from «now»; reporter and assignee only (no watchers yet).
- **Bound tokens** are now refused on every other space's URL (spaces, projects, tickets).
- **Not done here**: nightly consolidation / hierarchy / insights for work scopes (five scripts, a
  service-only scope listing, `X-Brain-Space` per call, and a rule for whom work insights are for) — its own
  PR, «2b» below; moving a ticket between projects goes with the hub.

| # | PR (added by PR 2) | Main files | Tests / acceptance |
|---|---|---|---|
| 2b | `feat(mem0-api,scripts): nightly memory jobs for work scopes` | `GET /v1/internal/space-scopes` (service only: work scope → space id), `scripts/_brain_http.py` (one helper adding `X-Brain-Space` when a work scope is named), `consolidate.py`, `hierarchy.py`, `full-consolidation.py`, `memory-hygiene.py`; `insights.py` only once it is decided who reads a work insight (the space's members? its owners?) | a work scope's memories consolidated inside its space, personal runs byte-identical, a script without the header refused upstream |

Found by Phase 2 PR 2b (SPEC §60, decided in the PR, open to the owner's review):

- **Work insights go to the space members who can read every piece of their evidence** (a project-scoped
  member: only insights whose cited memories are all tagged with their projects), dismissed per person.
- **Nothing of a space in the operator's channels**: the jobs' reports for a space go to its journal; the owner's
  journal, the host notifications and the printed output stay personal.
- **Layers and facts made from a work space carry no project tag**: whole-space members only.

Found by Phase 2 PR 3 (SPEC §61, decided in the PR, open to the owner's review):

- **Documents and decisions are work-space only** and block deleting their project, like tickets.
- **Attachments are always served as downloads** (`application/octet-stream`, `nosniff`); previews in the apps
  can come later from the sniffed type, never by rendering the file inline from the server.
- **Deleting a ticket leaves its files on disk** until a sweep job exists (not shipped).

Follow-up requested by the owner (2026-10-15, not scheduled): **the ticket engine for personal and family
tasks in ERI Task**. What the Phase 2 code already keeps general, so this costs a gate, not a rewrite:

- the model has no work-only field: a ticket belongs to a project and its space is the project's (§3); personal
  spaces already have projects (§51);
- «work only» is one check per router (`tickets.work_only` in `mem0-api/tickets.py` `load()`, `docs.work_only` in
  `project_docs.py`), the ERI tools' `offer()` and `SPACE_TOOLS`, and the notifier's `s.kind = 'work'` filter;
- what would need deciding then: the capabilities of a personal space's owner and of a household group (shared
  accounts, §16.6) on tickets, how a CalDAV task (ADR 0001) and a ticket coexist in ERI Task, and whether the
  personal tool block gains the ticket tools (one cold prefill, §13 decision 9).

