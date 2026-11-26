## 650. The approval continuation keeps the agent's shared tool servers

### 650.1 Bug
2026-11-26, conversation `cce0106c`: after three approved `media.aggiungi_film` the automatic continuation (§26.5, §45) told the user «il mio agente Media ora ha solo ask_brain e web_search — gli strumenti Radarr non sono collegati». False: the server answers and the normal turns had its 90 tools.

### 650.2 Cause
`autoresume._start` runs the turn as a bare owner principal (`scopes = (owner,)`). `mcp_client.owners_for` only adds the shared groups found in `p.scopes`, so the «Media Library» server, owned by the shared account `family`, was not even looked up: `tools_offered: 9` (the built-in `AUTORESUME_TOOLS`), and the agent's «Tools enabled» line listed only `ask_brain` and `web_search`. Servers owned by the person themselves (the case of the earlier tests) were fine.

### 650.3 Fix
- `autoresume._with_groups`: the continuation's principal is the owner plus the shared groups they are a member of (registry, re-read at the turn; same rule as `auth.current_scope`). Nothing else widens; registry down = owner alone, as before. Work-space continuations are unchanged (rebuilt by `spaces`).
- Guard: an automatic continuation of an agent carries `agents.RESUME_TOOLS_NOTE` after the agent block: the tools listed are the only ones of this step, never say a tool is missing/disconnected, say it is not available in this automatic step and to ask again. The tool packs (`load_tools`, `INDEX_HEAD`) are off for agents and closed profiles, so the note does not mention `load_tools`.

### 650.4 Tests
`tests/test_agent_resume.py`: `test_resume_keeps_the_tools_of_a_shared_servers` (server owned by `household`, both fixture agents; failed before the fix) and `test_continuation_tells_the_model_not_to_call_a_tool_missing`.
