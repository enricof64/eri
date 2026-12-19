## 847. Project agents: the memory policy, in code (2026-12-06, branch `feat/projects-agents`)

Design: `docs/design/2026-12-05-business-projects.md` section 11. Package `brain-assist/assist/project_agents/`.
Every project has a **virtual default agent** `project:<pid>:default`: no row, no storage, so nothing to list in
the global agent selector or in the Studio. Extra (stored) agents and the consult roster are not part of this
change.

### 847.1 Contract

- `policy.decide(...)` is one pure function from (identity source, channel, conversation privacy, the speaker's
  role, installation policy) to a `TurnPolicy` (tools to declare, memory scopes to resolve). Fail closed on every
  unknown. **Interactive** = identity source `oidc` (or `device`) on channel `web|app|chat|voice`. E-mail,
  WhatsApp, webhooks, MCP/agent tokens, routines, jobs, the LAN break-glass identity and an unknown source resolve
  **no memory scope**, whatever they claim (a matching member address or number does not count).
- A conversation other members can read gets no memories at all, `family` included. `guest_readonly` and
  non-members never get personal memories.
- `policy.project_principal(p, pol)` narrows the turn's `Principal`: scopes = the speaker's own and `family` (only
  those `p` already reads), writes only to the speaker's scope, never `unrestricted`. The memory tools read only
  `p.scopes`, so a turn without memory refuses them at execution (`Principal.ensure` 403) even if a stale
  declaration reached the model. `spaces.tool_allowed` delegates to the policy's closed list when
  `Principal.project_agent` is set (new optional field).
- With memories resolved, tools that persist into project-visible storage (`artifact`, `ticket_*`, `journal_note`,
  office files) are **not declared** (fail closed; the exact-text approval preview of the design is not wired yet).
- `PROJECT_AGENT_MEMORY=caller|project_only` (default `caller`; a typo means `project_only`).
- `virtual.resolve(agent_id, caller, can_read)` re-checks `projects.read` at **every** use and answers 404 (never 403)
  for a non-member or a malformed id. `virtual.compose_prompt` orders base rules, project instructions, face guidance
  (canonical order) and the extra prompt; it never merges project content that others wrote.
- `mail.py` only fixes the shape of per-project addresses (`ProjectAddress`, a resolver whose default maps nothing);
  the e-mail channel is never interactive. It waits for the mail profiles (`683415252`).

### 847.2 Not done, on purpose

Routing project chats to the virtual agent in the live turn loop, the consult roster entry, extra agents with a
`scope`, the Agents area of the UI, and giving paired-device tokens `identity_source="device"` (until then a mobile
project chat is a project-data-only turn: fail closed).

### 847.3 Tests

`brain-assist/tests/test_project_agents.py`: the non-leak list of design 11.3 (alice and bob, private and shared
conversations, every external channel, unauthenticated identities, guest, Team policy, closed tool list, 404 on
use), prompt order, id parsing.
