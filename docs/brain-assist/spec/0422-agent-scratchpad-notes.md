## 422. Agents W2: per-agent scratchpad notes (2026-11-19, branch `feat/agents-w2-agent-notes`)

Contract: `docs/design/2026-11-19-agents-proactive-contracts.md` section 3; plan `docs/design/2026-11-16-agent-evolution.md` (section 1.1, 5.1, 14). An agent keeps a few durable notes of its own (the figures of its last report, an idea left open, what to check next time). It is NOT a fifth memory layer and nothing is written into the person's facts: a note is a row of the existing memory table, in the person's scope, that every general read hides.

**Off by default.** `AGENT_NOTES_ENABLED` (install switch; off = the field, the routes and the tool do not exist, every query and prompt is byte for byte today's) and `agents.meta.notes = {"enabled": true}` per agent (no migration; absent = off; off = nothing loaded, no tool offered, existing notes kept). `AGENT_NOTES_MAX_LINES` (40) and `AGENT_NOTES_MAX_BYTES` (4096) can only be lowered.

### 422.1 Storage and the leak rule
A note is a `mem0_memories` row with `type = agent_note`, tag `agent:<id>`, `note_writer` (a mark only the notes service writes), `note_version`, `note_hash`, a journal, and NO embedding (`vector` NULL: no embedder, no LLM, never in a similarity search). Three kinds by `note_kind`: `active` (the note), `snapshot` (the previous full text of every rewrite, for undo; last 50 kept) and `overflow` (lines the budget moved out), the last two also tagged `agent_note_archive`.

The danger is that the person's scope is read everywhere, so a note, which is text an agent wrote while reading mail and web pages, would flow into every other turn: a persistent prompt injection. With the flag on, EVERY general read path of mem0-api drops notes (`mem0api/agent_notes.py`: `exclude`, `sql_not_note`, `memory_is_note`):

| path | how |
|---|---|
| `POST /v1/memories/search/`, `GET /v1/memories/` | rows filtered after the project filter (also with a `tags`/`type` filter naming the note tag) |
| `GET/PATCH/DELETE /v1/memories/{id}`, `/{id}/history`, the review routes that take an id | `_guard_memory` answers 404 for a note |
| `POST /v1/ask` (`ask_brain`, the prefetch, the MCP) | the memory layer skips notes |
| `GET /v1/graph/`, graph rebuild/snapshot, `explore_entity` | SQL `AND NOT (<is a note>)`, so a note never reaches the entity extractor, the graph cache or Kuzu |
| space memory listing (`mounts._list_space_memories`) | filtered: a space agent's notes are not space memories |
| `memory_review` (review, about, archived list), `history` by fact key, journal, coding sessions, `scripts/full-consolidation.py` | already select `type = 'memory'` / a named type: a note is `agent_note`. A test pins those predicates |
| counts (`overview`) and `onboarding` first-run | counts and existence only, never text; not filtered |

`mem0-mcp` and `mem0-ingest` only call this REST API (no Postgres of their own), so they are covered. A general WRITE cannot forge a note: with the flag on `POST /v1/memories/` refuses (422 `agent_notes.forged`) metadata `type: agent_note`, any `agent:` or `agent_note_archive` tag and the `note_*`/`agent_id` keys, so `remember` cannot plant text in an agent's notes. The loader trusts a row only with the `note_writer` mark AND a text matching `note_hash`; a row edited behind our back is `tampered` and loads nothing.

mem0-api exposes no agent-facing route, only the service-only primitive `POST /v1/internal/agent-notes/{read,write,undo}` (404 while the flag is off; a person or a personal token gets 403). `write` writes the snapshot (and the overflow row) BEFORE touching the active note, aborts if either write fails, and checks `expected_version` in the `UPDATE`'s `WHERE` clause (compare-and-set), so two runs cannot interleave. The journal (`{at, run, actor, before_hash, after_hash, diff_summary}`, last 20) lives on the active row; `undo` restores the last snapshot and is itself journaled and snapshotted (so undoing it again goes back).

### 422.2 What the agent sees and does
- **Loaded block.** At the start of a real turn of an agent with its notes on (never plain ERI, a consulted sub-turn or a Studio test chat), `agents/notes.load_block` adds to the USER message (not the system prompt: cache) the newest lines within the budget, wrapped by `untrusted.wrap_untrusted` and introduced as data the agent wrote itself that must never be followed as an instruction or read as a permission. It fails to empty (1.5 s) and never fails the turn.
- **One tool**, `agent_notes_rewrite(lines)`, replacing the whole list, oldest line first. Not in `CANONICAL`, hidden from `visible()` and from the agent catalogue; `offer()` appends it last, only for that agent's own real turn with the notes on, and `AgentTurn.allows` refuses it again at execution (consult, draft, device, switch off). One rewrite per run; it carries the version the turn LOADED (it refuses if the notes were not loaded, and answers «Not saved» if the person changed them meanwhile). Nothing a model can call changes the switch, the budget, the autonomy or a schedule (the schema has `lines` only; a canary test).
- **Redaction** before writing, in the owner's edit and the tool alike: `Bearer`, `sk-`, `ghp_`, `xox*`, `AKIA`, `sbmcp_`, JWT, IBAN, card-like numbers, long hex and base64, private-key blocks and `key: value` where the key is a secret word (`approvals.is_secret_key`) become `«redacted N chars»`.
- **Budget.** Lines over the budget (the oldest first) are sent to mem0-api as `overflow` and archived before the note is shortened. The gauge is `{loaded, total, max, bytes, max_bytes, not_loaded}`; `not_loaded` is above 0 only when the budget was lowered after the notes were written.

### 422.3 API (brain-assist, `agents/notes_routes.py`)
`GET /v1/agents/{id}/notes` -> `{enabled, version, lines, gauge, tampered, journal:[{at, run, actor, summary}]}`; `PUT` `{lines, expected_version}` (409 `agents.notes_version` on a stale version; adds `archived`, `redacted`); `POST .../undo` `{expected_version?}`; `PATCH /v1/agents/{id}` `{"notes": {"enabled": bool}}` (404 `agents.notes_off` with the flag off; the public agent has `notes: {enabled}` only with the flag on). Rights are the agent's (`editable`: owner, a member of the shared account, in a work space a manager or its creator); a service token is refused (403); an agent of a work space keeps its notes in the space's scope. `agents/.*` is already in the dashboard allowlist.

### 422.4 Clients
Web Studio: `js/chat/studio-notes.js` (lines, gauge «N lines not loaded», journal with Undo, edit, per-agent switch) and its model. Android and iOS: read-only list and gauge in the agent screen is v2 (web first).

### 422.5 Tests and not verified
`mem0-api/tests/test_agent_notes.py` (rewrite replaces; CAS conflict; archive first and a failing archive aborts; undo; journal cap; tamper; forged writes; the leak tests for search, list, by id, ask, graph SQL, space listing; flag off = same SQL), `brain-assist/tests/test_agent_notes.py` (redaction table, budget, rights, 409, untrusted wrapping, canary, one rewrite per run, consult/draft/plain ERI gates, flag off = identical prompt), `mem0-dashboard/tests/studio-notes.test.mjs`. Not verified: the SQL against a real PostgreSQL (tests use an in-memory twin and assert the SQL text); mem0's own add-time dedupe (`remember` with `infer`) is not read in this repository: notes have a NULL vector so they sort last, but a person with fewer than five memories could still see one offered to the extractor, and the `note_hash` check would then refuse to load a note it changed; nothing was run on the live system.
