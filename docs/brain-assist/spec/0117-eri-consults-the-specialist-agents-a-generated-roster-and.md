## 117. ERI consults the specialist agents: a generated roster and `consult_agent` (2026-10-29, branch `feat/consult-agent`)

ERI does not carry every agent's tools. The person's agents (§17: a media agent, a cooking agent, a finance
agent…) keep their own instructions, tools and agent-only tool servers (`offer_to_eri` off, §19). ERI knows
**which agents exist and what each is for** (a roster in the system prompt) and, when a request belongs to one
of them, **asks it**: the agent runs one sub-turn with all its tools, does the research and answers ERI; ERI
answers the person. More agents (e.g. the tax agent of §117.8) need no prompt edit: the roster is generated.
Nothing is removed: the person can still open a chat with an agent directly. Code: `assist/agents/consult.py`.

### 117.1 The roster (system prompt)

- `consult.consultable(p)`: the agents `p` may use in the reach of the turn — the same rules as a chat with
  the agent: `can_use` (own, the shared accounts', public), the space (§54.5), and in a work space only the
  space's own agents, none for a project-scoped member (§53). Archived agents are left out. One agent per name
  (case and spaces ignored): own first, then a shared account's, then a public one. Sorted by name, at most
  `CONSULT_ROSTER_MAX`.
- One line each: `- <name>: <summary>`. The summary is the agent's optional **`summary`** (new, stored in
  `meta.summary`, max 160 characters, 240 since §154; API field on `POST/PATCH /v1/agents`, in `GET` only when set, in the
  portable preset and its import/export/version restore; the web Studio has the field «A cosa serve (per
  ERI)»), else the first sentence of its `description`, else the name alone. User-authored text: not
  translated (§114.1).
- The block (`ROSTER_HEAD` + lines) follows the abilities (§114.3) and is there only when `consult_agent` is
  offered. It says: when a request belongs to an agent's domain (personal finances, health…), use
  `consult_agent` instead of guessing; quote its answer faithfully and say which agent answered; the person
  can also open a chat with an agent. **Same agents → same bytes**; adding or removing an agent adds or
  removes exactly its line (prompt cache: it changes only when the agents change).

### 117.2 The offer

`consult_agent` is offered **right after the built-in tools** (before artifact, ask_user, timer, follow_up and
mostra_ui), only to a turn with an open tool profile (`allowed_tools` None: the chat, the app, long jobs) and only
when `consultable(p)` is not empty. Without agents the tool block and the prompt are byte-identical to before
(goldens unchanged). A closed profile (a channel, a follow-up run) never gets it, even when it names it: the
sub-turn would not be bound by that profile. The prewarm builds the same block. `CONSULT_AGENTS=0` turns it all
off.

### 117.3 The sub-turn

`consult_agent(agent, question, context?)` (English description; `agent` by roster name, by id, or one
unambiguous partial match). It calls `orchestrator.start_turn(..., agent_id=<agent>, consult=True)`:

