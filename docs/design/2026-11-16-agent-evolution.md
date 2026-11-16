# Evolving agents in place: MyGPT, callable, proactive

Status: design, 2026-11-16. Nothing in this file is implemented except what section 11 lists as P1.

## Riepilogo in italiano

- Un agente resta **un solo oggetto** con livelli opzionali: (1) «MyGPT»: chat dedicata con prompt e strumenti propri
  (esiste già); (2) richiamabile da altre chat (oggi **nessun** agente può farlo: `allows()` rifiuta `consult_agent`
  a tutti, solo ERI semplice consulta); (3) proattivo, un interruttore «Autonomia» **dopo**, opzionale.
- **Memoria oggi**: un agente NON ha memoria propria. La memoria segue il *principal* della richiesta: la persona fuori
  da uno spazio di lavoro, lo spazio dentro. Un agente «collegato» a uno spazio eredita la memoria dello spazio solo perché
  in quel turno il principal è lo spazio (`orchestrator.py:580` scarta gli agenti non dello spazio).
- **Strumenti**: `tools` resta l'unico punto di applicazione (`AgentTurn.allows`). Il Studio ha già gruppi per connettore;
  si aggiunge `tool_spec` (tutti/alcuni/nessuno per connettore + strumenti propri + telefono), compilato in `tools` e
  restituito derivato, mai memorizzato due volte. `NULL` = tutti gli strumenti del ruolo, invariato.
- **Spazi**: l'agente nasce nello spazio della richiesta e non si «sposta» (porterebbe istruzioni e documenti personali
  nello spazio): si **copia** nello spazio di destinazione, senza `knowledge`, con strumenti riconvalidati.
- **Proattivo**: sola lettura senza approvazioni; modifiche reversibili con notifica e finestra di annullamento (undo log);
  tutto il resto diventa **proposta** nel digest del mattino, non una scheda che scade di notte. Budget per agente.
  Prima va chiusa la lacuna F1 della lista `never` dell'approval policy.
- Fasi: P1 selezione per connettore + associazione spazio + Studio + template (7 g), P2 richiamabile + @menzioni (4 g),
  P3 autonomia/sveglie (6 g), P4 trigger evento/webhook (6 g), P5 blocco appunti per agente + proposte (6 g).

## 1. Current state (code references on `main` at 6b3f39b6)

| Topic | What is true today | Where |
|---|---|---|
| One object | `agents` row: instructions, model, `tools` (JSON list, NULL = every tool of the role), `knowledge` (document references), starters, visibility, `space_id`, `created_by`, `meta` | `agents/store.py` migrations 1-6 |
| Enforcement | The tool block offered to the model is the role's (prompt cache, SPEC §17.3); the agent's allowlist is enforced at execution by `AgentTurn.allows()` (fnmatch patterns) | `agents/service.py` |
| Connector patterns | A whole server is `mcp__<slug>__*` / `oapi__<slug>__*`; individual tools by exposed name; phone actions `device:<name>` / `device:*` | `catalogue()`, `mcp_client/registry.py` |
| Agent-only servers | Servers with `offer_to_eri` off add their tools to a turn only when the agent names them | `registry.tools_for(..., agent=)` |
| Studio picker | Already groups tools by source (built-in, one group per server, phone), collapsible, group checkbox with indeterminate state; selecting a group stores its pattern | `mem0-dashboard/js/chat/studio.js` (`toolGroups`, `groupState`, `toggleGroup`), `studio-ui.js` `renderPicker` |
| Schedules | A schedule with `agent_id` runs with the agent's instructions, model and `tools`; its `knowledge` is not used | `schedules/runner.py` `_custom_agent` |
| Consult | `consult_agent` is ERI's tool. **`AgentTurn.allows()` returns False for it for every agent** (`service.py:532`), and `catalogue()` hides it. So today an agent cannot ask another agent. Depth guard, per-turn and step caps already exist | `agents/consult.py`, `test_consult_agent.py::test_depth_one_an_agent_cannot_consult` |
| Work space | `agents.space_id` is set at create time from the request's space (`space_fields(p)`); `space_id` is not in `UPDATABLE` and no endpoint changes it. `public()` does not return it | `agents/store.py`, `service.py` |

