## 447. Studio: share an agent with chosen people, and the state of the services it uses (2026-11-24, branch `feat/studio-share`)

### Problem

The administrator could only publish an agent to «everyone» (SPEC 444) or keep it private, and the services it uses were moved to the shared group only when they were per-person (SPEC 446). Two cases were missing: sharing with some persons only, and a server that is not per-person but works on the administrator's own access (Radarr/Sonarr/Jellyfin keys of the house).

### Decision

#### Visibility `people`

- `visibility`: `private` | `everyone` | `people`. The persons are `meta.shared_with` (list of registry user ids; no schema migration: `meta` is already JSON and `visibility` a free text column, so existing databases are untouched). An older build reading a `people` row sees a non-public agent: it fails closed.
- Needs `AGENT_CATALOG=1` and a personal agent (422 `agents.share_people_unavailable` otherwise). `guard_publish` is extended: only an administrator publishes or changes the audience (403 `agents.publish_admin_only`); `shared_with` must be non-empty (422 `agents.share_people_empty`) and made of active human users other than the owner (422 `agents.share_people_invalid`); knowledge and own notes are refused as for `everyone`. Leaving `people` drops `shared_with`.
- Enforced where `everyone` was: `service.can_use` (a person not listed gets 404 by id, never 403), `store.list(viewer=…)` (roster, catalogue `GET /v1/agents/catalog`, consult/delegation, agenda lookup), `POST /v1/agents/{id}/add`, `origin` = `published`. Backup/restore keeps the row's `meta` (trash) or the existing one (version restore, import overwrite); an import copy is private. `shared_with` is returned only to the editors.
- Body: `shared_with: [ids]`, `share_household: [slugs]` on `POST`/`PATCH /v1/agents`.

#### Services (tool servers) of a shared agent

Per server the administrator owns personally (`publish.servers[]`, and `POST /v1/agents/share-plan {tools, shared_with}` which changes nothing and also lists the choosable `people`; administrator only):

1. `per_person` (template flag, SPEC 446): moved to the shared group automatically (opt-out `share_servers: false`).
2. `household_unmarked` → `household`: a server that is NOT per-person and runs on the administrator's own access. It is moved only after an explicit confirmation: its slug in `share_household` («the people you share with will use YOUR access on this service»). The server is then marked `share_mode = 'household'` (column on `mcp_servers`, added in place) and later publishes move it without asking again. Never without the slug; unconfirmed ones are listed in `household_pending`.
3. `admin_only`: `unraid`, `server-ops` and anything with `share_mode = 'admin_only'` (settable with `PATCH /v1/mcp/servers/{id} {share_mode: "admin_only"|"none"}`; `household` is NOT settable there). Hard refusal: a slug asked in `share_household` is reported in `refused`, nothing moves, nothing is marked.

With `people`, servers go to the administrator's shared group only if EVERY chosen person is a member of it (registry `memberships`, or the group's `members`); otherwise nothing moves, `not_members` lists who and `held` the servers left as they are. No widening beyond the chosen people.

`publish` = `{group, shared, pending, household_pending, admin_only, refused, held, not_members, servers}`.

#### Web

Studio → agent → Visibility: third option «Only chosen people», checkbox list of people, and per service a state badge with its action (automatic / «Share as it is» with a confirmation dialog / administrator only). After saving, what did not happen is toasted. Mobile app: untouched.

### Tests

`brain-assist/tests/test_share_people.py`; `mem0-dashboard/tests/agents.test.mjs`.

### Limits

Restoring an old version can bring back `visibility: people` without the guard (same limit as 444.7). Membership of OTHER persons is NOT read from the registry brain-assist sees (scoped: no `memberships` for others). The proof is mem0-api's service-only `GET /v1/internal/groups/{group}/members` (the `member` grants plus `brain_user_groups`, active humans; `require_service`: never a person, never the admin token), fetched by brain-assist (`brain.group_members`) before each publish/plan. If it cannot be read (route missing, token refused, mem0-api down) nobody is proven a member and the servers stay with the administrator (fail closed). Tests: `mem0-api/tests/test_isolation.py::test_group_members_route`, `brain-assist/tests/test_share_people.py`.

#### Update (SPEC 465)

The Studio editor, publishing and sharing screens are shared Compose (`core/chatui`) and run on iOS too; the tool sources and skills tabs stay Android and web.
