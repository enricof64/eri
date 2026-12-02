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

### 745.6 Measured with the local model (2026-12-01)

Eval set `agent-packs` (`python -m assist.eval run --set agent-packs --agent-tool-packs off|on [--agent-packs-min N]`):
each case runs AS a production agent (`as_agent`), read-only, server tools answered from fixtures, the user's real
sampling and reasoning (high), model `eri-nothink` default, 3 repetitions per case, off and on back to back. Chef,
Media, Fiscale Francia measured (the others only for the declared block).

Declared block, «ciao» (real agents, step-1 prompt tokens, off → on, `AGENT_TOOL_PACKS_MIN` 8): Chef 15 217 → 9 973,
Media 28 986 → 11 934, Fiscale Francia 11 071 → 9 025, Finance 12 365 → 9 096, Health 12 367 → 9 907, Tarot
12 159 → 8 216, Unraid 11 220 → 8 670, Viaggi 28 111 → 12 899. Agenda, Browser, Posta and Fiscale Italia (7-tool
connector) are unchanged (no connector of 8+ tools). The floor is ~10k: the agent's built-ins stay declared.
`AGENT_TOOL_PACKS_MIN` below 8 would only pack Fiscale Italia (-0.8k) at the price of a `load_tools` step on every
real turn: not worth it, left at 8. Built-ins are not packed (not needed to bring Chef from 45 to 18 tools).

| Chef + Media + Fiscale FR (off / on) | needing the connector (48 runs) | not needing it (18 runs) |
|---|---|---|
| pass rate | 87.5 % / 87.5 % | 94.4 % / 100 % |
| «I have no tool» refusals | 0 / 0 | 0 / 0 |
| `load_tools` called | 0 / 17 of 48 | 0 / 0 |
| steps per turn | 2.8 / 3.6 | 1.1 / 1.0 |
| step-1 prompt tokens | 18 353 / 10 419 | 18 451 / 10 337 |
| uncached prompt tokens (warm prefix) | 2 716 / 11 681 | 2 291 / 410 |
| turn time | 30 s / 53 s | 9.8 s / 2.9 s |

Correctness is at parity and the model never says a tool is missing. The cost is on the turns that need the
connector: the pack text (~20k tokens for Media) is new in every conversation and one more model step is needed
(Chef 13 → 24 s, Media 11 → 35 s, Fiscale FR 70 → 105 s). The eval keeps the `off` prefix warm in the slot cache
between cases, which flatters `off`: with a cold prefix both arms pay about the same final prompt (19.1k vs 19.5k
tokens). Turns that do not need the connector are much faster (-65 to -85 % time).
In 17 of 48 connector turns the model loaded the pack first; in the others it called `use_tool` straight from the
tool names in its instructions with guessed arguments (Chef 8 refused calls in 18 turns, Fiscale FR 8): the error
returns the real parameters and the retry works, one step lost. The index of an agent turn now says a tool named in
the instructions still needs `load_tools` first (`AGENT_INDEX_NOTE`, agent turns only, plain ERI unchanged): Chef
loads first in 11 of 18 turns (was 5), refused calls 8 → 6, time unchanged (23 s). One Fiscale FR turn looped on a
short tool name (`simula_micro_entreprise` without the `mcp__fisco-fr__` prefix) instead of the one it loaded.

Recommendation: do not enable by default for connector-job agents (Media, Fiscale, Chef) until the pack text is split
(sub-packs) or preloaded; it pays for agents used mostly without their connector.

### 745.7 A server tool called without its prefix (2026-12-02, SPEC §154.13)

The dispatch of an agent turn resolves a call to an offered server tool written without its `mcp__<server>__`/`oapi__<server>__` prefix when exactly ONE offered tool ends with `__<name>` (`tooling.short_name`); two matches or none leave the usual refusal. Before, ERI Fiscale Francia looped on `simula_micro_entreprise` until the loop guard stopped it (2026-12-01). It does not touch packs or `use_tool` (their own listing and refusals stay as they are).


### 745.8 Themed sub-packs for connector tools (`AGENT_TOOL_SUBPACKS`, `TOOL_SUBPACKS`) (2026-12-02)