### 1.1 Memory: what is true today

1. **There is no per-agent memory.** `remember`, `ask_brain`, `journal_note` act on the request principal's scopes. The
   agent only decides, through its allowlist, whether those tools are available at all. `agents.knowledge` is a list of
   read-only document references (`knowledge_block(agent, p.user_id, ...)`, `orchestrator.py:837`), not memory.
2. **Outside a work space** the principal is the person (or a shared account): an agent's chats read and write the
   person's memory. The end-of-conversation memory runs for every non-draft agent turn
   (`memory_end.note_turn(st.ctx.principal, ...)`, `orchestrator.py:2145`): an agent that is not given `remember` still
   feeds the person's memory through the conversation summary.
3. **Inside a work space** the principal is the space (`spaces.space_principal`): `user_id` is the work scope, so
   memories, documents, MCP servers and agents are the space's. An agent counts only if `agent.owner == p.user_id`,
   i.e. it was created inside that space; a person's agent, a preset install, a draft (Studio test chat) or a
   project-scoped member get **plain ERI** instead (`orchestrator.py:580-586`). So a space agent «inherits» the space's
   memory only because the principal is the space, not because of any link on the agent.
4. **Connectors:** `registry.tools_for` reads servers with `store.for_owners(owners_for(p), spaces.space_id(p))`, so in a
   space the agent sees the space's servers (and `spaces.tool_allowed(..., extra=True)` lets them run, except for
   project-scoped members); outside a space it sees the person's servers.
