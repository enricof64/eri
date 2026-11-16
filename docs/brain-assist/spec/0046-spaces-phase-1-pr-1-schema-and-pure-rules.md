## 46. Spaces, Phase 1 PR 1: schema and pure rules (2026-10-14, branch `feat/spaces-p1-core`)

First slice of [the spaces design](../../design/spaces-and-work.md) (§9.1, PR 1;
[ADR 0002](../../adr/0002-spaces-and-native-ticketing.md)). **No endpoint, WS message,
tool or prompt changes**: nothing in brain-assist or mem0-api reads the new tables
yet, and every client sees exactly what it saw before. This section fixes the
vocabulary the next PRs build on.

### 46.1 Storage (`packages/brain_core/db/migrations/0006_spaces.sql`)

- New tables: `brain_spaces`, `brain_space_members`, `brain_projects`,
  `brain_project_links`, `brain_project_members`, `brain_space_audit` (design §2.3).
- New columns: `mcp_tokens.space_id` (nullable, NULL = not bound to a space),
  `brain_users.account_type` (`member` default, `guest` from Phase 4).
- `brain_users.kind` gains the value `work`: the registry row of a work space's
  memory scope (`w-<8 base32>`). Its agent scope is `<work scope>-agents`
  (`kind agent`, `owner_id` = the work scope).
- Backfill: one `personal:<user_id>` space per active person, the person as `owner`.
- `brain_settings` row `spaces.admin_read_all` = `{"value": bool, "source": …}`,
  written once: `true` when the registry has exactly one active administrator and
  it is a person (single-owner install), `false` otherwise (§3.3). Later edits
  come from *Sistema → Spazi* (PR 2), audited.
- Rollback: `packages/brain_core/db/rollback/0006_spaces.sql` (manual, never run
  by `migrate.py`); rehearsal on a copy of the live schema:
  `scripts/db-migration-rehearsal.sh 0006_spaces`.

### 46.2 Rules (`brain_core.scopes.spaces`, `ownership`, `resolver`)

- IDs: `personal:<uid>`, `ws_<ulid>`, `pr_<ulid>`, work scope `w-<8 base32>`.
- Roles `owner | admin | member | guest | service`; `project_scope all | selected`;
  the §3.1 matrix as capabilities (`can(membership, "tickets.write", project_id)`);
  non-members get `404 space.not_found`, members without the capability
  `403 space.forbidden` (`ensure`).
- `space_scopes(space, membership)`: in the personal space, exactly the scopes the
  caller resolves today; in a work space only `(<work scope>, <work scope>-agents)`,
  filtered by project for selected members and guests.
- **Work scopes are never merged**: `merge_scopes`, `scopes_of` (administrator
  shortcut included), `readable_of`, `writable_of`, `memberships`, `expand_scopes`
  and `Registry.merge_scopes` skip them even if a grant or group row points at
  one; `ScopeResolver.grant()` refuses them (`ScopeError`). A person's scope set
  is byte-identical before and after work scopes exist (golden test).
- `spaces_enabled(env)` reads `SPACES_ENABLED` (default **off**); `visible_spaces`
  lists only the personal space while it is off. No service reads the flag yet:
  it becomes an env var of mem0-api and brain-assist in PR 2 and PR 6.
- `admin_access(space, is_server_admin, admin_read_all)`: metadata always; with
  the setting on, read-only content access with an audit row; never write; never
  another person's *personal* space (today's rules stay).

