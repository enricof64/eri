## 692. Agent turns declare only their own tools (AGENT_TOOLS_MODE) (2026-11-27, branch `feat/agent-scoped-tools`)

An agent turn used to declare to the model the **whole tool block of the role** (plus the agent's own MCP/OpenAPI
servers) and apply the agent's list only when a call was executed (§17.3). This section adds the flag
`AGENT_TOOLS_MODE` (`legacy` | `scoped`, default **`legacy`**): in `scoped` the turn declares only what the agent
may call, and the execution check stays. It **reverses the decision of §17.3 for the declared block**, behind the
flag; nothing changes until the flag is turned on at deploy. Not done, on purpose: tool packs for agents (§180
stays plain-ERI only), narrowing a wildcard such as `oapi__media__*` (the agent's author owns that list), any
change to who may use which agent.

### 692.1 Decision and why §17.3's reason no longer holds

§17.3 kept the role's block byte-identical for every agent so that all agents on the same model shared one cached
prefix (measured 2026-10-07 on 17 tools: a 3-tool subset was a cold 1939 ms against 381 ms). That measurement was
made on a 3.4k-token block. Today the block is ~18-20k tokens for 93-99 built-in tools and an agent that names an
agent-only server adds its tools: 136-145 tools, ~29-32k tokens (audit 2026-11-27, measured on real turns: first
step prompt 39-56k tokens, 59-104 s to the first token on a cold cache, prefill ~540-790 tok/s). The sharing the
old decision protected is also mostly not happening: 13 of 17 agent turns of 26/11 found an empty cache (agent
turns alternate with the automatic continuation, which has a 9-tool block, and every auxiliary call - titles,
end-of-conversation memory, condensation, triage - goes through the same 2 slots). A smaller block is cheaper to
prefill cold and leaves the 27B fewer distractors. The list stays enforced at execution, so scoping cannot widen
what an agent can do.

### 692.2 The flag, and rollback

| Variable | Values | Meaning |
|---|---|---|
| `AGENT_TOOLS_MODE` | `legacy` (default, also unset, empty or any unknown value) / `scoped` | read at every turn, no cache: a restart of brain-assist applies a change |
| `AGENT_GENERAL_TOOLS` | unset = the default set (§692.4); comma list; empty = none | the tools every agent with a list may call in `scoped`; an override is cut to `egress.PUBLIC_TOOLS`, so a writing, sending or home tool cannot be made general |

- `legacy` is the code path of before, **byte for byte**: same `tools`, same system prompt, same agent line in the
  user message. Tests compare the declared JSON of an agent turn with that of plain ERI (§692.6).
- **Rollback** = set `AGENT_TOOLS_MODE=legacy` (or remove it) and restart brain-assist. Nothing is stored: not in
  the agents database, not in the history (a conversation stores calls and results, never the declared schemas),
  not in the conversation binding. Conversations that already contain calls of tools that a later turn no longer
  declares still render (the template prints any tool call, §180). The pre-switch compose and `agents.sqlite`
  backup of 2026-11-27 are kept on the server outside the repository.
- `AGENT_GENERAL_TOOLS=cerca_wiki,leggi_wiki` drops `web_search` from the general set (§692.4); `AGENT_GENERAL_TOOLS=` (empty) makes `scoped` a pure refactor with zero change of capability: the agent may
  call exactly what it could call before, only the unusable rest is no longer declared.

### 692.3 What `scoped` declares

Only for a turn with an agent that **has a list** (`tools` not null; a null list means «every tool of the role» and
keeps the whole block), on an open tool profile (`allowed_tools` None: not for a channel's closed profile, a
scheduled run or the automatic continuation, which already have their own closed lists):

- built-in tools: the role's block filtered by `AgentTurn.allows` - the agent's list, `ALWAYS` (§17 output
  channels, `python`) and the general set - **in the role's order** (a stable subsequence of `CANONICAL` and of the
  per-client offers), so the same agent gets the same bytes on every turn: no timestamp, no id, no per-turn state
  in a schema;