5. **Gaps found:** (a) the Studio test chat inside a space tests nothing because drafts are dropped to plain ERI;
   (b) `public()` does not expose `space_id`, so no client can show the binding; (c) `catalogue()` lists built-in tools and phone actions that `SPACE_TOOLS` will refuse at run time (mail, home, camera...) plus a `device:*` group entry, so the picker in a space offers unusable tools (its connectors are already the space's: `for_owners` filters by the space scope); (d) no agent can consult another agent.

## 2. The three layers

```
Layer 1  MyGPT        agent = chat space + prompt + tools (+ optional space)         EXISTS; P1 completes it
Layer 2  Callable     @mention / consult_agent from other chats; agents may consult  P2
Layer 3  Proactive    toggle «Autonomy»: alarm clock, events, webhook; budgets       P3-P5, after the owner decides
```

Every layer is a set of optional fields of the **same** agent. An agent that never touches them behaves exactly as today.

## 3. Data model changes

Principle: no second copy of anything an old client writes. Old clients (Android, bundles, hub updates, presets,
registration scripts) write `tools`; that stays the truth.

| Change | Phase | Storage | Notes |
|---|---|---|---|
| `tool_spec` (input and derived output) | P1 | none: compiled into `tools`, derived on read | see section 4 |
| `space_id` in `public()` | P1 | existing column | read-only |
| `meta.autonomy` | P3 | `agents.meta` JSON, no migration | `{enabled, policy, budget, quiet_hours}`; default absent = off |
| `meta.consultable` / `meta.mentions` | P2 | `meta` | who may wake it; absent = as today |
| `agent_scratch` | P5 | new table in `agents.sqlite`, migration 7 | `(agent_id, space_id, body, updated_at, version)`, size cap |
| `agent_proposals` | P5 | new table, migration 8 | pending suggestions of autonomous runs |
| `agent_hooks` | P4 | new table, migration 9 | webhook secret reference, rate window |

`meta` is already in JSON_FIELDS and in the version snapshots; exports are unchanged. NULL/absent always means today's behaviour,
so a rollback of the code leaves old rows readable.

## 4. Tool and connector selection

### 4.1 Model

`tool_spec` is an optional request field of `POST/PATCH /v1/agents` and an always-derived field of the response:

```json
{ "tool_spec": {
    "builtin": ["web_search", "read_url"],
    "servers": {
      "cms":   {"kind": "mcp",     "mode": "all"},
      "stats": {"kind": "openapi", "mode": "some", "tools": ["getReport", "listSites"]},
      "files": {"kind": "mcp",     "mode": "none"}
    },
    "device": ["set_timer"],
    "other": ["mcp__not_connected_yet__*"] } }
```

- `mode: all` compiles to `<prefix><slug>__*` (covers tools the server adds later), `some` to the exposed names,
  `none` to nothing (a non-null `tools` list already means «only these»).
- `builtin` lists the tools that belong to no connector, one by one; `device` the phone actions (`["*"]` = `device:*`).
- `other` preserves entries the catalogue cannot map (a server not connected now), so editing never drops them.
- `tool_spec: null` (or absent) with `tools: null` keeps «every tool of the role».
- Sending `tools` **and** `tool_spec` is a 422. Only the derived view is returned, so there is nothing to drift.

**Why derived, not stored (this deviates from «store the spec» in the lead's notes).** A stored second copy would be out of
sync as soon as a version restore, hub update, bundle import, preset install, `register.py`, or the Android app writes `tools`.
The flat list expresses all/some/none per connector without loss, and the dashboard already does it with patterns.
The compile function is the only new code on the enforcement path; `allows()` is untouched.

### 4.2 Validation

- Literal built-in names are validated against the catalogue as today (the **unfiltered** one: an old space agent that lists a tool the
  space refuses must keep saving; only the picker is filtered). A connector in `servers` is accepted even when it is not connected now (and with
  the same rule as a pattern in `tools` today: names are deterministic, and at run time only the caller's own or the space's servers can match);
  an invalid slug or mode is a 422 `agents.tool_spec_invalid`.
- `MAX_TOOLS = 100`: `all` is one pattern; `some` expands.
- In a work space the catalogue is filtered by the space: built-ins limited to `SPACE_TOOLS` (+ `consult_agent` gating),
  phone actions to `SPACE_DEVICE_TOOLS`, servers to the space's.

### 4.3 UI

The tools section of the same edit screen: collapsible group per connector with a three-state segmented control
(All / Some / None), the tool checkboxes inside, risk and approval badges as today, a last group «Tools that belong to no connector»
(the existing built-in group; default), then the phone group. Reuses `toolGroups`/`groupState`; the selection model stays the flat list.

## 5. Work-space binding and inheritance

- **Create:** an agent created while the Studio is in a work space belongs to it (today). P1 shows the binding in the Studio
  (header chip, `space_id` in the API) and makes the Studio test chat usable in a space (a draft owned by the space is kept).
- **Connectors:** inherited automatically at run time; with P1 also in the picker (section 1.1 gap c).
- **Move = copy.** `POST /v1/agents/{id}/copy-to-space {space_id}` creates a *new* agent in the target space; the source stays.
  `knowledge` is cleared (references may point at personal documents), tools are recompiled against the target catalogue and
  anything unmappable is dropped and reported, `visibility` becomes private, version note «copied from». The caller must be a
  member who may create agents there (`spaces.apply`). A direct `space_id` PATCH stays forbidden: it would carry personal
  instructions and document references into a shared scope, or space data out of it.
- **Without a space:** nothing changes; personal agents keep working and are invisible inside a space (§53).

### 5.1 Memory proposal (P5)

Memory has three tiers; the agent never writes into the person's layers on its own:

1. **Space/person memory** (today): through `remember`/`ask_brain`, scope = principal. Unchanged.
2. **Agent scratchpad** (new, optional): a small text the agent keeps for itself («last report numbers, open ideas»).
   Scoped per `(agent, space)`; hard size cap (4 KB); the owner sees and edits it in the Studio; on re-read it is wrapped as
   untrusted data (a persistent injection channel otherwise); written only by a dedicated tool, never auto-promoted to
   memories; one writer per run (version check).
3. **Knowledge** (today): read-only document references.

## 6. Proactive layer (design)

### 6.1 Triggers

| Trigger | Phase | Mechanism |
|---|---|---|
| Alarm clock | P3 | the existing schedule with `agent_id`; UI inside the agent's edit screen; result posted into the agent's own conversation |
| Event | P4 | feeds the **existing** event funnel (SPEC §226: budgets, storm guard, quiet hours); `livebus` is telemetry only |
| Webhook | P4 | per-agent HMAC secret, LAN/Tailscale only, rate limit, payload is data (wrapped, never instructions) |
| Mention/alias | P2 | only members with `can_use` wake it |

### 6.2 Minimal confirmation policy

| Class | Examples | Behaviour |
|---|---|---|
| Read-only | read analytics, list drafts, search | autonomous, **no approval**; takes the plain tool loop |
| Reversible, low risk | create a draft, add a task, tag a document | runs, notifies, **undo window** (SPEC §235 undo log); needs a per-agent policy and `readOnlyHint`/risk metadata |
| Everything else | publish, send, delete, pay, share, spend | becomes a **proposal** (`agent_proposals`) shown in the morning digest and the agent chat; no live card at night |

Why not live cards: 39 of 42 approval expirations fall between 18:00 and 06:00 with a 15-minute TTL (approval-policy design §1).
Proposals have no TTL; accepting one executes it with the person's normal approval path.

**Prerequisite:** the approval policy's `never` list must be closed first (finding F1 of
`docs/security/2026-11-16-review-of-the-day.md`: `reply_*`, `forward_*`, `message_*`, `book_*`, `unlock_*`... are not `never`).
The safe default is «`auto` only for tools whose server declares `readOnlyHint: true`». Autonomy must not rely on the list before that.
The policy also states `auto` is never stronger than `trusted` on schedule/proactive channels and applies to the personal scope only:
an autonomous agent in a work space gets read-only autonomy plus proposals until the owner decides otherwise.

### 6.3 Budget and GPU policy

- Local model runs: background lane, yield to `interactive_busy`; plain tool loop (`longjob` is not used: DAG benchmark 90% vs 71% success, 10 s vs 55 s).
- API models: a monthly budget per agent through the SPEC §200 mechanism; at 100% the agent stops and posts one line.
- Per-run caps: steps, wall clock, tool calls; per-agent concurrency 1.

### 6.4 Agent-to-agent (P2)

Allow agents to consult (today refused for all). Needs: `consult_agent` allowed in `allows()` for non-consult turns when the agent's
`tools` include it, hidden from sub-turns (depth 1 stays), per-agent consult budget, the consulted agent keeps **its own** allowlist,
a space agent consults only its space's agents (`consult.consultable`).

## 7. Examples

- **Weekly site report.** A space holds a web-analytics connector (read tools) and a headless-CMS connector. The agent has
  `servers: {analytics: all-read, cms: some[read tools]}`; an alarm clock every Monday posts the report in its chat. To propose SEO
  work it consults a dedicated SEO agent with one precise question (P2); any CMS change is a proposal.
- **Weekly finance summary.** Personal agent with the finance connector in `some` (read tools), alarm clock Sunday evening,
  read-only autonomy, no approvals ever needed.

## 8. Threat model

| Threat | Layer | Mitigation |
|---|---|---|
| Prompt injection in fetched data steers an autonomous run | 3 | read-only by default, writes become proposals, payloads wrapped as data, per-run caps |
| Persistent injection through the scratchpad | 3 | size cap, untrusted wrap on re-read, owner-visible and editable, per agent and space, never promoted |
| Webhook forgery / flood | 3 | per-agent HMAC, LAN/Tailscale only, rate limit, funnel storm guard |
| Personal data leaking into a space (move) | 1 | copy not move, `knowledge` cleared, tools revalidated |
| Space member wakes an agent they may not use | 2 | `can_use` on mention/alias |
| Runaway cost | 3 | monthly budget (§200), per-run caps, concurrency 1 |
| Consult loops | 2 | depth 1, per-turn and step caps (exist) |
| Policy gap (F1) lets an `auto` rule send/book | 3 | fix F1 first; `auto` only for `readOnlyHint` tools |
| Picker offers tools the space will refuse | 1 | catalogue filtered by space |

## 9. Test plan

P1: compile/decompile round trip (property test over all/some/none), 422 for both fields, old agents and presets unchanged
(`tools` byte-identical), Android API shape unchanged (new field is additive), space isolation next to
`test_agents_belong_to_their_space` (catalogue in a space, copy-to-space strips knowledge, non-member refused, personal agent not visible), template `build()`
tests, dashboard model tests, i18n-lint and ui-lint, nginx allowlist test, screenshot with a synthetic fixture.
P2-P5: consult depth and budget, mention rights, scratchpad wrap and cap, webhook HMAC and rate limit, proposal lifecycle, budget stop.

## 10. Connector templates (verified 2026-11-16 against the vendors' public docs)

ERI's tool client has **no OAuth** (static headers only). So only token-header servers can be added today.

| Service type | Endpoint | Auth | Status |
|---|---|---|---|
| Headless CMS (Sanity) | `https://mcp.sanity.io` (HTTP) | OAuth by default; an API token as `Authorization: Bearer` is documented | template shipped, token mode |
| Hosting/CDN (Cloudflare API) | `https://mcp.cloudflare.com/mcp` | OAuth, or an API token as bearer for automation | template shipped, token mode |
| Hosting (Vercel) | `https://mcp.vercel.com` | OAuth only, client must use CIMD or be reviewed | docs-only: needs OAuth support |
| Web analytics (Amplitude) | `https://mcp.amplitude.com/mcp` (EU `mcp.eu.amplitude.com`) | OAuth; service accounts for non-interactive agents (details not verified) | docs-only |
| Headless CMS (Contentful) | `https://mcp.contentful.com/mcp` (EU `mcp.eu.contentful.com`) | OAuth; app must be installed in the space | docs-only (endpoint from a search result, not fetched) |
| Hosting (Netlify) | `https://mcp.netlify.com/mcp` | not documented on the page read | **unverified**, not shipped |
| Web analytics (PostHog) | `https://mcp.posthog.com/mcp` | login flow; bearer mode **not verified** | **unverified**, not shipped |
| Web analytics (Plausible) | no official endpoint found | n/a | none |

Anything else: «Custom MCP» template with its URL and an optional bearer token; tools default to approval for writes, and
templates ship with `offer_to_eri` off so only agents that list the server use it. An OAuth client for the tool client
is a separate decision (section 12).

## 11. Phased plan

| Phase | Content | Effort |
|---|---|---|
| P1 | `tool_spec` compile/derive, space-aware catalogue, `space_id` in API, copy-to-space, Studio connector groups with all/some/none, templates, SPEC | 7 d |
| P2 | agents may consult (+ budget), @mention/alias with `can_use`, consultable flag | 4 d |
| P3 | «Autonomy» toggle, alarm clock in the edit screen, results in the agent chat, per-agent policy and budget; **after F1 is closed** | 6 d |
| P4 | event and webhook triggers through the funnel | 6 d |
| P5 | scratchpad, proposals queue, morning digest section | 6 d |

## 12. Decisions needed from the owner

1. Derived `tool_spec` (recommended) versus a stored one.
2. Copy-to-space (recommended) versus any form of move.
3. Add an OAuth client to the tool client (unlocks Vercel, Amplitude, Contentful, Netlify probably) or stay token-only.
4. Autonomy in work spaces: read-only plus proposals only (recommended) or the undo-window class too.
5. Agents consulting agents: allowed by default or per-agent opt-in (recommended).
6. Monthly API budget default per autonomous agent.
7. Should an agent's chats outside a space keep feeding the person's memory (today) or only when `remember` is allowed?

## 13. Not verified

Vendor endpoints marked unverified; that the Contentful URL is served as documented (search result only); the claim that scheduled agent
runs can post into the agent's own conversation (the schedule store's output target was not read); the 39/42 expiry figures are taken from the approval-policy design.
