## 66. ERI Work, Phase 2 PR 7: the agents' door to tickets, with a policy and approvals (2026-10-15, branch `feat/work-p2-agent-gateway`)

[Design](../../design/work-phase2.md) §8.2–§8.3, §12 PR 7. Module: brain-assist `tickets/agent_gateway.py`. The MCP tools of
eri-coding-mcp (PR 8) call these routes; any agent with a space token can.

### 66.1 Who

Only an MCP token **bound to a work space** (§50.4), optionally to one project and capabilities (§65), verified by mem0-api
(60 s cache, fail-closed). A personal token → `403 agent.space_token_required`. The token's **person** (`created_by`) acts,
as themselves, on mem0-api's internal ticket routes (`as_user`, `via=mcp:<token name>`, recorded in the ticket events): their
membership, project scope and capabilities decide. The gateway adds the token's limits: a project-bound token sees and
writes only its project (`404` otherwise); capabilities `tickets.read` / `tickets.write` (`403 token.capability`).

### 66.2 Routes (`/v1/work/agent/…`)

| Route | Operation |
|---|---|
| `GET context` | the space, the person, the token's project and capabilities, the policy, the projects (the bound one only) |
| `GET tickets?project=&status=&category=&assignee=me&label=&type=&q=&open=&limit=&cursor=` | read |
| `GET tickets/{ref}` | read |
| `POST tickets {project, title, body?, type?, priority?, labels?, assignee?, due?}` | `create` (+ `assign_others` when assigning someone else) |
| `POST tickets/{ref}/comments {body}` | `comment` |
| `POST tickets/{ref}/claim` | `claim`: assign to the person and move to the first `started` status |
| `POST tickets/{ref}/transition {status}` | `transition`, or `close` into done/cancelled |
| `PATCH tickets/{ref} {title?, body?, priority?, labels?, assignee?, due?, type?}` | `edit_own` (the person reported it or is assigned) or `edit_others` (+ `assign_others`) |
| `POST tickets/{ref}/links {kind: pr\|commit\|branch\|url, ref}` | `link` |
| `GET approvals/{id}?wait=≤60` | where an approval asked by this token's person stands (long-poll) |

Edits carry the ticket's version read by the gateway (a concurrent change fails). Deleting, moving, workflow and labels are
not exposed.

### 66.3 The policy and the approvals

Per space, `allow · approve · deny` for each operation (`read`: `allow · deny`) and `max_writes_10m`. Defaults: everything
`allow` except `close`, `edit_others`, `assign_others` → `approve`; `max_writes_10m` 20 (0 = no limit).

- `allow`: done now. `deny`: `403 agent.denied`. A write beyond `max_writes_10m` from one token in ten minutes → `approve`.
- `approve`: an approval of kind `tickets` for the token's person in the space (§54.5: the push, the nonce, their phone)
  with the operation **frozen** (method, path, body); the answer is `200 {status: approval_pending, approval_id}`. When
  they approve, the executor re-checks the membership (`space.member_gone`) and runs exactly that operation as them; a
  ticket changed meanwhile fails («il ticket è cambiato nel frattempo»).
- `GET · PUT /v1/app/spaces/{sid}/agent-policy` (in that space): members read it (`can_edit`), owners/admins write it
  (`422 agent.bad_policy` for unknown keys or values). Stored in `agent_policy.sqlite` next to the history.

### 66.4 Tests

`tests/test_agent_gateway.py`: only space tokens; reads and allowed writes as the person with `via`; close and editing
another's ticket wait for an approval with the frozen operation; the executor runs it, fails on a conflict and when the
person left; deny and burst; project binding and capabilities; the policy routes; `decide`.