- MCP/OpenAPI tools: only those the list names (`mcp_tools_for(p, agent.tools)`, the same selector matching as the
  allowlist, then `allows`); ERI's offered connectors that the agent does not list are no longer declared;
- phone actions (`device_tools`): only `device:<name>` the agent lists; ticket, GitHub, code and `project_files`
  offers: only if `allows`;
- a **consulted** agent (§117) loses what a consult may not use: `ask_user`, `artifact`, `convert_file`,
  `create_office_file`, `timer`, `follow_up`, `piano_lavoro`, `mostra_ui`, `save_skill`, `consult_agent` and every
  phone action are no longer declared (before: declared and refused). Its block is now its own, no longer ERI's
  turn block (the line «same cached prefix as ERI's turn» of §117 holds in `legacy` only).

Only the *declared* block is limited to open profiles; `allows` (and so the general set) applies at execution wherever an agent runs in `scoped`, schedules and the automatic continuation included - harmless with the default, which is read-only and offline.

The system prompt is built from what is offered (abilities, tool notes), so in `scoped` it differs from plain ERI's
too; it is constant per agent. The agent line of the user message («Tools enabled for this agent: ...») lists the
declared tools, general ones included. Enforcement: `AgentTurn.allows` is the single check, before and after.

### 692.4 The general set (ALWAYS stays; what is added, from the data)

`ALWAYS` (§17: `artifact`, `convert_file`, `create_office_file`, `ask_user`, `load_skill`, `timer`, `follow_up`,
`piano_lavoro`, `mostra_ui`, `save_skill`, `python`) is unchanged and is the floor: ~3.5k tokens on a chat client.
The default **general set added in `scoped`** is `web_search` + `cerca_wiki` + `leggi_wiki` (~0.4k tokens in all: 104
measured for `web_search`, the wiki pair estimated, its schemas exist only where Kiwix is configured; the set only
ever intersects what the role offers). `web_search` is there by an admin decision of 2026-11-27 (see the risk below).

Data (read-only; counts and tool names only). Agents: 11 not archived, lists of 6-22 entries (median 12). Turns:
only 4 agents have conversations, 303 assistant messages in all; the persistent turn trace has 51 turns, all of one
agent. **Refusals cannot be counted**: `tool.not_offered` is written to the container log only (211 lines kept, 0
refusals in them) and the history keeps only the tools that ran. The measure to add before drawing more
conclusions is part of the rollout (§692.7).

| Tool | Agents listing it (of 11) | Agent messages using it (of 303) | Schema tokens (est.) | Effects | Decision |
|---|---|---|---|---|---|
| `ask_user` | 10 | 6 | 264 | none (a card) | ALWAYS already |
| `web_search` | 8 | 5 | 104 | none, but the query leaves the server | **general** (admin decision, risk below) |
| `ask_brain` | 8 | 1 | 119 | reads personal data | not general |
| `remember` | 8 | 0 | 151 | **writes** memory | not general |
| `read_url` | 7 | 1 | 89 | egress tool (`egress.EGRESS_TOOLS`) | not general |
| `cerca_wiki` / `leggi_wiki` | 5 / 5 | 1 / 0 | ~150 / ~150 (est.) | none, offline, public | **general** |
| `journal_note` | 3 | 0 | 71 | **writes** | not general |
| `weather` | 2 | 0 | 145 | none, uses a location | not general (rare) |
| `timer` / `follow_up` / `artifact` | 1 / 0 / 0 (ALWAYS) | 3 / 1 / 1 | 222 / n.a. / 832 | cards, a later check | ALWAYS already |
| `python` | 0 (ALWAYS) | 0 | 326 | none (no network) | ALWAYS already |
| `load_tools` / `use_tool` | n.a. | n.a. | 116 / 104 | - | not applicable: packs are off for agents (`packs.mode_for`) |
| `consult_agent` | n.a. | n.a. | 409 | calls another agent | per-agent opt-in (`meta.can_consult`), not general |
| `agent_notes_rewrite` | n.a. | n.a. | 182 | the agent's own notes | `allows` decides (that agent's own turns, notes on) |
| date and time | no tool exists | - | - | - | already in the user message's context block |

