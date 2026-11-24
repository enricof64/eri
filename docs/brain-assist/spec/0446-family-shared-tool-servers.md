## 446. Shared tool servers reach group members; per-person servers are shared on publish (2026-11-24, branch `feat/family-shared-servers`)

### Problem

`registry.owners_for(p)` took the shared groups from `history.cached_access(p).groups`, which reads `memberships`
from the registry as seen with the service token. mem0-api returns `memberships` only for the caller's own row, so
for every user but the service-token user the groups were empty: a server owned by `family` was invisible to Chiara.

### Decision

1. `owners_for` = own id + groups from `cached_access` + every entry of `p.scopes` (already expanded from the
   token) whose registry `kind` is `shared`. A group never in the scopes never appears; a non-shared scope is
   ignored; work-space principals are unchanged. Conversation/history visibility is NOT changed.
2. Studio / «Ready agents» / catalogue already decide via `owners_for` (`catalog.servers_of`, `routes._servers_of`),
   so they follow. `requires[]` server entries gain `connector` (e.g. `mealie`) when the server acts on a personal
   account (`MCP_USER_CONNECTORS`): the server is present (`ok: true`), the person still has to link that connector.
   Whether they did is not probed here.
3. Templates carry `per_person: True` (default False), the single source of truth: `eri-chef`, `eri-finance`,
   `eri-health`, `eri-tarot` (their backends take the caller's identity and personal tokens on each request).
   `templates.per_person(server)`.
4. Publishing (create or patch with `visibility: everyone`, catalogue on): the response gets
   `publish: {group, shared, pending, admin_only}`.
   - per-person servers the admin owns personally are moved to the admin's shared group (`family` if a member,
     else the first) **by default** (opt-out with `share_servers: false`); then they are listed in `pending`
     and the UI asks for the explicit yes.
   - any other server the admin owns (unraid, server-ops, custom, remote) is never moved and is listed in
     `admin_only` («uses administrator tools: it will not work for the others»). Same when there is no group.
   - agents installed from the Hub by a non-admin: nothing is shared; the server stays theirs.

### Tests

`tests/test_family_servers.py`.
