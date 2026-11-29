## 745. Tool packs for scoped agents: big connectors load on demand (AGENT_TOOL_PACKS) (2026-11-29, branch `feat/tools-offered-cache`)

The audit of 2026-11-29 reported «93 tools offered per chat turn (max 145, ~18-30k tokens), ~2 used». Measured on the
real history store (read-only, 116 recorded turns with a trace): **that figure is not plain ERI Chat.** Plain ERI
with packs (§180) offers 20-30 tools (p50 21, ~5k tokens). The 93-145 turns are **agent turns** (conversation with an
`agent_id`): 47 of the 56 chat turns with more than 40 tools, all of them the «ERI media» agent, whose list is
`oapi__media__*` and so declares the whole OpenAPI connector (~100 tools) on every turn, even for «ciao». The trace
key `tool_packs` was also misleading: it records the global flag, not whether packs applied to the turn, so agent
and Chiara turns showed up as `chat/dispatch`.

§180 keeps agents out of packs (§180.2) and §692 left «tool packs for agents» undone on purpose. This section does it
for the one case that costs: a **scoped** agent (§692) and the **MCP/OpenAPI connectors** it lists. Behind a flag,
default off.

### 745.1 Contract

| Variable | Values | Meaning |
|---|---|---|
| `AGENT_TOOL_PACKS` | unset/`off` (default) / `on` | read at every turn |
| `AGENT_TOOL_PACKS_MIN` | integer, default 8 | a connector with fewer tools stays declared |

With `on`, a turn gets packs when: the agent is scoped (`AGENT_TOOLS_MODE=scoped` and the agent has a list), the plain-ERI
flag allows packs for this user and mode `dispatch` (`TOOL_PACKS`, `TOOL_PACKS_USERS`), the surface is in
`TOOL_PACKS_SURFACES`, and it is not a consult, a closed channel profile or a work space. Then:

- every connector of the agent (its own `mcp-<slug>` / `api-<slug>` pack, §180.13) with at least `AGENT_TOOL_PACKS_MIN`
  tools leaves the declared block; `load_tools` and `use_tool` take its place (same place as in plain ERI);
- the agent's built-in tools (its list, `ALWAYS`, the general set) stay declared, as in §692;
- the system prompt gets the pack index line (`api-media — tools of «Media»: …`); the schemas reach the model as text
  (the `load_tools` result or the pinned block), exactly as §180.5; a loaded pack stays loaded for the conversation.
  No router preload for these packs unless the text names the connector (§180.13's words);
- **declared order is stable**: the declared block is a function of (agent, user, surface) only. Loading a pack never
  changes it (dispatch mode), and the text of earlier packs is never re-ordered (§180.5, replay from history).

Permissions are unchanged: the pack holds only tools `agent.allows` already let through (§692 filter), `load_tools`
and `use_tool` are admitted for an agent without being in its list, and **`use_tool` checks the inner tool against
`ctx.may_call` (agent list, space)** before running it. A tool not in the agent's list is neither in a pack nor
callable.

### 745.2 Measures (synthetic: 24 connector tools + 2 small-connector tools, an agent listing both)

| Prompt | Flag off: tools / ~tokens | Flag on: tools / ~tokens |
|---|---|---|
| «ciao», «cosa c'è di nuovo in libreria?», «cerca un film…», «grazie» (same for all) | 36 / 5 593 | 14 / 3 613 |

The 14 left are the always-on built-ins of an agent (`artifact`, `ask_user`, `python`…, ~3.6k tokens: not touched here)
plus the two dispatchers. With the real ~100-tool media connector the declared block drops by that connector's whole
weight (≈ 15-20k tokens of the 22-30k seen on 26-29/11). For a turn that does need the connector the schemas are
still paid once, as text in the conversation (≈ the old cost), then cached with the conversation.

### 745.3 Not done, on purpose / not verified

- No real model run: whether a 27B/`eri-high` agent calls `load_tools("api-media")` on its own when the request needs
  the connector (and does not answer «I have no tool for that») is **not measured**. Run the eval arms (§180.9) with an
  agent before enabling in production. The agent's instructions can name the pack.
- For an agent whose job IS the connector (media) every real turn loads the pack, so the saving is on turns that do
  not need it and in the stability of the prefix; splitting a 100-tool connector into sub-packs (search, download,
  library…) is the next step and is left out.
- Not changed: the always-on ~3.6k tokens of agent built-ins; a change of model or `reasoning_effort` between turns
  (a different alias is a different byte 0: `eri-high` vs `eri-nothink`), the consult sub-turns that alternate a
  9-tool block with the agent's, and Chiara (not in `TOOL_PACKS_USERS`, ~51 tools / 13.6k).
- Trace: `agent` (the agent id, no text) is now kept in `meta.trace`, so telemetry can tell an agent turn from a plain one.

### 745.4 Rollback

`AGENT_TOOL_PACKS=off` (or remove it) and restart brain-assist: the §692 block, byte for byte (a test compares the
declared JSON). Nothing is stored: a conversation keeps its calls and results, never the schemas; a replayed
`use_tool` of a pack no longer present is answered by the usual «unknown tool» text.

### 745.5 Tests

`tests/test_agent_tool_packs.py`: flag off byte-identical; before/after on synthetic prompts; declared tools and system
prompt byte-stable across four turns including loads; `load_tools`/`use_tool` work for an agent that does not list
them; a connector the agent does not list is neither packed nor callable; the inner check of `use_tool`; the mode
function (plain ERI, legacy agent, consult, closed, work space, user outside `TOOL_PACKS_USERS`, other surface).