§745.6 showed where the cost of packs is: a turn that needs the connector loads the whole connector (Media ~20k tokens,
Chef's recipe request also drags the shopping list) and, in two turns out of three, first fails a `use_tool` call made
from a tool name read in the instructions. This splits each big connector into **themed sub-packs** and fixes the
refusals. Behind its own flags, default off; everything below applies only when a turn has sub-packs.

| Variable | Values | Meaning |
|---|---|---|
| `AGENT_TOOL_SUBPACKS` | unset/`off` / `on` | sub-packs on the turns of scoped agents (needs `AGENT_TOOL_PACKS=on`) |
| `TOOL_SUBPACKS` | unset/`off` / `on` | the same split on plain ERI's connector packs (§180.13) |
| `TOOL_SUBPACKS_FILE` | path | JSON of the same shape as `assist/tools/subpacks.json`; replaces whole connectors of the built-in data |

**Grouping is data** (`assist/tools/subpacks.json`, read by `assist/tools/subpacks.py`): per connector pack id
(`api-chef`, `mcp-fisco-fr`…) an ordered list of groups `{id, index, tools[], match[], words[]}`. A tool goes to the
FIRST group whose `tools` names its short name (what follows `oapi__<slug>__`) or whose `match` regexes find it; any
tool no group takes falls in `<connector>.other` (never unreachable; a new tool of the server shows up there until the
data is updated). Data exists for Chef (recipes, cooking, food, menu, shopping, kitchen-tools), Media (requests,
search-add, downloads, library, music, books), Fiscale FR (norms, doctrine, simulations), Finance (portfolio, banking,
planning), Health (wearables, exams, medications, profile), Tarot (reference, analysis, sessions, topics, readings),
Server Ops (health, containers, host-files, network) and Viaggi (packing, sharing, places, account, trips). A
connector with no entry, or whose tools no group takes, stays one pack (§745). Checked against the live tools of the
eight connectors on 2026-12-02: 0 tools in `other`.

- Pack ids are `api-chef.recipes`; the index line of the system prompt lists the sub-packs, one line each
  (`api-chef.recipes — «ERI Chef»: find, read… (cerca_ricette, leggi_ricetta, …)`). The `AGENT_TOOL_PACKS_MIN`
  threshold counts the connector's tools (a connector below it stays declared) and is applied BEFORE the split.
- `load_tools` takes one or several sub-packs, a sub-pack by its tail (`recipes`) or by a tool's short name; the bare
  connector id answers with the list of its themes instead of loading all of them.
- The declared block and the system prompt stay a function of (agent, user, surface) only; loading never moves them.
  The «Tools enabled for this agent» line of the user message names the packs instead of every connector tool.
- **Preload**: each sub-pack has router `words` (`ricett`, `spesa`, `cottur`, `escono`…). A request that names the
  theme gets that sub-pack as the pinned block at the head of the message (as §180.13), so no `load_tools` step.
- **`use_tool` no longer refuses bare** (themed turns only): the short tool name is an alias of the full name
  (case and `-`/`_` insensitive, one match only; a typo gets a «did you mean»); a tool whose pack is not loaded loads
  it and runs when the arguments validate; with bad arguments it loads the pack and answers with the precise
  parameters AND the schema text, so the retry is right. Permissions unchanged: the alias resolves to the full name
  and `ctx.may_call` (agent list, space) is checked on it before anything is loaded or run.
- Trace/timings: `use_tool_autoloads` next to `use_tool_errors` (a bad-arguments call is still counted as an error,
  now one that hands the schema back).

Tests: `tests/test_tool_subpacks.py` (data valid and first-match, override file, flag off = §745 text byte for byte,
index and declared bytes stable across loads, recipe request preloads only recipes, one/several/tail/short-name
loads, auto-load on direct `use_tool`, alias and permissions, threshold, plain ERI switch).

#### 745.7.1 Measured with the local model (2026-12-02)

Same harness as §745.6 (`agent-packs`, `eri-nothink` with the user's reasoning, read-only, fixtures, 3 repetitions, Chef +
Media + Fiscale FR, 22 cases = 66 runs per arm), three arms run one after the other in the same session:
`off`, `on` = §745 packs (`AGENT_TOOL_PACKS=on`), `sub` = `on` + `AGENT_TOOL_SUBPACKS=on` (`--agent-subpacks on`).
The brain-assist container was redeployed twice by merges while the first attempt ran (a run killed by a restart is
discarded and repeated whole); the GPU was shared (`gpu_busy` true in all three) and a CI job loaded the CPU during
`off` and `on` (load 15-19 against 6 for `sub`), so compare the arms in order of magnitude, not to the second.

| Chef + Media + Fiscale FR (off / on / sub) | needing the connector (48 runs) | not needing it (18 runs) |
|---|---|---|
| pass rate | 87.5 % / 87.5 % / 87.5 % | 100 % / 100 % / 100 % |
| «I have no tool» refusals | 0 / 0 / 0 | 0 / 0 / 0 |
| `load_tools` called first | 0 / 22 / 1 (the router preloaded the theme) | 0 / 0 / 0 |
| steps per turn | 3.0 / 3.9 / 2.3 | 1.0 / 1.0 / 1.1 |
| step-1 prompt tokens | 18 353 / 10 228 / 12 581 | 18 451 / 10 366 / 10 138 |
| uncached prompt tokens | 3 382 / 11 301 / 4 727 | 332 / 460 / 520 |
| turn time | 38.6 s / 64.5 s / **24.8 s** | 6.2 s / 3.4 s / 4.3 s |
| `use_tool` calls that failed validation | 0 / 126 / 21 | 0 / 0 / 0 |

The 3 failing cases are the same in the three arms (chef-need6 expects `converti_forno` and the model picks
`converti_unita`; fr-need2 expects a figure the fixture does not give): not a pack effect.
Per agent, needing the connector (turn time off / on / sub): Chef 13.7 / 39.7 / 10.7 s, Media 15.0 / 50.1 / 12.1 s,
Fiscale FR 92 / 109 / 54 s. Prompt tokens per turn (all steps): 51.9k / 58.8k / 30.3k.
Failed `use_tool` calls: `on` Chef 10, Media 2, Fiscale FR 114 (two runs looped on `cerca_giurisprudenza` with 90 and
19 calls); `sub` Chef 0, Media 0, Fiscale FR 21, all in ONE run (parallel bad calls in a step, each answered with the
schema: 2 auto-loads). Refused calls with no schema handed back: 0.
Owner's Chef criterion: chef-need1 (recipe) loaded exactly `api-chef.recipes` in 3/3 runs (no shopping tool in the
prompt); chef-need4 (shopping) `api-chef.shopping`, chef-need2 (cooking) `api-chef.cooking`, media-need3
`api-media.library`; chef-need6 (oven conversion for a recipe) preloads recipes and cooking, as it should.

Recommendation: with sub-packs the cost of §745's packs on the connector turns is gone (24.8 s against 38.6 s with
the full block and 64.5 s with whole-connector packs), with the declared block 8k tokens smaller and no
`load_tools` step in the usual case. `AGENT_TOOL_SUBPACKS=on` (with `AGENT_TOOL_PACKS=on`) is the arm to enable if
packs for agents are enabled at all; plain ERI (`TOOL_SUBPACKS`) is built but not measured here. Not enabled anywhere.