- a **fresh session** (no history of ERI's conversation; the question plus a short `context`, at most
  `CONSULT_CONTEXT_CHARS`), the **same principal** (in a shared account's conversation the shared scope, §16.6),
  the same client and the same phone tools in the block (so the sub-turn's tool block and system prompt are
  ERI's own: its prefix is already cached);
- the agent resolved and checked like a chat with it (404 if it cannot be used); its instructions, knowledge
  excerpts, model, allowlist (enforced at execution, §17.3), its non-canonical built-ins and its agent-only
  MCP/OpenAPI servers — exactly as when the person talks to it;
- `consult=True`: **nothing is recorded** (no binding, no memory episode), `AgentTurn.consult` refuses the
  tools that talk to the person (`ask_user`, `artifact`, `convert_file`, `timer`, `follow_up`, `piano_lavoro`,
  `mostra_ui`) and every phone action, and the agent block adds `CONSULTED` (ERI is asking on the person's
  behalf; answer completely in one reply with facts, figures, dates and where they come from);
- **approvals**: the same policy as the agent's own chat. The channel is ERI's (minus `long_job`,
  `follow_up_id`, `max_steps`), so an automatic continuation's «every non-read call asks» holds; an approval
  card names the agent and belongs to ERI's conversation (`conversation_id`), where its outcome arrives.
- Its sources are merged into ERI's turn: the agent's `[n]` become ERI's numbers (`TurnSources`), so ERI cites
  them like its own tools'; without a source list a short «Sources» list is appended.
- The result to the model: `[Answer of the agent «X» … quote it faithfully and say that X answered.]` and the
  answer as one data block (§39), at most `CONSULT_RESULT_CHARS`. If the agent stopped on a confirmation, a
  line says to open a chat with it.

### 117.4 Caps and errors

- **Depth 1**: `AgentTurn.allows("consult_agent")` is always False (an agent chat cannot consult), and the
  handler refuses inside a consult (`consult.DEPTH`) and in any agent turn.
- At most `CONSULT_MAX_PER_TURN` consults per turn (`ToolContext.consults`; an agent has its own limit, §264.8); each sub-turn at most
  `CONSULT_MAX_STEPS` tool steps (`channel.max_steps`, then the last step without tools) and
  `CONSULT_TIMEOUT_S` (the tool's own timeout is 15 s more).
- Errors are tool results the model can act on: unknown agent (with the list), timeout, the agent's error code,
  empty answer, too many consults — never an exception in ERI's turn.

### 117.5 LLM slots: why it cannot deadlock

The admission control (`llm._admit`, 2026-10-25) counts a slot **per model call**, never per turn: `chat()`
takes it around the HTTP request, `chat_stream()` until the stream ends. ERI's step has returned its slot
before its tool calls run (the stream is fully consumed first), so while ERI waits for `consult_agent` it
holds **no** slot: the agent's calls take the free one (with `--parallel 2` a second consult or another person
can use the other). The sub-turn inherits the caller's lane (`llm.PRIORITY` is a context variable):
**interactive** for a person waiting, background for background work — never promoted. Tested with
`LLM_MAX_CONCURRENT=1` (one slot) and a short queue timeout: the consult completes, every call finds the slot
free; a held slot would end in `llm.busy` instead.

### 117.6 Steps (web and Android)

ERI's `consult_agent` step (kind `tool`) carries `agent` (the agent's name) and `sub`: the agent's own tool
calls (`name`, `args`, `status`, `ms`, `results`, `error`; at most 12), updated live while it works and kept
by `tool_end` and in the stored steps (`steps.sanitize`). A status line «Chiedo a X…» is emitted at the start.
Clients: the row says «Chiedo a X…» while running and «Ha chiesto a X» after; expanded, the agent's calls are
listed under the consult call (web `chat.js` `stepCallHtml`, Android `StepTimelineView.CallLine`; `ChatStep`
gains `agent` and `sub`). Older clients show a plain «Ha usato agente» row.

### 117.7 Environment

| Variable | Default | Meaning |
|---|---|---|
| `CONSULT_AGENTS` | `1` | `0` = no roster and no `consult_agent` |
| `CONSULT_MAX_STEPS` | `6` | tool steps of one consult's sub-turn |
| `CONSULT_TIMEOUT_S` | `240` | time for one consult |
| `CONSULT_MAX_PER_TURN` | `4` | consults per ERI turn |
| `CONSULT_RESULT_CHARS` | `4000` | the agent's answer returned to ERI |
| `CONSULT_CONTEXT_CHARS` | `2000` (§154; was 1500) | the brief's context part passed to the agent |
| `CONSULT_ROSTER_MAX` | `20` | agents listed in the roster |

Tests: `tests/test_consult_agent.py` — no agents → no roster and no tool; roster lines from summary/description,
byte-identical prompt and tool block for the same agents, a deleted agent's line gone exactly; ownership (own,
shared account, public); `summary` stored, exported, cleared; the happy path (instructions, `CONSULTED`, question
and context, none of ERI's conversation, the same prefix as ERI's turn, a person-facing tool refused, the answer
back to ERI, nothing recorded, the nested step live and stored); unknown agent; depth (agent chat and inside a
consult); per-turn cap; step cap; timeout; one LLM slot without deadlock; a background caller keeps its lane;
approvals (origin names the agent and ERI's conversation; auto-resume policy kept); closed profiles never offered
it; `AgentTurn.allows`/`turn_block` for a consult. `conftest.py` empties the agents store per test (the agents now
shape every turn's prompt). Web: `agents.test.mjs` round-trips `summary`.

### 117.8 Future: an «ERI Fiscale» agent (design only)

A specialist agent for Italian and French tax law, added like any other agent — the roster picks it up with no
prompt edit:

- **Italian tax law**: the tools of the separate Italian tax RAG service, connected as an **MCP server row**
  (§19: URL, auth and approval settings in the server registry, `offer_to_eri` off so only this agent sees
  them; no URL in code or presets — the preset names the tools by pattern, e.g. `mcp__<slug>__*`). Its answers
  cite the normative sources the RAG returns.
- **French tax law**: the official **Légifrance API** on the PISTE platform (free OAuth2 client registration;
  `client_credentials`), as an OpenAPI tool server row (§19) with the client id/secret in the server's
  credentials, read-only (searching codes such as the *Code général des impôts* and the *Livre des procédures
  fiscales*, fetching articles in force at a date).
- Instructions: answer for the country and the tax year asked, quote the article and its version date, say
  when a rule changed, never give a definitive personal tax position (suggest a professional for filings);
  summary line e.g. «Italian and French tax law: rules, deadlines, articles in force».
- ERI then consults it for «quando scade l'acconto IRPEF?» or «comment est imposée une plus-value
  immobilière en France ?», and the person can still chat with it directly.

