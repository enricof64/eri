## 49. Spaces, Phase 1 PR 2: spaces, members and project membership API (2026-10-14, branch `feat/spaces-p1-api`)

mem0-api side of [the spaces design](../../design/spaces-and-work.md) §9.1 PR 2, on top of
§46. Module `mem0-api/spaces.py`; rules from `brain_core.scopes.spaces`. Errors use
`X-Error-Code`. A non-member gets `404 space.not_found` on every URL of a space,
including someone else's `personal:<uid>`.

### 49.1 Flag

`SPACES_ENABLED` (mem0-api env, `.env.example`, default `0`). While it is off:

- `GET /v1/spaces` and `/v1/me` list the personal space only;
- every other space route answers `404 spaces.disabled`, except `GET|PATCH
  /v1/admin/settings/spaces`, which stay available so the operator can set
  `admin_read_all` before the flip;
- no work space can be created. Existing ones stay intact and invisible.

### 49.2 Routes

| Route | Who | Notes |
|---|---|---|
| `GET /v1/spaces` | anyone | `{spaces[], default_space, enabled}`; each space: `id, kind, name, color, icon, status, role, project_scope` (+ `projects` when selected, + `slug, instructions…` with `space.read`, + `admin_read_all` for work spaces) |
| `POST /v1/spaces` `{name?, slug?, color?, icon?, instructions?}` | an active person with `account_type=member` | creates «Lavoro» by default (or the `spaces.default_space` setting); registry rows `w-<8>` (`kind work`) and `w-<8>-agents` (`kind agent`, `owner_id` = the work scope); caller = `owner`. `409 space.slug_taken` only for an explicit slug |
| `GET · PATCH · DELETE /v1/spaces/{id}` | members by capability | PATCH needs `space.write` (archiving needs `space.delete`); DELETE needs the owner and no projects (`409 space.has_projects`). It deactivates the scope rows and keeps the data. The personal space cannot be edited (`422 space.personal`) |
| `GET /v1/spaces/{id}/members` | `members.read` | a selected-scope member sees whole-space members and those sharing one of their projects |
| `POST /v1/spaces/{id}/members` `{user_id, role, project_scope, projects}` | `members.write` (`members.owners` for owners) | target: an existing active person (`422 space.member_not_person`); `guest`/`service` roles refused until Phases 4/3 (`422 space.role_unavailable`, `space.guest_phase4`). `projects` = list or `{id: admin\|member\|guest_readonly}`, only with `selected`. A **server admin who is not a member** may add only themselves, as `member` (audited `member.add.admin_self`) |
| `PATCH · DELETE /v1/spaces/{id}/members/{uid}` | as above | `422 space.last_owner`; anyone may leave; widening to `all` drops the project rows |
| `GET /v1/spaces/{id}/projects/{pid}/members` | readers of that project | `404 project.not_found` for a project the caller is not invited to |
| `PUT · DELETE /v1/spaces/{id}/projects/{pid}/members/{uid}` `{role}` | space owner/admin | the target must be a `selected` member of the space |
| `GET /v1/spaces/{id}/audit` | owner/admin: everything; member: own actions plus `admin.*` / `settings.*` rows | `brain_space_audit`, names only |
| `GET /v1/admin/spaces`, `GET /v1/admin/spaces/{id}` | server admin | metadata: name, owners, members, project count, memory count, `access{metadata, read, write, audited, member}` |
| `GET /v1/admin/spaces/{id}/memories` | server admin | content, read-only. Only with `admin_read_all` on (otherwise 404); one `admin.read` audit row per 10 min per (admin, space, area) |
| `GET · PATCH /v1/admin/settings/spaces` `{admin_read_all}` | server admin | `{admin_read_all, source stored\|default, default, breakglass:false, enabled}`. A change writes `settings.admin_read_all` in every work space's audit. Push notifications to owners come with the clients (PR 9) |

Project rows themselves are created by PR 4. Project membership works on any
`brain_projects` row of the space.

### 49.3 Existing endpoints (golden-tested: zero change with the flag off)

- `GET /v1/me` **adds** `spaces[]` and `default_space` (`personal:<uid>`). Every other key
  is byte-identical to main.
- `GET /v1/memory-access` **adds** `spaces[]`: the work scopes the caller reaches as a
  member, empty while the flag is off. Work scopes never appear among `scopes`, `can_read`
  or grants. `POST …/grants` refuses them (`422 grant.space_scope`), as does `PATCH
  …/agent-scopes/{id}` (`422 agent.space_scope`). `agent-namespaces` never lists a work
  agent scope (the gateway's wildcard is PR 3).
- `known_users()` and `/v1/users/` (admin, service and scoped views) hide work rows. They
  cannot be named as `user_id`, as token scopes (not even by an admin), or in `PATCH|DELETE
  /v1/users/{id}` (404).
- `POST /v1/users/` with `kind: human` creates the person's personal space.
- `registry()` carries `spaces` and `space_members` (a 60 s snapshot, for PR 3) and
  `users[*].account_type`. If the tables are missing it falls back to `{}` / `member`.

### 49.4 Schema at start (`_ensure_spaces_tables`)

At start mem0-api probes, read-only, for the 0006 objects. If any is missing, it executes
`packages/brain_core/db/migrations/0006_spaces.sql` **verbatim** in one transaction. When
`schema_migrations` exists, it records `0006_spaces` with the file's checksum, as
`migrate.py` would. On a database that already has it, only the probe runs: no `ALTER`, so
no lock. A failure is logged and retried at the next start.

