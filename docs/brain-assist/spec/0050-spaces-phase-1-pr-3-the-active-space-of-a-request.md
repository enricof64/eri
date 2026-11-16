## 50. Spaces, Phase 1 PR 3: the active space of a request (2026-10-14, branch `feat/spaces-p1-resolution`)

[Design](../../design/spaces-and-work.md) §2.7, §9.1 PR 3, on top of §46 and §49. This PR covers
mem0-api, eri-rag-api (document search) and agentmemory-gateway. brain-assist does not use
it yet (that is PR 6).

### 50.1 Choosing the space

- **`X-Brain-Space: <space id>`** is a **selector**, never an authority. The space id is
  either `personal:<uid>` or `ws_<ulid>`. The selector is checked against the caller's
  memberships, which come from the registry snapshot (`spaces`, `space_members`, `projects`,
  refreshed every 60 s). It is resolved once per request by `brain_core.auth.ActorResolver`,
  with the rule in `brain_core.scopes.spaces.resolve_active_space`.
- **No header**, or `personal:<self>`: the personal space. The actor is the same as before
  this PR.
- **Not a member**, an unknown id, or someone else's `personal:` → `404 space.not_found`.
  This holds for administrators too: no existence oracle.
- **Token bound to a space** (`mcp_tokens.space_id`): the header can only repeat the bound
  space, otherwise `403 space.token_bound`.
- **Service credentials** (the service token, or an `all` MCP token named in
  `BRAIN_SERVICE_TOKEN_NAMES`) can select a work space without being a member. This only
  narrows what they reach: they already read every scope.
- **`SPACES_ENABLED` off**: the header is ignored. A space-bound token stops working
  (`403 space.disabled`, or «invalid» at verification).

### 50.2 Inside a work space

The `Actor` keeps `user_id` = the person, who acts and is audited. It gets:
- `space` = `{id, kind, role, bound, projects}`;
- `scopes` and `write_scopes` = the space's scopes only: the work scope and its
  `-agents` scope;
- `is_admin = False`;
- `data_user` = the work scope. This is the default `user_id` of every data route.

Consequences:
- Naming a personal scope, a household group or another space → 403.
- Owner-only personal integrations (`require_owner`: SiYuan, projects, transformations…) →
  `403 space.personal_only`.
- Writes without `user_id` land in the work scope.
- Members with `project_scope = selected` are **fail-closed** on the data routes of mem0-api
  and rag-api (`403 space.project_scoped`). Reads filtered by project are a later PR. The
  pure rule `spaces.project_visible` is unit-tested.
- `/v1/me` and token listings add `space` (additive).

### 50.3 Outside a work space

`Actor.deny` holds every work-space scope (work scopes and their agent scopes) except those
of the active space. `allows` / `can_write` / `ensure_scope` refuse them **before** any
shortcut. So a person, an administrator, an `all` token or the service token cannot reach
work data by naming its scope; `_clamp_users` applies the same rule to fan-outs.

### 50.4 Tokens bound to one space

- **Minting**: `POST /v1/mcp-tokens/` with `{name, space_id}`. The default is the request's
  active work space.
  - The caller must be a member. Project-scoped members are refused (`space.project_scoped`)
    for now.
  - `user_scope` = the space's readable scopes, `created_by` = the person, `space_id` stored.
  - It cannot be combined with `agent` / `user_scope` (`422 token.space_exclusive`).
  - A bound token cannot mint tokens (`403 token.bound_cannot_mint`).
  - Flag off → `404 spaces.disabled`.
- **Verification** (mem0-api `verify`, rag-api `_verify_mcp`) returns `space_id` and
  `created_by`. The scopes are recomputed from the **current** membership: a person removed
  from the space loses their tokens at once, within the 60 s caches. Unbound tokens:
  unchanged.
- `GET /v1/mcp-tokens/` adds `space_id` only on bound tokens.

### 50.5 agentmemory

`GET /v1/memory-access/agent-namespaces`:
- **In a work space**: `read`/`write`/`default` = that space's agent scope only. Never a
  wildcard, whoever the caller is.
- **`blocked`**: the work-space agent namespaces the caller may never touch. The key is
  present **only when some exist**.

The gateway:
- forwards `X-Brain-Space` to that call, which is part of its cache key, and never upstream;
- refuses `blocked` names (`403 agent.scope_denied`);
- filters them out of unfiltered `sessions`/`observations`/`memories` lists;
- while any exist, closes the unfilterable wildcard endpoints (search without a namespace,
  graph, export…) with `403 agent.space_isolation`.

On an install without work spaces nothing changes. `/healthz` is untouched.

### 50.6 Zero change without the header

A golden test compares the responses of main (7 callers × 7 endpoints) on this branch. With
the flag on or off, and with or without work rows in the registry, they are unchanged
except for the additive keys of §49 and the optional `blocked`. With no work rows, the actor
built by the resolver equals main's field by field.

