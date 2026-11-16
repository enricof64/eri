## 68. ERI Work, Phase 2 PR 9: tracker sync, inbound — provider interface, GitHub polling, import (2026-10-15, branch `feat/work-p2-sync-inbound`)

[Design](../../design/work-phase2.md) §6.1–§6.6, §7, §12 PR 9. Migration `0010_ticket_sync` (new tables only, reversible).
Modules: `packages/brain_core/scopes/ticket_sync.py` (pure rules), `mem0-api/ticket_sync.py` (data, one transaction per
issue), `brain-assist/assist/tickets/providers/` (transport), `brain-assist/assist/tickets/sync/` (engine, worker, routes).
Off by default: `TICKETS_SYNC_ENABLED=0`. Outbound (PR 10) and webhooks (PR 11) are not here.

### 68.1 Data (`0010_ticket_sync`)

`brain_ticket_remote` (ticket ↔ remote issue, UNIQUE (provider, remote_id) and (provider, repo_key, number); `synced` = the
tracker's view of the mapped fields at the last sync, the base of the three-way merge; `last_pushed_hash` for PR 10),
`brain_comment_remote`, `brain_sync_state` (per project + tracker ref: cursors, ETags, `imported_at`, `paused_reason`,
`last_error` — codes only), `brain_sync_outbox` and `brain_sync_deliveries` (created now, used by PR 10/11),
`brain_sync_identities` (space, provider, login → member). Mappings cascade with their ticket/comment. No credential is
stored in Postgres. mem0-api applies the migration at start when missing (`ensure_sync_tables`, after 0007), like §49.4.

### 68.2 Rules

- A tracker is a project link `kind: tracker`, `ref` = the repo URL, `meta {provider, connection_id, import_closed_days}`.
  **New contract**: adding a tracker whose repository is linked to the project as a `mirror` answers
  `422 project.tracker_on_mirror` (repo identity = `host/owner/name`, any URL form). The engine also pauses a tracker that is
  not the project's primary repo (`no_primary`, `not_primary`, `tracker_on_mirror`), whose project is not active, whose
  provider is not enabled (`TICKET_PROVIDERS`, default `github`) or whose connection is missing (`no_connection`,
  `connection_provider`, `connection_link_broken`, `connection_secret`) — before any network call.
- Credentials: the **space's** forge connection named by `meta.connection_id` (its own token or a person's linked one, read at
  use time, §54.7). Never sent to mem0-api, never logged, never stored.
- Nothing syncs before an explicit **import** by a space owner/admin. The first run reads the open issues and those closed
  in the last `import_closed_days` (default 30, at most 2000 issues), then sets both cursors to the import's start; later
  runs read `GET /issues?state=all&since=&sort=updated&direction=asc` and `GET /issues/comments?since=` with
  `If-None-Match` (a 304 changes nothing). Pull requests are skipped. A comment-only change re-reads its issue.
- Mapping (design §6.6): open keeps the local status while its category is open, a reopened issue goes to the first
  `unstarted`; closed `completed` → first `done`, `not_planned`/`duplicate` → first `cancelled` (`closed_at` follows).
  Labels set-merged (unknown names created in the catalogue; invalid ones skipped). `type` from a label (`bug`,
  `enhancement`/`feature` → feature, `question`) for new tickets only. Author: a login mapped to a member who can read the
  project → `reporter`, `trust: member`; otherwise `reporter: sync:github`, `reporter_external: github:<login>`,
  `trust: external` (ERI wraps it as untrusted, §39). Assignee: the first mapped member, the others in `assignee_external`.
- Merge (design §6.5), field by field against `synced`: only the tracker changed → applied; only we changed → kept (PR 10
  pushes it); both → **the tracker wins**, and a `sync_conflict` event keeps the local values. Events: `sync_in` (fields,
  `remote: owner/name#n`), `sync_conflict`, `comment` / `comment_edit` with `remote: true`; actor `sync:github`.
  Replaying the same issue changes nothing (no event, no version bump).
- Errors are codes: `rate_limited` waits for `Retry-After` / `X-RateLimit-Reset` (all trackers of that connection);
  `auth`/`forbidden` pause the connection's trackers for 15 min; other failures back off exponentially (with jitter, 15 min
  cap) and keep the cursor. A pagination link to another host is refused (`bad_answer`).

### 68.3 Routes

mem0-api, service credential only: `GET /v1/internal/tickets/sync/trackers` (tracker links of active work spaces, with
primary/mirrors and state), `PUT /v1/internal/tickets/sync/state`, `POST /v1/internal/tickets/sync/apply` (one issue + up to
200 comments; `404 sync.no_tracker` for a project without a tracker in an active work space).

mem0-api, for people: `GET /v1/spaces/{sid}/sync/identities` (members), `PUT|DELETE
/v1/spaces/{sid}/sync/identities/{provider}/{login}` `{user_id}` (owners/admins; the user must be a member; audited
`sync.identity.set|delete`). brain-assist forwards them for the apps as the person: `/v1/app/spaces/{sid}/sync/identities…`.

brain-assist, for the apps (`X-Brain-Space` = the path's space, the project readable by the person):
`GET /v1/app/spaces/{sid}/projects/{pid}/tracker` (members: trackers, `imported`, `paused_reason`, `last_error`,
`sync_enabled`, `providers`, `can_manage`); `GET …/tracker/preview[?ref=]` (owners/admins: dry run — `open`,
`closed_recent`, `labels`, `authors`, `truncated`, `already_imported`); `POST …/tracker/import {ref?}` → `202 {queued}`
(owners/admins; `409 tracker.sync_disabled` when the server switch is off, `409 tracker.<code>` when the tracker cannot run).

### 68.4 Settings

`TICKETS_SYNC_ENABLED` (default `0`), `TICKETS_SYNC_POLL_S` (default 120, min 60), `TICKET_PROVIDERS` (default `github`;
third-party providers are entry points `second_brain.tracker_providers`, loaded only when listed), `CODE_GITHUB_API` (as
§25.13), all in `brain-assist.env` (no compose change). Worker `tickets_sync` (one in-process task, serial; an import asks for an early pass).

### 68.5 Tests

`packages/brain_core/scopes/test_ticket_sync.py` (state mapping, three-way merge, label sets, repo identity, mirror rule),
`packages/brain_core/db/test_ticket_sync_migration.py` (static), `mem0-api/tests/pg_sync_check.py` (real Postgres via
`scripts/db-migration-rehearsal.sh 0010_ticket_sync`: start-up mirror, mirror refused, service-only routes, identities,
create + idempotent replay, merge/conflict/labels, state reasons, comment edit, cascade, rollback identical),
`brain-assist/tests/test_ticket_sync.py` (provider pagination/304/errors/foreign links, engine import/incremental/comment-only,
pauses before any call, rate limits and auth per connection, cursor kept on failure, token never sent to mem0-api, routes
and identity forwarding).

