## 58. ERI Work, Phase 2 PR 1: native tickets — schema and API (2026-10-15, branch `feat/work-p2-tickets`)

[Design](../../design/work-phase2.md) §2–§5 and §12 PR 1; [ADR 0003](../../adr/0003-work-tickets-in-postgres-and-sync.md).
Modules: `packages/brain_core/scopes/tickets.py` (pure rules), `mem0-api/tickets.py` (store and routes),
`mem0-api/projects.py` (`project.has_tickets`). Migration `0007_tickets` (+ rollback). Nothing calls these
routes yet: ERI's tools, the project hub and the apps come with the next PRs.

### 58.1 Where tickets live

- In the mem0 database, next to spaces and projects: `brain_tickets`, `brain_ticket_comments`,
  `brain_ticket_links`, `brain_ticket_events`, `brain_ticket_labels`, `brain_ticket_statuses`,
  `brain_ticket_counters`. 0007 only **creates** tables (no ALTER, no backfill). At start mem0-api probes
  for them and runs the migration file verbatim if they are missing (the §49.4 pattern); without 0006 it
  waits for the next start.
- **A ticket's space is its project's.** There is no `space_id` column; every query joins `brain_projects`
  and filters on the space of the URL. Moving a project (§57) moves its tickets; a ticket of another space
  is never found, not even by id.
- **A project with tickets cannot be deleted**: `409 project.has_tickets` (archive it, or delete its tickets
  first). An archived project takes no new tickets (`422 tickets.project_archived`).

### 58.2 The ticket

