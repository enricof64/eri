## 69. ERI Work, Phase 2 PR 10: tracker sync, outbound — outbox, echo suppression, export, held agent comments (2026-10-15, branch `feat/work-p2-sync-outbound`)

[Design](../../design/work-phase2.md) §6.4–§6.8, §8.3, §12 PR 10. No migration (the 0010 tables of §68). Modules:
`mem0-api/ticket_sync.py`, `mem0-api/tickets.py` (outbox hook), `packages/brain_core/scopes/ticket_sync.py`,
`brain-assist/assist/tickets/providers/github.py` (writes), `brain-assist/assist/tickets/sync/engine.py` (+ `rules.py`).
Still behind `TICKETS_SYNC_ENABLED`.

### 69.1 The outbox (mem0-api)

Every local change writes its outbox row **in its own transaction** (the ticket store's event writer calls
`ticket_sync.enqueue`; on once mem0-api has the 0010 tables, `tickets.OUTBOX`). The sync's own writes (`sync:*`) never
queue. Rows:

- `update_issue` — a `field`/`status` change touching title, body, status, labels or assignee of a synced ticket (or one
  whose issue is being created); one pending row per ticket (coalesced: the sender pushes the current values).
- `create_issue` — a new native ticket, by the tracker setting `meta.export`: `all` (every new ticket), `ask` (default:
  only when the create body says **`export: true`** — «Pubblica su GitHub»; the UI pre-ticks it for private repos only, the
  preview tells `private`), `none`. `meta.direction: inbound_only` queues nothing at all (also no updates).
- `create_comment` — a comment on a synced ticket. **Comments by agents are `held`** (via `mcp:*` / `eri:*`, or a
  space-bound token) until a person publishes them: `GET /v1/spaces/{sid}/sync/held`, `POST
  /v1/spaces/{sid}/sync/comments/{cid}/publish` (comments.write on the project; refused to agents, `403 sync.person_only`;
  `409 sync.not_held`; audited). Also forwarded for the apps: `/v1/app/spaces/{sid}/sync/held|comments/{cid}/publish`.
- `update_comment` / `delete_comment` — only for comments **we** published (`origin: native` with a remote mapping); a
  comment that came from the tracker is never edited or deleted there. Deleting a comment drops its queued writes.

Service routes for brain-assist: `POST /v1/internal/tickets/sync/outbox/claim {limit}` (due rows, oldest first, leased
10 min — a crash makes them due again — with the ticket, its mapping and merge base, the project's trackers, the
assignee's and the comment author's logins, the author's display name), `POST …/outbox/{id}/done` (the tracker's answer:
for an issue it becomes the mapping, the merge base `synced` and `last_pushed_hash`, event `sync_out`; for a comment the
mapping with the hash of the body the tracker holds), `POST …/outbox/{id}/fail {code, retry_in, final, count}` (`count:
false` = a wait, not an attempt; after 8 counted attempts or `final` the row stays `failed`).

### 69.2 Sending (brain-assist)

After each inbound pass (the tracker's own changes merge first), the worker claims up to 20 rows and sends them:
serially, **≥ 1 s apart per connection**, within `TICKETS_SYNC_MAX_WRITES_H` (default 300) per connection per hour.

- `update_issue` pushes only the mapped fields whose local value differs from `synced` (status → `open` /
  `closed`+`completed` / `closed`+`not_planned`, reopen with `state_reason: reopened`; assignee only through a mapped
  login, unassigning clears it); nothing to push → done without a call.
- `create_issue` sends the body with the hidden marker `<!-- second-brain:tk_… -->` (closed tickets are created then
  closed). On a retry (outcome of the first try unknown) the worker first looks for the marker among the repo's issues
  updated in the last 2 days and adopts the issue it finds — never a duplicate. Inbound strips our marker.
- Comments by someone other than the connection's account start with «**Alice** (via ERI Brain):».
- **Echo suppression**: an inbound issue whose mapped-field hash equals `last_pushed_hash` changes nothing; a pushed
  comment is recognised by its hash.
- Waits (not attempts): issue not created yet (`waiting_issue`), tracker not imported or paused (§68 codes), rate limits,
  rejected token (the connection waits 15 min), hourly budget (`write_budget`). Final: `ticket_gone`, `no_tracker`,
  `inbound_only`, `rejected` (422). Other errors retry with back-off (30 s × 2ⁿ, 15 min cap).

### 69.3 Contracts added

`POST /v1/spaces/{sid}/projects/{pid}/tickets` accepts `export: bool` (optional). The tracker status and preview (§68.3)
add `export` and `direction`; the preview adds `private` and `can_write`. Tracker settings stay in the tracker link's `meta`
(`export`, `direction`, `import_closed_days`, `default`), set through the project links routes.

### 69.4 Tests

`mem0-api/tests/pg_sync_out_check.py` (real Postgres, rehearsal `0010_ticket_sync`: coalescing, held/publish, claim lease
and enrichment, done → merge base and echo suppressed, comment mapping, fail counted/uncounted/final, edit/delete of a
published comment, export ask/all/none and inbound_only, marker stripped, cascade), `mem0-api/tests/pg_sync_check.py`
unchanged and green, `packages/brain_core/scopes/test_ticket_sync.py` (marker, changed fields, attribution),
`brain-assist/tests/test_ticket_sync_out.py` (rules = brain_core's, provider writes, only changed fields, marker and no
duplicate, attribution, waits and final failures, rate limits per connection, pacing and budget, preview).

