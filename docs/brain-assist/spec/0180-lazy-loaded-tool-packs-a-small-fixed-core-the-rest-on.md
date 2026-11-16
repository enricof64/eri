## 180. Lazy-loaded tool packs: a small fixed core, the rest on demand (2026-11-08, branch `docs/tool-packs`) — P0, P1, P2 and P3 implemented

**Status: P0 (telemetry, eval sets, flag) implemented** (branch `feat/tool-packs-p0`, §180.10); **P1 (pilot pack
`places` behind the flag) implemented** (branch `feat/tool-packs-p1`, §180.12), default off, A/B eval pending;
**P2 (all the packs of §180.4 plus one pack per MCP/OpenAPI server) implemented** (branch `feat/tool-packs-p2`,
§180.13), same flag, A/B eval pending; **P3 (the pill's profile, voice and car) implemented** (branch
`feat/tool-packs-p3`, §180.14), behind a second switch `TOOL_PACKS_SURFACES` (default `chat`), A/B eval
and on-device latency pending. Owner decisions of 2026-11-08: plain ERI (ERI Chat with no agent) keeps a
small **core** of tools always declared and loads **packs** of tools on demand, the way skills are loaded
(`load_skill`, §42); agents stay for long, deep domain work (§117, §154); the pilot is an easily testable pack,
not mail; the pill (voice, §78) comes later and must keep its ~1.5 s latency. Owner answers to the open questions
of §180.11 (2026-11-08): `agenda` is a pack preloaded by the router; `artifact` and `ask_user` stay in the chat
core; MCP/OpenAPI servers become packs in P2; the pill's core keeps home and timers.

### 180.1 Why, with numbers

- **Today** (14 days, ERI Chat): 52 tools offered = **12,005 tokens** of schemas, plus a ~2k system prompt. The
  voice client offers 47 server tools plus the phone's. Prompt-cache ratio 76 % in chat, 96 % in voice;
  `qwen38-27b` runs `--parallel 2 --kv-unified --cache-ram 7168`. Each tool's cost, tokenized with the model's
  own tokenizer (`/tokenize`, one `\n` + schema JSON, i.e. its line in `# Tools`): 79 registered tools =
  15,813 tokens; the built-in chat block (47 `CANONICAL` + `consult_agent`, `artifact`, `ask_user`, `timer`) =
  51 tools, **11,764 tokens**. Largest: `estrai_da_documenti` 797, `artifact` 718, `elenca_documenti` 560,
  `conta_documenti` 541, `nearby_places` 441, `terapia_pianifica` 434, `github_repo` 406, `task_add` 386,
  `consult_agent` 350, `stato_server` 328.
- **Use is concentrated.** Plain-ERI turns recorded in the last 30 days (chat, app, voice, WhatsApp; MCP/OpenAPI
  tools excluded; one count per turn that used the tool): `artifact` 83, `read_url` 81, `web_search` 55,
  `home_control` 34 (all voice), `elenca_documenti` 29, `ask_brain` 26, `github_repo` 22, `stato_server` 17,
  `home_state` 17 (11 voice), `background_task_status` 15, `estrai_da_documenti` 11, `weather` 6,
  `consult_agent` 5, then ≤ 2 each (`task_list`, `cerca_wiki`, `percorso`, `load_skill`, `delegate_task`,
  `deep_research`, `conta_documenti`…). About 30 of the 51 tools were never called. Small sample
  (few conversations): it sizes the core, it does not prove it — P0 telemetry (§180.8) keeps measuring.
- **What a smaller prefix buys.** Not latency on a warm turn: a cached prefix costs the same whatever its size
  (§17.3). It buys (1) a cold prefix (new slot, eviction, a reasoning-effort switch that rewrites byte 0, a
  restart) of ~6k tokens instead of ~14k — at ~900 tok/s prefill, **~6.5 s instead of ~15.5 s**; (2) less KV
  per conversation, so more prefixes fit in the two slots and the RAM cache; (3) fewer distractor tools for
  the model to pick from (accuracy, to be measured, §180.9); (4) **room to grow**: a new pack costs one index
  line (~15 tokens) instead of its full schema in every prompt.

### 180.2 Goals and non-goals

Goals: a core prefix byte-identical across turns and conversations of a surface; packs loaded without
breaking that prefix; loads triggered by the router before the first model call whenever the request is
predictable (no extra step) and by the model otherwise; a loaded pack stays for the conversation; skills can
bring their packs; the decision measured by an A/B eval before anything becomes default.

Non-goals: no change to agents' tool model (§17.3 allowlist stays), to closed channel profiles (WhatsApp
secretary, service tokens: their `allowed_tools` sets stay as they are), to MCP/OpenAPI tools in P1 (§180.10
P2 decides), to permissions (a pack only makes visible a tool the person already has: `visible()`,
`enabled()`, spaces and agent allowlists still apply), and no unloading of packs.

### 180.3 The key question: where pack schemas go (evidence)

Qwen3.8's chat template (read from the running server's `/props`) renders `# Tools` **inside the first system
message, before the system prompt**: `<|im_start|>system` → reasoning sentence (if any) → `# Tools … <tools>`
one JSON line per tool `</tools>` + call-format instructions → the system prompt → the messages. Any change to
the `tools` array changes every byte after it.

Experiments on `qwen38-27b` (thinking off, 2-message requests, one call each, 2026-11-08):

| # | Request | Result |
|---|---|---|
| E1b | `tools` = `[get_time]` only; `nearby_places`' schema given as text in the system message, «call it with the same format»; user: «Trova una farmacia vicino a me» | `tool_calls` = **`get_time`** (`{}`) |
| E1-raw | same prompt via `/apply-template` + raw `/completion` (no grammar) | the model writes `<tool_call><function=nearby_places>` `category=pharmacy` … |
| E3 | `tools` = `[web_search, load_tools]`; history: `load_tools(places)` → result with `nearby_places`' schema «callable directly by name» | `tool_calls` = **`web_search`** («farmacia») |
| E2 | `tools` = `[web_search, load_tools, use_tool]`; same history, result says «call with use_tool(name, args)» | `use_tool` `{"name":"nearby_places","args":{"category":"pharmacy","mappa":true,"limit":5}}`: valid name, valid typed args (920–988 prompt tokens, ~1.3 s cold) |