`id` (`tk_<ulid>`), `number` (per project, from a counter, never reused), `key` computed on read
(`ACME-12`, or `#12` without a project key), `type` (`bug · feature · task · chore · question`), `title`
(≤ 200), `body` (markdown, ≤ 64 KiB), `status` + `status_category`, `priority`
(`none · low · medium · high · urgent`), `assignee` (a member who can read the project), `reporter`, `labels`
(names; the project's catalogue keeps colours), `parent_id` (same project, no cycles), `due`, `estimate`
(0–1000), `origin`, `trust`, `version`, `created_at`, `updated_at`, `closed_at`. `assignee_external` and
`reporter_external` are for synced trackers (PR 9).

**Workflow.** Default, never stored: `backlog`, `todo`, `in_progress`, `in_review`, `done`, `cancelled`
(categories `backlog · unstarted · started · review · done · cancelled`); a new ticket starts in the first
`unstarted` status. A custom workflow keeps one status each in `unstarted`, `done` and `cancelled`; a status
used by tickets cannot be removed (`409 tickets.status_in_use`); changing a status's category moves its
tickets with it. Any transition is allowed; entering or leaving `done`/`cancelled` needs `tickets.close` and
sets or clears `closed_at`.

**Events.** Every change writes one row in the same transaction: `created`, `field`, `status`, `comment`,
`comment_edit`, `comment_delete`, `link`, `unlink`, with `actor` and `via` (`oidc`, `token`…). `diff` lists
the changed field names and the new values of non-text fields only: titles, bodies and comments are never
copied into the log.

### 58.3 Routes

| Route | Capability |
|---|---|
| `GET /v1/spaces/{sid}/tickets?project=&status=&category=&assignee=me\|none\|<id>&label=&type=&q=&updated_since=&limit=&cursor=` | `tickets.read` (a project-scoped member: their projects only); newest activity first; keyset `next_cursor` |
| `POST /v1/spaces/{sid}/projects/{pid}/tickets` (+ `Idempotency-Key`) | `tickets.write` (+ `tickets.close` to create closed); a replay answers `200` with `Idempotent-Replayed: true` and the first ticket |
| `GET /v1/spaces/{sid}/tickets/{id\|key}` | `tickets.read`; adds `comments`, `links`, `can {edit, close, delete, comment}` |
| `PATCH …/tickets/{ref}` | `tickets.write`; `If-Match: <version>` or `version` **required** (`428 tickets.version_required`); stale → `409 tickets.conflict` with `detail.current`; `assignee: null` unassigns |
| `POST …/tickets/{ref}/transition` `{status, version?}` | as PATCH; the version is optional here |
| `DELETE …/tickets/{ref}` | `tickets.delete` (owner/admin); space audit `ticket.delete` with the key only |
| `GET · POST …/tickets/{ref}/comments`, `PATCH · DELETE …/comments/{cid}` | `comments.*`; only the author edits (`403 tickets.not_author`); delete own, or any as owner/admin |
| `GET · POST …/tickets/{ref}/links`, `DELETE …/links?kind=&ref=` | `tickets.write`; kinds `pr · commit · branch · conversation · code_session · artifact · doc · decision · ticket · url`; no credentials in URLs; `ticket` links only to another readable ticket of the same space |
| `GET …/tickets/{ref}/events?after=&limit=` | `tickets.read` |
| `GET · PUT /v1/spaces/{sid}/projects/{pid}/workflow` | read: `tickets.read`; write: `links.write` (owner/admin, project admin), audited |
| `GET /v1/spaces/{sid}/projects/{pid}/labels`, `PUT …/labels/{name}` `{color?, new_name?}`, `DELETE` | create/recolour: `tickets.write`; rename/delete: `links.write` (the names are rewritten on the tickets) |

### 58.4 Who sees what (the order of the checks)

1. `SPACES_ENABLED` off → `404 spaces.disabled` on every route above, for everybody.
2. A token bound to another space (`mcp_tokens.space_id`, §50.4) → `403 space.token_bound`.
3. Not a member (the server administrator included, whatever `admin_read_all` says) → `404 space.not_found`.
4. A personal space → `422 tickets.work_only`.
5. A project or ticket the caller cannot read → `404 project.not_found` / `tickets.not_found`; readable but
   without the capability (e.g. project role `guest_readonly`) → `403 space.forbidden`.

### 58.5 Tests

- `mem0-api/tests/test_tickets_api.py` with `tickets_harness.py` (in-memory stores, the real routers): CRUD,
  keys, idempotency, `If-Match`, workflow, labels, comments, links, events; isolation both ways (another
  space by id and by key, a non-member, the administrator, a personal space, a bound token); a project-scoped
  member; flag off on the minimal app and on the real server; the schema mirror.
- `mem0-api/tests/pg_tickets_check.py`: the same scenarios on real Postgres through `PgTicketStore`, plus
  what only the database proves (no cascade from projects, space through the project, CHECKs, a true
  idempotency race, full-text search), run by `scripts/db-migration-rehearsal.sh 0007_tickets` on a
  throwaway copy of a production schema: apply, re-apply (no-op), the previous images' queries, rollback
  (schema identical to before), apply again.
- `packages/brain_core/scopes/test_tickets.py` (rules), `packages/brain_core/db/test_tickets_migration.py`
  (new tables only, idempotent, rollback exact).

### 58.6 Decided in this PR (open to the owner's review)

- Keys are computed from the **current** project key; a bare number (`12`) is not a ticket reference at the
  space level (two projects have a #12).
- The version is mandatory on `PATCH` and optional on `transition` (boards and agents move tickets often;
  a stale transition with a version still gets `409`).
- A member who leaves a space keeps their assignments (the hub will offer «riassegna»); a new assignment
  needs a current member who can read the project.
- Deleting a person who has **personal projects** is refused by `brain_projects.space_id` (found while
  rehearsing; a Phase 1 rule, unchanged here).


### 58.7 Tickets in the personal space (2026-12-03, branch `fence-tickets-personal`)

Part of removing the work/personal fence: tickets are no longer a work-only feature. A personal space answers every ticket
route like a work space (4 above no longer applies): its owner is its only member, `load_space` still answers `404
space.not_found` to everybody else (the server administrator included), and a ticket is found only through the space of its
project, so a work ticket is not reachable through `personal:<uid>` and the reverse. No migration, no new column: rows are the
same `brain_tickets` rows of a project whose space is the personal one. Older apps that expected `422 tickets.work_only` there
showed a notice; they now get data. Unchanged on purpose: `GET /v1/me/work` still lists the work spaces only, the sibling
`docs.work_only` / `sync.work_only` rules, and brain-assist's ticket tools (not offered in a personal turn, SPEC §59.1).
