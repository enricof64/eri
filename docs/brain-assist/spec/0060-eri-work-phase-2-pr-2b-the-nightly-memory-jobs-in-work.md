## 60. ERI Work, Phase 2 PR 2b: the nightly memory jobs in work spaces (2026-10-15, branch `feat/work-p2-nightly`)

[Design](../../design/work-phase2.md) §12 PR 2b (found while preparing the flip of `SPACES_ENABLED`). Modules:
`scripts/_spaces.py` (new), `scripts/consolidate.py`, `scripts/hierarchy.py`, `scripts/full-consolidation.py`,
`scripts/memory-hygiene.py`, `scripts/insights.py`; mem0-api `spaces.py` (`/v1/internal/space-scopes`) and
`server.py` (`/v1/insights` in a work space).

### 60.1 The problem

The jobs list the scopes to work on through `/v1/users`, which hides the work spaces' scopes on purpose
(§49.3), and mem0-api refuses a work scope to every caller — the service token included — without that
space's `X-Brain-Space` (§50.3). So a work space's memories got no consolidation, no L2/L3 layers, no
dedup, no hygiene and no insights.

### 60.2 How the jobs reach a work space

- `GET /v1/internal/space-scopes` (mem0-api, service credential only, `404 spaces.disabled` with the flag
  off): `{scopes: [{space_id, scope_id, agent_scope, name}]}` for the **active** work spaces. Names and ids
  only.
- `scripts/_spaces.py`: `load()` reads it (nothing on any error: spaces off, an older mem0-api — the jobs then
  run exactly as before); `acting_in(scope)` brackets the work on one scope, and while it is open every
  mem0-api request of the job carries that scope's space header (each job's auth handler asks `header()`);
  a personal scope's requests carry none, as before.
- Each job adds the work scopes (`kind: work`) after the registry's people and shared scopes:
  - `consolidate.py`: durable work facts from the space's journal and coding sessions (a work prompt:
    decisions, agreements, deadlines, roles — never private lives), stored in the space; **no** narrative
    day digest for a space;
  - `hierarchy.py`: L2 scenarios and an L3 **space profile** (projects, who does what, decisions, deadlines,
    open threads);
  - `full-consolidation.py`: dedup inside the space (direct SQL as before; its supersession trail in the
    space's journal);
  - `memory-hygiene.py`: archive pass and review inside the space;
  - `insights.py`: the space's insights (`brain_insights.user_id` = the work scope).
- Agent scopes of work spaces are not processed (their memories live in agentmemory).

### 60.3 What never leaves a space

- Reports go to the **space's** journal: the owner's personal journal and the host's notifications (e.g.
  Unraid's `notify` command) count and name personal scopes only.
- What the jobs print (their output reaches the operator's notifications) shows `[contenuto dello spazio di
  lavoro]` instead of any text of a work space.
- No LLM prompt mixes a space's memories with personal ones: one scope per prompt, as before.
- Layers and facts produced from a work space carry no project tag, so a project-scoped member does not see
  them (they summarise every project of the space).

### 60.4 Insights in a work space (decision to review)

`GET /v1/insights` and `POST /v1/insights/{id}/dismiss` with `X-Brain-Space` and `user_id` = the work scope:

- the insights are the space's; a member sees one only when **all** its evidence is visible to them — every
  whole-space member, and a project-scoped member only when every cited memory is tagged with one of their
  projects (`spaces.project_visible`); otherwise it is counted in `unresolved` and not shown;
- **dismissed per person** (`insight_dismissals.user_id` = the member, not the scope), and the cache is per
  person and project scope;
- outside the space a work scope stays unreachable (`403`), a non-member gets `404`; the personal path is
  unchanged.

Default chosen by the coordinator, open to the owner's review: insights go to the space's members who can
read the project(s) of their evidence.

### 60.5 Also fixed

`consolidate.py`'s JSON parser took an item's own empty list (`"tags": []`) for the whole answer, so a
well-formed answer whose last fact had no tags lost **every** fact (and the day digest, whose `themes` were
empty). It now needs a non-empty array; an answer that is just `[]` still means «nothing».

### 60.6 Tests

- `tests/test_nightly_spaces.py`: each job runs for real against a fake mem0-api over HTTP that enforces the
  §50.3 rule (a work scope without its header, or the header with anything else, is refused) and a fake LLM:
  the space is processed inside its space, the personal scopes never carry a header, nothing of the space
  reaches the owner's journal, the host notifications or the printed output, no prompt mixes the two; without
  work spaces the jobs do what they did before.
- `mem0-api/tests/test_nightly_spaces_api.py`: the scope listing (service only, active spaces, flag off) and
  the insights in a work space (whole-space member, project-scoped member with complete or partial evidence,
  per-person dismissal, personal path, no reach from outside).

### 60.7 Deploy note

The jobs run from the host's copy of `scripts/` (`/srv/second-brain/scripts/`): `_spaces.py` must be
copied there with the five jobs (like `_secrets.py`).