**Finding:** llama-server's tool-call grammar (lazy, triggered by `<tool_call>`) only admits the function
names declared in `tools`. A model that wants an undeclared tool is forced onto a declared one (E1b, E3: a
silently wrong call, the worst failure). So a pack tool can be called only if it is declared, or through a
declared dispatcher. Inside the dispatcher the grammar still guarantees a well-formed JSON object for `args`
(it is typed `object`); only schema-level checks (names, types, enums, required) move to the server.

Designs:

- **(A) Status quo — all schemas in the prefix, «lazy» as visibility only** (allowlist line, §17.3). No token
  saving; at most accuracy. Kept for agents.
- **(B) Native core + dispatcher.** Declared: the core plus `load_tools(packs)` and `use_tool(name, args)`.
  A pack's schemas reach the model as **text at the end of the conversation** (a `load_tools` result, or a
  pinned block, §180.5); the model calls them through `use_tool`. The prefix (core + system) never changes.
  Cost: the pack text once (~0.3–2.2k tokens, §180.4), prefilled at the end of the conversation; plus one
  LLM step when the model loads by itself (~25 generated tokens ≈ 0.5 s). Loss: grammar-constrained arguments
  for pack tools → server-side validation with a corrective error.
- **(C) Native append.** Pack schemas appended to the end of `tools` when loaded. Keeps grammar and native
  calls, but every byte after `</tools>` changes: the system prompt (~2k) and the whole history are
  prefilled again on the turn the pack appears, and each pack combination is a distinct prefix competing for
  the two slots. Loaded at the first turn: ~1.1k + 2k ≈ 3.1k tokens cold (~3.5 s) vs (B) ~1.2k (~1.3 s);
  loaded mid-conversation with 8k of history: ~11k (~12 s) vs (B) ~1.2k. Variant «fixed per-pack prefixes»
  has the same per-combination problem.

**Decision: (B).** One mechanism for router and model loads, a prefix identical for every conversation of a
surface (core + system, as today's full block is), the cost paid once per pack per conversation and only by
the conversations that need it. (C) is kept as an **eval arm** in P1 (same code, the schemas only move): if
(B)'s first-attempt argument validity or correct-tool rate is clearly worse (§180.9 thresholds), (C) is
reconsidered for router preloads at the first turn only, where its cost is bounded.

Estimated ERI Chat prefix with all packs of §180.4 in place (P2): core 3,516 + `load_tools` 126 + `use_tool`
122 + pack index 153 ≈ **3.9k tokens of tools instead of 12.0k (−8.1k, −67 %)**. P1 (only the pilot pack
out): 11.8k − 1.1k + 0.4k ≈ 11.1k: the pilot proves the mechanism, P2 brings the saving.

### 180.4 Core and packs

**Core of ERI Chat** (always declared, `CANONICAL` order kept, so the prefix up to each still-core tool is the
old one): `ask_brain`, `remember`, `journal_note`, `contact_info`, `web_search`, `read_url`, `cerca_wiki`,
`leggi_wiki`, `python`, `weather`, `load_skill`, `save_skill`, `consult_agent`, `delegate_task`,
`background_task_status`, `artifact`, `ask_user` (17 tools, 3,516 tokens) + `load_tools`, `use_tool`. Owner
list, plus from the data: `artifact` (most used tool of chat), `weather` (139 tokens, router-prefetched
anyway), `contact_info` (72 tokens, people are Brain), `ask_user` (a conversation primitive, not a domain).
`mostra_ui` (OpenUI, already an on-demand prompt block, #354) and the client-only offers keep their own
rules.

**Packs** (id, tools, tokens, index line for the system prompt, router preload triggers):

| Pack | Tools | Tok | Index line (model-facing) | Router preload |
|---|---|---|---|---|
| `places` (**pilot**) | `nearby_places`, `percorso`, `isocrona`, `location` | 1,126 | `places — places nearby, open now, routes and travel times, where the user is` | rules `places`, `location` + route words («quanto ci metto», «percorso», «strada per», «come arrivo», «a piedi», «in macchina», «raggiungibile», «isocrona») |
| `agenda` | `task_list`, `task_add`, `task_update`, `calendar_list`, `calendar_free`, `calendar_add`, `calendar_move`, `agenda_brief`, `timer`, `follow_up` | ~2.1k | `agenda — tasks, calendar, free slots, day overview, timers, follow-ups` | rules `tasks`, `calendar`, `DAY_PLAN`, «timer», «tra N minuti», «ricordami» |
| `documents` | `elenca_documenti`, `conta_documenti`, `estrai_da_documenti`, `leggi_documento` | 2,167 | `documents — exact lists and counts of Brain documents, extraction over many documents, reading inside one document` | «quanti/elenca/tutti i documenti», «estrai», «tabella di», document words of the `brain` rule; any attached document |
| `home` | `home_state`, `home_control`, `camera_look` | 509 | `home — lights, sensors, devices, cameras` | rules `home`, `camera` |
| `mail` | `mail_search`, `mail_read`, `mail_triage`, `mail_send`, `mail_accounts`, `whatsapp_trust` | 767 | `mail — mailboxes, reading, triage, sending, trusted WhatsApp contacts` | rule `mail` |
| `server` | `stato_server`, `azione_server` | 537 | `server — server status and approved actions` | rule `ops` |
| `research` | `deep_research`, `research_status`, `piano_lavoro` | 561 | `research — deep research, long jobs` | rules `research`, `background`; `/lavoro` |
| `code` | `github_repo`, `code_task` | 709 | `code — GitHub/Forgejo repositories, ERI Code sessions` | a repository URL, «repo», «GitHub», «ERI Code» |
| `filing` | `paperless_upload`, `nextcloud_upload` | 338 | `filing — file attachments to Paperless or Nextcloud` | files attached to the turn; rule `files` |

The index is one block of the system prompt, generated from the packs the profile can see (owner-only and
unconfigured tools drop out as today, so a pack whose tools are all filtered has no line), fixed per profile:
`Tool packs (call load_tools first, then use_tool; never say a tool is missing before loading its pack):` then
one line per pack (153 tokens for all nine). Each pack carries its tools' `hint`/`ability` lines (§114) in its
text, not in the system prompt. A pack is defined in code (`assist/tools/packs.py`: id, tools, index line,
trigger rules), so tests and the eval know it; a tool belongs to at most one pack.

### 180.5 Loading mechanics

- **Router preload (no extra step).** `route()` returns `packs` next to `prefetch`: a rule hit preloads its pack;
  a prefetched read-only tool implies its pack (`task_list` → `agenda`). P2 may add an embedding match on the
  pack index lines (as `consult.hint_block` does for agents, §154) for recall beyond keywords. The orchestrator
  writes the preloaded packs' text as a **pinned block at the head of the user message** (before the context
  block): `[Tool packs loaded: places. Call these tools with use_tool(name, args):` + one schema JSON line per
  tool + hints `]`. The compacted history keeps that block as is, so the bytes up to its end are unchanged at
  the next turn (the rest of the user message is compacted, as today).
- **Model load.** `load_tools({"packs": [...]})` returns the same text (unknown pack → the index; a pack already
  loaded → `Already loaded: <pack>. Call its tools with use_tool.`). Its result stays whole in the history like
  a `load_skill` result (§42.8, `_compact_turn`).
- **`use_tool`.** `use_tool({"name": …, "args": {…}})`: the name must be a tool of a loaded pack that the turn
  may call (`visible`, `enabled`, spaces, agent allowlist, eval policy: the same checks as a native call).
  Args are validated against the tool's JSON schema (required, types with the coercions the XML parser
  already does — `"5"` → 5, `"true"` → true —, enums, unknown keys). Then the call runs through `_exec_tool`
  as if native: same handler, timeouts, confirm cards, approvals, `toollog` line, step and sources; the log,
  step UI, trace and `meta.tools` record the **inner name** (`nearby_places`), with `via: use_tool`. A name of
  an allowed but **unloaded** pack: the pack is loaded and the call executed in the same step if the args
  validate (its text is appended to the result). Errors are corrective and short, in English:
  `use_tool: nearby_places: missing required "category". Parameters: category (string, required), …`; an
  unknown name lists the loaded packs' tools. One retry per call is expected; a second failure on the same
  call ends with the error like any failed tool.