Reasoning: (1) in `legacy` a call outside the list is refused, so scoping alone removes no capability; whatever is
added to the general set is a **widening**, and the data show no need for one: in the 303 messages no agent called,
outside its list, a tool that still exists and is not already in `ALWAYS` (the outside-list calls found are tool
names retired since, from an older version of the media agent). (2) The list is also a permission boundary set by its author, and `web_search` widens it. The three agents with no
`web_search` (the `mail_*`, `agenda_brief` and `mcp__tarot__*` ones) are exactly the ones that read private data.
**Risk, stated plainly:** with prompt injection in a mail, a calendar entry or a note, the model can put what it read
into a search query. The query goes to SearXNG (self-hosted), which forwards it to the external search engines. How
the code classifies and mitigates it today: `web_search` is in `egress.PUBLIC_TOOLS`, **not** in `EGRESS_TOOLS`
(only `read_url` and the browser are), so the unattended-run policy already keeps it next to private tools while it
removes `read_url`; in an interactive turn the person sees every step, and writes still need their confirmation;
the declared tools stay enforced at execution. What does **not** exist: no redaction of the query, no taint tracking
(that is item 9 of the 2026-11-27 audit, not built) and no per-agent approval of a search. So `scoped` with the
default set lets the private-data agents leak through a query, where `legacy` refused the call. `read_url`
(an arbitrary URL), `ask_brain` (a different data scope than the author chose), `remember` and `journal_note`
(writes) stay out; none of the general tools writes, sends, controls the home or touches money. (3) The wiki pair is
read-only, offline and public, and 5 of 11 authors list it. **To take `web_search` out with one variable:**
`AGENT_GENERAL_TOOLS=cerca_wiki,leggi_wiki` (then `scoped` has no new outbound path); `AGENT_GENERAL_TOOLS=` leaves
only `ALWAYS` (zero change of capability).

### 692.5 Cost: tokens per agent (estimate) and the cache

Estimated declared tokens of an agent turn on a chat client, from the real lists (names only), the schema sizes of
the registry and the cached tool lists of its connectors; ALWAYS = ~3.5k floor; wiki pair +~0.3k where not listed.
Legacy = the role's block (~18-20k, audit) plus the agent's connectors.

| Agent (by main selector) | List entries | Connector tools declared | `legacy` (tokens) | `scoped` (tokens) |
|---|---|---|---|---|
| `mail_*` | 11 | 0 | ~18-20k | ~5.5k |
| `browser_*` | 14 | 0 | ~18-20k | ~5.3k |
| `mcp__fisco__*` | 6 | 7 | ~19-21k | ~5.2k |
| `agenda_brief`, `calendar_*` | 22 | 2 | ~19-21k | ~7.0k |
| `mcp__tarot__*` | 13 | 30 | ~23-25k | ~8.5k |
| `mcp__server-ops__*` | 7 | 22 | ~23-25k | ~8.4k |
| `oapi__health__*` | 12 | 14 | ~22-24k | ~8.8k |
| `oapi__finance__*` | 8 | 22 | ~23-25k | ~9.5k |
| `oapi__chef__*` | 10 | 29 | ~25-27k | ~11.7k |
| `oapi__trip__*` | 22 | 100 | ~38-40k | ~25.7k |
| `oapi__media__*` | 6 | 90 | ~39-41k | ~25.8k |

(`legacy` for the last two matches the 29-32k «tools» + prompt measured by the audit; rows are estimates, to be
replaced by the trace numbers of §692.7.) The two largest agents stay big because one wildcard
(`oapi__media__*`, `oapi__trip__*`) names ~90-100 tools: scoping cannot help there, narrowing the list or loading a
connector's tools on demand is the next step and is not part of this change.