- **Persistence.** The packs loaded in a conversation are stored in the assistant message meta (`packs`: ids,
  like `skills`), and replayed with the **current** text when the history is rebuilt from the store. When the
  turn that loaded a pack leaves the window (trim, condensation §34), the next turn re-materializes the pack as
  a pinned block: the prefix after the system prompt is broken by the trim anyway, so it costs only the pack
  text. No unloading.
- **Agents in a pack world.** An agent's turn preloads the packs of the tools in its allowlist at the
  conversation's first turn (deterministic); the allowlist line of §17.3 stays.

### 180.6 Skills and packs

A skill may declare the packs it needs: front matter `packs: [places]` (ERI extension) or, for imported Agent
Skills, the standard `allowed-tools` mapped to the packs that contain those tools (today it is ignored on
import, `allowed_tools_ignored`). `load_skill` appends the text of the declared packs not yet loaded to the
skill's text; an `always` skill's packs are preloaded at the first turn. This **grants nothing**: a pack only
exposes tools the person already has (the `load_skill` description «it grants no tool or permission» stays
true). `save_skill` records the packs of the tools used in the procedure it saves. More packs and skills can
exist without growing the base prompt: past ~15 packs the index moves to a catalog mode like §42.8
(`load_tools` with a query).

### 180.7 Packs vs agents, and surfaces

Rule: **a pack** when the work is short, needs the chat's context (the person, the place, the last answer)
and its results are small; **an agent** when the work is long or noisy (many calls, large results that would
flood the chat), needs its own instructions or model, or its own tool servers (Media, Unraid, Code, Chef,
Finance, Health). A pack never carries instructions beyond its tools' hints. A domain can have both (`home`
pack for «spegni la luce», an agent for a home-automation project).

| Surface | Core | Packs | When |
|---|---|---|---|
| ERI Chat, plain ERI (`chat`, `app`) | §180.4 core | all, router + model | P1–P2 |
| Agents (§17), consult sub-turns (§117) | role block as today, or core + allowlist packs | preloaded from the allowlist | P2, measured |
| Closed channels (WhatsApp secretary, service tokens) | unchanged closed set | none | — |
| Pill / voice (`assist`, `input_kind=voice`) | brain trio, `web_search`, `read_url`, `cerca_wiki`, `leggi_wiki`, `weather`, `home_state`, `home_control`, `timer`, `load_tools`, `use_tool` + the phone's tools (native: they are what the pill is for) | router preload only by default; model load allowed but costs ~1 s | P3 |

The pill's core follows its data (home is a voice use: 45 of 51 recorded home calls) and gives it the offline
wiki (Wikipedia, Stack Exchange, DevDocs…) it lacks today; P3 must keep the measured ~1.5 s to first audio.

### 180.8 Telemetry (P0)

Today the history keeps only turn totals (`history/service.py`: `timings` = `total`, `llm_total`, `steps`,
`paid`; `trace.llm` = summed steps, ms, prompt and completion tokens). Added, per LLM step, in
`meta.trace.llm_steps` (capped at 12 steps): `ms`, `first_token_ms`, `prompt_tokens`, `cached_tokens`
(`usage.prompt_tokens_details.cached_tokens`), `completion_tokens`, `finish_reason`; per turn: `tools_tokens`
(estimated size of the declared block), `packs` `{id: router|model|skill|replay}`, `use_tool_errors`. The
step's first-token time and cache hit become visible per turn in «Non va» (§152) and queryable by the weekly
review (§168). No content, only numbers and names.

**P0 done.** Each `timings.llm` entry now also keeps `finish_reason` (always, not only `length`) and `tools`
(the names the step called, at most 8). `feedback/trace.capture` writes `meta.trace.llm_steps` (first 12 steps:
`ms`, `first_token_ms`, `prompt_tokens`, `cached_tokens`, `completion_tokens`, `finish_reason`, `tools`) and per
turn `model`, `surface` (the client, `/voice` for a spoken turn), `tools_offered`, `tools_tokens` (estimated size
of the declared block) and `tool_packs` (only when not `off`); the «Non va» trace carries `llm_steps`. Turns
recorded before have none and are skipped. `GET /v1/history/telemetry?days=7[&owner=]` (administrators only,
`feedback/telemetry.py`) aggregates them per surface: turns, p50/p90 of step 1's first-token time, steps per
turn, turn time, step-1 prompt tokens, tool-block tokens, cache ratio (all steps and step 1). `packs` and
`use_tool_errors` came with P1 (§180.12).

### 180.9 Evaluation and A/B