**Cache.** `scoped` makes **one tool prefix per agent** (and per client class and model alias, as today's prefix
already is): 11 prefixes for 11 agents, plus plain ERI's. Each is constant for that agent between turns (same
bytes while its list, its connectors and the role's offers do not change; editing an agent's list, or connecting a
server the list names, changes its prefix once). The cost is the loss of what §17.3 protected: in `legacy`, agents
on the same model alias and plain chat without packs share one tool block and system prompt, so a warm slot serves
any of them; in `scoped` an agent never reuses another's prefix. The server has 2 slots (`kv-unified`, ctx 140032)
and the audit measured 13 of 17 agent turns cold in `legacy`, so the sharing was rarely there to be used; a cold
prefill is now ~5-12k tokens (7-22 s at the measured 540-790 tok/s) instead of 25-32k+ (40-60 s) for most agents.
Where it can be worse: someone who alternates quickly between two agents with a warm slot each and long idle
periods no longer gets a hit on ~19k shared tokens from the other agent. The measure is in §692.7. The
continuation after an approval keeps its own 9-tool block (a third prefix in the conversation), unchanged.

### 692.6 Tests and what is verified

`brain-assist/tests/test_agent_scoped_tools.py` (+ one case in `test_mcp.py`), fictional users and agents:
the flag parses to `legacy` for anything but `scoped`; **`legacy` (unset or explicit) declares byte-for-byte the
plain block and the same system prompt and agent line** (existing golden of §17.3 kept untouched in the default);
`scoped` declares a subset of list + `ALWAYS` + general, in the role's order, constant for one agent across
conversations and different between agents, with no key but `type`/`function`; a null list keeps the block; an
empty list leaves `ALWAYS` + general; an empty `AGENT_GENERAL_TOOLS` removes the general set; calls outside the
list are refused in both modes, a general tool runs in `scoped` and is refused in `legacy`; phone actions and MCP
tools the list does not name are not declared in `scoped`; a consulted agent's block excludes what a consult may not
use. Not verified here: the numbers of §692.5 are estimates; no real model, no cold-cache timing, CI is Python 3.14
and the run was 3.12.

### 692.7 Turn-on plan (deploy, not part of this change)

1. Set `AGENT_TOOLS_MODE: scoped` in brain-assist's environment (compose), leave `AGENT_GENERAL_TOOLS` unset, deploy.
   First cold prefix per agent; one conversation per agent to warm and to smoke-test each of the 11 with a typical
   request.
2. Baseline before (two weeks of history) and after, from the turn trace (`meta.trace.llm`) and `timings`:
   first-step `prompt_tokens`, `tools_offered` length, first-token latency on a cold and on a warm cache (the
   audit's telemetry item adds `prefix_fp` to the trace; with it the cause of a cold turn can be told apart), and the
   cache ratio per agent turn.
3. Count refusals: add the `tool=... code=tool.not_offered` lines of the container log to the check (they are the
   only record). In `scoped` a refusal of a tool outside the list is a model mistake that the smaller block should
   make rarer; a new kind of failure - «tool not available» for something the person's list does name - is a bug.
4. **Exit/keep criteria after two weeks:** keep if the first-step prompt of agents without a large connector
   dropped by at least 50%, cold first token at least 40% faster, refusals not higher than the baseline per 100
   agent turns, and no agent reported as «lost» a capability. **Roll back** (variable to `legacy`, restart) on any
   of: refusals up by more than 2x, a listed tool reported missing, or a cold-turn rate worse than before with
   alternating agents (then consider 3 slots and `id_slot` per agent, outside this change).

### 692.8 Related sections

Overrides the «block stays the role's» rule of §17.3 (a note there points here); §117 and §154 (consults) and
§19 (agent-only servers) describe the `legacy` block, `scoped` narrows it as in §692.3; §180 (tool packs) is not
extended to agents.