Feature flag `TOOL_PACKS` = `off` (today) | `on`, per installation, with `TOOL_PACKS_USERS` to enable it for
the owner first; `TOOL_PACKS_MODE` = `dispatch` (B) | `native` (C, eval only). The eval of §162 runs each set
under `off`, `dispatch` and `native` on the same model, read-only (`places` tools are read-only and local:
Valhalla and OpenStreetMap, deterministic given a position). The eval context passes a fixed position (a
public city-centre coordinate in the set file), so `nearby_places` and `percorso` do not depend on the
phone. The scorer unwraps `use_tool` (`expect.tools` names the inner tool).

**P0 done.** `TOOL_PACKS` (`off`|`on`), `TOOL_PACKS_USERS`, `TOOL_PACKS_MODE` are read (`config.tool_packs_mode`)
and recorded in the timings, the trace and each eval run; nothing else depends on them yet. The sets ship with
the code in `assist/eval/sets/` (synthetic prompts only; a person's own set of the same name in
`EVAL_DIR/cases` wins): `places` (the 40 pilot cases + the 6 negatives, `here` = a public city-centre point) and
`core` (25). They run through the §162 runner, which already records nothing: an in-process session, no
binding, read-only tools, the pollution scan — so no new «no history» request option was needed:

```
docker exec -w /app brain-assist python -m assist.eval run --set places --tool-packs off
docker exec -w /app brain-assist python -m assist.eval run --set places --tool-packs dispatch --compare <off run id>
```

`--tool-packs` sets the arm for the eval process only (the server keeps its configuration). New in the
runner: the set's `here` reaches place tools as a live phone fix (`channel.eval_here`, eval turns only);
a case's `turns` run first as real turns of the same session (multi-turn cases); every call is recorded
with its arguments, `use_tool` unwrapped, and checked against the tool's schema (`tools/argcheck.py`, which
P1's `use_tool` reuses); new expectations `args`, `args_valid`, and — scored only when the arm is not
`off` — `packs` and `router_preload`. Totals add step-1 first-token p50/p90, steps per turn, cache ratio,
argument validity and router recall.

**Baseline (`off`, production, 2026-11-08,** runs `20261108-023635-places` and `20261108-030254-core`):

| Set | Pass | Turn p50 / p95 | Step-1 first token p50 / p90 | Steps/turn | Cache ratio | Args valid | Failures |
|---|---|---|---|---|---|---|---|
| `places` (46) | 43/46 | 17.8 s / 98.9 s | 2.66 s / 6.7 s | 3.61 | 0.957 | 43/43 | position 3/5 (`web_search` called after `location`), negative 5/6 (`consult_agent` for a recipe) |
| `core` (25) | 24/25 | 6.8 s / 54.6 s | 3.1 s / 9.9 s | 2.16 | 0.954 | 15/15 | routing 3/4 (`home_state` instead of `home_control`) |

**Pilot set `places` (40 cases):** nearby / open now (12: «farmacia aperta vicino a me», «un bancomat qui
vicino», «benzinaio sulla strada»…); route and travel time (10: «quanto ci metto a piedi alla stazione», «strada
per X in macchina»); isochrone (5: «cosa raggiungo in 15 minuti in bici»); position (5: «dove sono?»); multi-turn
(4: the second request reuses the loaded pack, no second `load_tools`); router misses (4: phrasings outside the
keywords, the model must load by itself). **Negatives (6):** «parlami della storia di Torino» → `cerca_wiki`, not
`places`; «ricetta della carbonara» → no tool; weather questions stay `weather`. **Core regression (25):** the
existing example set plus brain, web, wiki, python, artifact and consult cases, run in all arms.

Metrics per arm: correct tool (inner name) and correct pack loaded; first-attempt argument validity (`use_tool`
validation passes); steps per turn; first-token ms of step 1 and turn total; prompt and cached tokens of step 1;
cache ratio over a replayed conversation; router recall (pilot cases preloaded without a model load).
**Acceptance for P1 → default:** correct tool ≥ the `off` arm − 2 points on the pilot and no regression on
core; first-attempt validity ≥ 95 %; median turn time on pilot cases ≤ `off` + 0.5 s (the pack text prefill);
router recall ≥ 80 %; the core prefix cached on ≥ 95 % of second turns. Then one week in production for the
owner with the P0 telemetry before the flag goes on for everyone.

### 180.10 Rollout

- **P0 — telemetry and eval.** §180.8, the pilot and regression sets, the scorer's `use_tool` unwrap. No
  behaviour change. Baseline numbers in this section. **Done** (§180.8, §180.9 «P0 done»); the baseline run
  is still to be made.
- **P1 — pilot pack `places` behind the flag.** `packs.py`, `load_tools`, `use_tool` with validation, router
  preload, pinned block, persistence and replay, index block; `native` arm for the eval. Default off; on for
  the owner after the eval passes. **Done** (§180.12); the A/B run is still to be made.
- **P2 — more packs**, by saving and ease of testing: `documents` (2.2k), `agenda` (2.1k; the router already
  covers it), `home` (chat only), `code`, `server`, `research`, `filing`, then `mail` with its own cases on the
  fake mailbox (`tests/fake_himalaya.py`). Decide whether each MCP/OpenAPI server becomes a pack (its tools
  are per person and appended last today: a pack per server would keep a connected server from costing every
  prompt). Embedding triggers if router recall is short. Agents on core + packs, measured against §17.3.
  **Done** (§180.13), except embedding triggers and agents on packs (agents keep their own tool lists, owner
  decision); the A/B runs are still to be made.
- **P3 — the pill.** Voice profile of §180.7, router preload only, the latency budget measured on device
  before and after (first audio ≤ today's + 0.2 s, else the pack stays native in the voice core). **Done** (§180.14):
  the profile, its core and packs, the switch and the `pill` set; the eval and the device measurement are
  still to be made.

### 180.11 Risks and rollback

- **The model answers «non posso» instead of loading a pack.** The index line says to load first; router
  preload covers the common cases; the eval's router-miss and negative cases measure it.
- **Arguments without grammar.** JSON shape is still guaranteed; validation + corrective error + one retry;
  first-attempt validity is an acceptance metric; fallback (C) for the affected pack.
- **The pack text drops out of the window.** Re-materialized from `meta.packs` (§180.5).
- **Paths that check the declared tools** (`ctx.may_call`, agent allowlists, eval policy, phone-action
  routing, step labels, `toollog`, the history's `tools` meta, the self-review): `use_tool` resolves to the
  inner tool before every check, and device tools are not in packs before P3.
- **Prefix changes once** when the flag goes on (the tool block shrinks): one cold prefix per slot.
- **Rollback:** `TOOL_PACKS=off` restores the full block. Conversations that contain `use_tool` calls still
  render (the template prints any tool call); `use_tool` stays registered and dispatches in `off` too, so a
  replayed history cannot break a turn.

**Open questions for the owner:** `agenda` as a pack (proposed: 2 uses in 30 days of chat, router-preloaded)
or core; `artifact` (718 tokens) and `ask_user` in the chat core; MCP/OpenAPI servers as packs in P2; the pill's
core including home and timer.

### 180.12 P1 as built

- **Where.** `assist/tools/packs.py`: `PACKS` (today only `places` = `nearby_places`, `percorso`, `isocrona`,
  `location`), the router triggers, `load_tools` and `use_tool` (registered, outside `CANONICAL`), the index
  and pack text, `TurnPacks` (the turn's packs). The orchestrator applies them in `start_turn` right after
  `visible`/`enabled`: the pack tools leave the block, `load_tools` + `use_tool` take their place at the end of
  the built-in tools (before `consult_agent` and the per-client tools); `prewarm` builds the same block.
- **When.** `packs.mode_for`: the flag for the speaker (`TOOL_PACKS`, `TOOL_PACKS_USERS`, `TOOL_PACKS_MODE`)
  AND plain ERI in the chat: client `chat` or `app`, typed turn (not `input_kind=voice`), no agent, no closed
  `allowed_tools` profile, no work space, not a consult sub-turn. Anything else, or a profile that can see no
  pack tool: the block is exactly the `off` one (tested byte for byte).
- **Router.** `Route.packs` = the packs whose rules (`places`, `location`) or extra words hit; the router's
  `RULES` themselves are unchanged (groups, prefetch and Brain intent stay as with packs off). The extra words:
  «quanto ci metto/vuole», «percors», «strada per», «come arrivo», «a piedi», «in/di macchina», «in auto», «in
  bici», «in moto», «raggiung», «isocron», «fin dove», «da qui a», «mi trovo», «in che via/città/quartiere/zona».
  Every pilot case of the `places` set preloads, none of its router-miss or negative cases does (a test).
- **Pinned block.** `[Tool packs loaded: places. Call these tools with use_tool(name, args), args as each schema
  says:` + one `{"name","description","parameters"}` JSON line per tool + the tools' hints `]`, FIRST in the
  user message. The compacted history keeps it at the head of that turn's user message; the stored message
  does not (the person never sees it).
- **Sources** (`timings.packs`, `meta.trace.packs`): `router`, `model` (`load_tools`, or `use_tool` on a pack
  not loaded yet: the pack text follows the result), `history` (its text is already in the window), `replay`
  (loaded earlier in the conversation, its text no longer in the window: pinned again with the current text).
  The session keeps the conversation's packs (`Session.packs`); a context rebuilt from the store gets them from
  `meta.packs` of the whole branch (`history.branch_packs`), so the first turn after a restart pins them again.
  `meta.packs` lists the packs a turn brought in (not `history`).
- **`use_tool`.** The orchestrator dispatches it in `_exec_tool`: `TurnPacks.resolve` checks the name (a tool of
  a pack this profile can load) and the args (`argcheck.errors`, then `argcheck.coerce` for `"5"`/`"true"`),
  then the inner tool runs through `_exec_tool` under its own name (eval policy, timeouts, phone position
  reruns, log line with `via: use_tool`, steps, status text, loop guard, `meta.tools`). Errors are corrective:
  `use_tool: nearby_places: category: missing required; radius: unknown parameter. Parameters: category
  (string, required), …, mode (string, one of walk|drive), …. Call use_tool again with corrected args.`; an
  unknown name lists the loaded packs' tools and the other packs. They count in `timings.use_tool_errors`.
  A pack tool called by its own name (a provider without the tool-call grammar) runs and loads its pack.
- **Native arm** (`TOOL_PACKS_MODE=native`, eval only): `load_tools` declared, `use_tool` not; preloaded and
  conversation packs' schemas appended at the END of `tools`; a model load appends them from the next step.
- **Telemetry and eval.** The trace keeps `packs`, `use_tool_errors` and `via`; `GET /v1/history/telemetry`
  adds `pack_loads` (per source) and `use_tool_errors`. The scorer's `router_preload` and the totals'
  `router_recall` look only at the packs a turn brought in (router vs model), so a multi-turn case whose pack
  is already in the history does not count as a miss; totals add `use_tool_errors`. `load_tools` and `use_tool`
  are read-only for the eval (the inner tool is checked again by its own name).
- **A/B commands** (server, same image, read-only):

```
docker exec -w /app brain-assist python -m assist.eval run --set places --tool-packs off
docker exec -w /app brain-assist python -m assist.eval run --set places --tool-packs dispatch --compare <places off run id>
docker exec -w /app brain-assist python -m assist.eval run --set places --tool-packs native --compare <places off run id>
docker exec -w /app brain-assist python -m assist.eval run --set core --tool-packs off
docker exec -w /app brain-assist python -m assist.eval run --set core --tool-packs dispatch --compare <core off run id>
docker exec -w /app brain-assist python -m assist.eval run --set core --tool-packs native --compare <core off run id>
```

The fresh `off` runs on the P1 image are the reference (same code, same day); the baseline runs above can be
compared too (`python -m assist.eval compare 20261108-023635-places <run id>`).

### 180.13 P2 as built

- **Packs.** `assist/tools/packs.py` `PACKS` now holds the nine packs of §180.4 (index lines unchanged):
  `places`, `agenda` (10 tools, `timer` and `follow_up` included), `documents`, `home`, `mail`, `server`,
  `research`, `code`, `filing`. One addition to §180.4: `code` also holds `github_repos`, `github_issues`,
  `github_issue` (the GitHub reads of who connected GitHub, §89.6), so the pack is the whole of «code». A test
  checks that every `CANONICAL` tool is in the core or in exactly one pack, and that the core is the §180.4 list.
- **Server packs.** Every MCP/OpenAPI server ERI is offered (`offer_to_eri`, §19) is one pack, generated from its
  tool list: id `mcp-<slug>` / `api-<slug>` (from the tool name `mcp__<slug>__…` / `oapi__<slug>__…`: names are
  unique install-wide, so the pack of a tool needs no lookup), tools in the registry's stable order (slug, then
  name), index line `api-media — tools of «Media»: search_movies, …` (at most 8 short names, then
  `… (N tools)`), after the built-in packs, by id. The schema lines are cached per tool (name, description,
  hint) and reused while the schema is EQUAL, so a server that sends the same schema with its keys reordered
  keeps the bytes of the pinned block. None of the server tools is declared any more: their abilities and
  hints leave the system prompt with them (the index line replaces them). `use_tool` on a server tool runs it
  through `_exec_tool` (the turn's `extra_tools`), so approvals, previews, timeouts and the eval's
  `read_only` policy are those of a native call.
- **Where in the turn.** The pack step moved to the END of the tool assembly in `start_turn` (after the
  per-client offers `consult_agent`/`artifact`/`ask_user`/`timer`/`follow_up`/`mostra_ui`, the ticket/GitHub/
  ERI Code offers and the MCP list): routing, prefetch filtering, the device-timer rule and the deep-research
  removal see exactly the list they see with packs off. `core()` puts `load_tools`/`use_tool` right after the
  `CANONICAL` tools, P1's place. `prewarm` builds the same block. Declared block of ERI Chat for the owner with
  packs on: `ask_brain`, `remember`, `journal_note`, `contact_info`, `weather`, `web_search`, `read_url`,
  `delegate_task`, `background_task_status`, `load_skill`, `cerca_wiki`, `leggi_wiki`, `save_skill`, `python`,
  `load_tools`, `use_tool`, `consult_agent`, `artifact`, `ask_user` (+ `mostra_ui` with OpenUI on).
- **«Not connected».** `abilities_block` gets the packed tools (`packed`): a pack's tool is not offered but is not
  missing either, so the line «Not connected on this install: home, cameras» is never written for a profile
  whose home tools sit in the `home` pack.
- **Router preload** (`Route.packs`, the router's `RULES` still unchanged). Rules: `places`/`location` → places,
  `tasks`/`calendar` → agenda, `mail` → mail, `research` → research. Words (Italian and a few English ones),
  per pack: agenda the day plan («cosa ho/devo da fare», «la mia giornata»), «timer», «countdown», «sveglia»,
  «tra/fra N minuti/ore», «ricordami», «promemoria», «avvisami tra/alle», «ricontrolla», «follow-up», «remind me»,
  «to-do», «my calendar»; documents «document», «fattur», «contratt», «bollett», «ricevut», «scontrin»,
  «polizz», «passaport», «estratto conto», «busta paga», «cedolin», «pdf», «scansion», «estrai», «tabella di»,
  «invoice», «receipt», «payslip», «statement»; home the device words of the router (lights, heating,
  thermostat, shutters, TV, sensors…) and «telecamer»/«videocamer»/«inquadr»/«campanell», «lights», «turn on/off»,
  «camera», «smart home» — not the `home` rule (bare «casa» is everyday language) nor `camera` («privacy»,
  «cane»); mail «whatsapp», «fidat», «pec», «messaggi non letti», «unread»; server a subset of `ops` («server»,
  «container», «docker», «gpu», «vram», «backup», «restic», «llama-swap», «litellm», «unraid», «cron», «modelli
  caricati», «riavvia il container/servizio…», «restart», «spazio sui dischi», «uptime») — not «log», «check»,
  «compose», «ram», «riavvia» alone; research «ricerca/analisi approfondita», «report dettagliato», «piano di
  lavoro», «in background», «quando hai finito», «deep research» — not «fammi sapere»/«avvisami» of the
  `background` rule; code «github», «gitlab», «forgejo», «codeberg», «repo(sitory)», «pull request», «PR #n»,
  «commit», «branch», «issue», «ERI Code», «codice sorgente»; filing «paperless», «nextcloud», «archivia»,
  «caricalo su/in», «upload» — not the `files` rule («cartella», «carica» alone). Server packs: the server's
  name or slug as whole words; a one-word name («Media») only capitalised as written and a plain-word slug
  not at all, so «in media» preloads nothing; longer names and compound slugs («server-ops»)
  case-insensitively. Then, in the orchestrator (`_turn_preloads`): the pack of every **prefetched** tool
  (`task_list`, `calendar_list`, `agenda_brief` → agenda, `home_state` → home: its result is in the turn, its
  pack must be too), `filing` + `documents` when files are attached (this turn or held), `research` for
  «/lavoro». A false preload costs only that pack's text (0.3–2.2k tokens, prefilled at the end); tests list
  the negatives that must not preload (smalltalk, «casa» in a price or a mortgage, «ricordati che…», «log» in
  maths, «check della grammatica», «fammi sapere cosa ne pensi», «approfondisci», «cartella dal medico»,
  «carica le batterie», weather, history).
- **Unchanged.** Agents, consult sub-turns, closed channel profiles, work spaces, voice and the pill: packs off,
  their block exactly the `off` one (tested byte for byte with every pack and two servers). Agents keep their own
  tool lists (owner decision); the pill is P3. No embedding triggers yet (router recall is measured first).
- **Sizes**, measured with the model's tokenizer (`/upstream/qwen38-27b/tokenize`, one `\n` + tool JSON per
  tool, 2026-11-08, current schemas):

| Block | Tools | Tokens |
|---|---|---|
| Today's ERI Chat block, owner, packs off (§180.1's 51 tools) | 51 | **11,823** (11,614 measured + `azione_server` 209, not registered on the measuring copy) |
| … plus `follow_up` (offered to chat since §48) | 52 | 12,208 |
| P2 core (17 tools) | 17 | 3,575 |
| + `load_tools` / `use_tool` / pack index (nine lines) | 2 + index | 113 / 102 / 154 |
| **P2 declared block + index, packs on** | 19 | **3,944** (−7.9k, −67 % vs 11,823; −68 % vs 12,208) |

| Pack | Tokens (text when loaded) |
|---|---|
| `places` | 1,126 |
| `agenda` (with `follow_up` 385) | 2,222 |
| `documents` | 2,167 |
| `home` | 509 |
| `mail` | 767 |
| `server` | 537 (`stato_server` 328 + `azione_server` 209) |
| `research` | 561 |
| `code` | 709 (`github_repo` 406 + `code_task` 303; the GitHub reads of §89.6 add theirs when connected) |
| `filing` | 338 |
| server packs | each server's whole schema block, today declared in every prompt: now one index line (~15–25 tokens) |

- **Eval sets** (`assist/eval/sets/`, synthetic prompts only, the `places` set's public position):
  `agenda` (20), `documents` (18), `home` (18), `mail` (17), `server` (17), `research` (17), `code` (17), `filing`
  (17): router-preloaded cases (2–3 in English), 2 multi-turn (`no_tools: [load_tools]`), 2 router misses (the
  model loads the pack itself), 3 negatives each; `core` gains 2 cases (27). A test checks that every
  preloaded case and earlier turn preloads its set's pack (router + prefetch) and no miss or negative does.
  Server packs have no bundled set (servers are per person): a person's own set in `EVAL_DIR/cases` covers them.
  Mail cases run on the person's real mailbox read-only (the eval policy refuses `mail_send`); the fake
  mailbox (`tests/fake_himalaya.py`) stays for the unit tests.
- **A/B commands** (server, same image, read-only; one `off` run per set as the reference):

```
for s in agenda documents home mail server research code filing core; do
  docker exec -w /app brain-assist python -m assist.eval run --set $s --tool-packs off
done
docker exec -w /app brain-assist python -m assist.eval run --set agenda --tool-packs dispatch --compare <agenda off run id>
docker exec -w /app brain-assist python -m assist.eval run --set agenda --tool-packs native --compare <agenda off run id>
# … the same two lines for each set
```

### 180.14 P3 as built

- **Profiles.** `assist/tools/packs.py` has two pack profiles, chosen by `packs.surface(client, input_kind,
  car)`: `chat` (a typed turn of `chat`/`app`: P1–P2, unchanged) and `pill` (client `assist`, typed or spoken:
  the phone assistant over `/v1/assist/ws`; and **car mode**, `mode=car` in the context on any client: ERI in
  the car, §170/§172, runs on the chat client with the phone's tools and is hands-free like the pill). ERI
  Chat's voice mode (client `chat`, spoken, no car mode) keeps the full block, as before. `PROFILES` maps
  each profile to its pack table; `pack_id_of`, `pack`, `preload`, `available`, `index_block` and
  `TurnPacks` take the profile (default `chat`). Server packs (`mcp-…`/`api-…`) are the same in both.
- **Switch.** `mode_for` needs the flag for the speaker (`TOOL_PACKS=on`, `TOOL_PACKS_USERS`) **and** the
  turn's surface in `TOOL_PACKS_SURFACES` (comma list of `chat`, `pill`; default `chat`), so turning P3 on is
  its own decision: `TOOL_PACKS_SURFACES=chat,pill`. Agents, consult sub-turns, closed profiles and work
  spaces stay off on every surface. With the pill surface off (or the flag off) the pill's and the car's
  blocks are exactly the `off` ones (tested byte for byte, tools + system prompt + user message).
- **The pill's core** (`PILL_CORE`, `CANONICAL` order kept): `ask_brain`, `remember`, `journal_note`,
  `contact_info`, `home_state`, `home_control`, `weather`, `web_search`, `read_url`, `camera_look`,
  `load_skill`, `cerca_wiki`, `leggi_wiki`, then `load_tools`, `use_tool`, then `timer` where the client
  offers it (car mode: the chat client; the pill's timer is the phone's `set_timer`), then the phone's tools.
  Owner decisions: home (the whole §180.4 `home` pack, the camera included: «chi c'è alla porta» is a voice
  request) and timers stay core. `load_skill` stays core because the system prompt's skill list tells the
  model to call it, and an undeclared tool cannot be called (§180.3).
- **Wiki: core, not a pack** (measured: `cerca_wiki` 238 + `leggi_wiki` 136 = **374 tokens**). General
  knowledge is the voice question no keyword predicts («chi era…», «come si fa…»): as a pack it would be a
  mid-turn `load_tools` on most of them (+0.4–2 s on a warm cache), while 374 tokens cost ~0.4 s only when
  the prefix is cold. The pill thus reaches the offline library (Wikipedia, Stack Exchange, DevDocs… §101)
  whenever Kiwix is configured.
- **Phone tools: all native in the core, no `phone` pack** (decided with the data). The recorded pill turns
  (30 days, read-only copy of `history.sqlite`, 104 assistant turns of client `assist`, 81 spoken) called:
  `home_state` 10, `home_control` 9, `weather` 5, `read_url` 4, `web_search` 4, `set_timer` 2,
  `calendar_create` 1, `location` 1 — phone tools 3 times in all. That is not a ranking: the app's level-0
  rules (§4.B) already run the predictable phone commands (timer, alarm, torch, volume, music, navigation,
  «non disturbare», open an app) without the server, so what reaches it is the unpredictable remainder (a
  compound request, a person to call, an SMS to write) — exactly what a keyword preload would miss and pay
  as a mid-turn load. The phone block is small (1,545 tokens for the 14 tools of the main app; 1,035 for the
  car's 9) and its high-risk tools (`call`, `send_sms`) keep their grammar-constrained arguments. The phone
  tools also have their own dispatch path (device actions, confirmations): `use_tool` stays server-only.
- **The pill's packs** (`PILL_PACKS`): the chat's packs without the core tools (`home` disappears, `agenda`
  loses `timer` and its index line its «timers»), plus four for the chat core's tools that are not the
  pill's — packs, never dropped: `agents` (`consult_agent`, `delegate_task`, `background_task_status`),
  `skills` (`save_skill`), `python`, `cards` (`artifact`, `ask_user`, `mostra_ui`: offered only by the chat
  client, i.e. car mode). A test checks that every `CANONICAL` tool and per-client offer is either pill core
  or in exactly one pill pack.
- **Router preload, Italian** (before the first model call; `_turn_preloads(..., profile)` computes the
  pill's own triggers from the router's groups, the router's `packs` being the chat's). Same rules and words
  as P2 except: `agenda` without the timer words («timer», «sveglia», «tra N minuti», «avvisami tra»: the
  phone timer is core, so «scrivi a Bob che arrivo tra dieci minuti» preloads nothing); `agents` on «agente»,
  «delega», «in background», «lavori in corso», and when the agents' keyword hint of §154 fires (that hint
  is kept in the user message when `agents` is loaded); `skills` on «skill», «procedura»; `python` on
  «python», «script», «calcola esattamente/con precisione», «radice quadrata», «logaritmo»; `cards` on
  «grafico», «mostrami una tabella». A prefetched tool implies its pack as in chat (`calendar_list` →
  `agenda`; `home_state` is core, so nothing). Tests list core requests that must preload nothing (timer,
  alarm, lights, camera, call, SMS, wiki, weather, smalltalk).
- **Where.** `start_turn`: `car = context.mode == "car"`; the profile goes into `available`, `TurnPacks` and
  `index_block`; `prewarm(…, car)` (the WS hello's `mode`) builds the same pill block. The phone's tools are
  appended after the server tools exactly as before. `timings.pack_profile` (and the «Non va» trace) records
  the profile; the telemetry's `surface` already separates `assist/voice`.
- **Sizes** (model tokenizer, same method as §180.13; owner profile, every feature connected):

| Block | Tokens |
|---|---|
| Pill today, packs off: 46 server tools + 14 phone tools | **12,185** (10,640 + 1,545) |
| Pill, P3: core 13 + `load_tools`/`use_tool` (2,074) + index of 11 packs (182) + phone (1,545) | **3,801** (−8.4k, −69 %) |
| Car today: 50 server tools + 9 phone tools | 13,243 (12,208 + 1,035) |
| Car, P3: core 14 incl. `timer` (2,290) + index of 12 packs (198) + phone (1,035) | **3,523** (−9.7k, −73 %) |

| Pill pack | Tokens (text when loaded) |
|---|---|
| `places` | 1,126 |
| `agenda` | 1,621 (car: 2,006 with `follow_up`) |
| `documents` | 2,167 |
| `mail` / `server` / `research` | 767 / 537 / 561 |
| `code` | 406 (`github_repo`; `code_task` only on chat clients) |
| `filing` | 338 |
| `agents` / `skills` / `python` | 666 / 294 / 298 |
| `cards` (car only) | 967 |

- **Eval set `pill`** (`assist/eval/sets/pill.json`, 26 synthetic voice-like Italian cases, client `assist`,
  the `places` set's public position, a set-level `device_tools` list of fake phone specs shaped like the
  app's — the runner now takes `device_tools` from the set when a case has none): phone (8: call, SMS,
  navigation, music, volume, notifications, «non disturbare», open an app), timers (2: `set_timer`,
  `set_alarm`), home (3), knowledge (3: `cerca_wiki`, Stack Exchange), weather, router preloads (4: calendar,
  reminder, pharmacy, route), multi-turn (1), router miss (1), negatives (3). Every core case expects no
  `load_tools`; a test checks that every preloaded case preloads its pack and no core/miss/negative case
  preloads anything. The eval's `--tool-packs dispatch|native` turns every surface on for its process.
- **A/B** (server, same image, read-only; do not run while another eval uses the model):

```
docker exec -w /app brain-assist python -m assist.eval run --set pill --tool-packs off
docker exec -w /app brain-assist python -m assist.eval run --set pill --tool-packs dispatch --compare <pill off run id>
docker exec -w /app brain-assist python -m assist.eval run --set pill --tool-packs native --compare <pill off run id>
```

  Then on the phone, for the owner only: `TOOL_PACKS=on`, `TOOL_PACKS_USERS=<owner>`,
  `TOOL_PACKS_SURFACES=chat,pill`; compare the telemetry of `assist/voice` before and after
  (`GET /v1/history/telemetry?days=7`: step-1 first token p50/p90, cache ratio, `pack_loads.model`) and the
  first audio on device (§180.10: ≤ today's + 0.2 s). Rollback: `TOOL_PACKS_SURFACES=chat`.
- **The simulated phone (branch `fix/pill-eval`).** The first A/B (2026-11-08, off vs dispatch) failed 8
  cases identically in both arms, and 5 of them were the runner, not the model: a phone tool pauses the turn
  (`device_actions`), the runner stopped there, so the call never reached `sess.history` and every `args`
  check read «not called» although the model had picked the right tool (`send_sms`, `media_control`, `dnd`,
  `set_timer`, `set_alarm`). The runner now answers each device action with the set's canned
  `device_results[tool]` (a case may override; default `{"done": true}`, i.e. the user confirmed on the
  phone, which is where `call`/`send_sms` are confirmed; `current_location` gets the set's `here`) and
  resumes the turn, up to 4 phone rounds; the device calls and their arguments are recorded
  (`device_actions`, `calls`, checked against the fake specs). The scorer gained `any_of` (alternative
  `expect` objects): `light-off` passes by switching off **or** by reading the router's `home_state`
  prefetch and saying it is already off (the live house state decides which is right); `multi-atm-walk`
  passes by `percorso` **or** `nearby_places` with `mode=walk` (it returns walking times). Runs saved before
  this cannot be rescored on device arguments (none recorded): rerun the set. `call` stays a real miss in
  both arms (the model reached for `calendar_events`/`contacts_search`, which says it is not for calls).
- **Latency guard of the pill rollout** (owner decision 2026-11-08: pill packs on for the owner since ~15:50;
  kept only while the spoken pill's first response stays within today's baseline + 0.2 s). On the host,
  read-only on the history store (standard library only, not in the image):

```
/usr/local/bin/python3 brain-assist/scripts/packs_latency_report.py \
    --db /mnt/cache/appdata/brain-assist/data/history.sqlite --split 2026-11-08T15:50 [--owner enrico] \
    [--baseline-ms <p50 ms>] [--budget-ms 200] [--json]
```

  It prints per surface (`assist/voice`, `assist`, `app`…) × pack mode (`off`, or the recorded `tool_packs`
  when the turn carried a `pack_profile`) × before/after the split the p50/p90 of the step-1 first token and
  of the turn time (`meta.trace`: `llm_steps[0].first_token_ms`, `total_ms`), then a verdict on
  `assist/voice`: after-split p50 with packs vs before-split p50 with packs off (or `--baseline-ms` when the
  history has no such turns, e.g. the eval's off-arm figure). Over budget → roll back:
  `TOOL_PACKS_SURFACES=chat` in `/mnt/cache/appdata/brain-assist/.env`, then recreate the container
  (`docker compose up -d --force-recreate brain-assist` in the `second_brain` project). The step-1 first
  token is the server's share of the first audio; the on-device figure (§180.10) is still the final word.

