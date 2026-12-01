## 154. ERI Chat delegates to the specialist agents: routing, brief, relay, background (2026-11-04, branch `feat/chat-delegation`, stacked on §152)

**Why.** `consult_agent` (§117) existed but was called **0 times in 14 days** of real use. Causes, from the code and the stored turns: (1) the roster lines were the agents' Italian marketing descriptions cut at 160 characters (one agent had no line at all) and said what an agent does, never what it is not for; (2) the rule was one generic sentence («for example personal finances or health») after a long abilities line, while main ERI holds general tools that look adequate (`web_search`, `deep_research`, `ask_brain`): a health question went to a deep research, a request for a server's logs got «non ho accesso»; (3) the tool description discouraged its use («it can take a minute», «it does not see this conversation: put everything in `question`»); (4) every consult cost an extra ERI rewrite of the agent's answer. Replayed offline on the real model with the old prompt and the old agent lines: 72 % routing accuracy, 58 % of the delegable questions delegated; in one probe main ERI **invented** a container's state and log lines instead of asking the server agent. Main ERI keeps every tool it had: nothing is removed.

### 154.1 Routing

- **Roster.** `ROSTER_HEAD` rewritten as a decision rule: delegate when the request needs an agent's data or tools (you have no other way to know them: never from memory or general knowledge); prefer the agent in its domain over the general tools; answer yourself when your own tools cover it or it is small talk; two domains → one call per agent in the same step (they run in parallel, the step's calls are gathered); the brief in `context`; relay by default, `relay=false` to combine; `background=true` for long work. Still generated, still constant per agent set (prompt cache).
- **Lines.** `summary` may be up to **240** characters (was 160): «what it is for. Not for: …», English (model-facing). The packaged presets (`eri-agenda`, `eri-tarot`, `eri-chef`, `eri-finance`, `eri-health`) ship one.
- **Keywords → per-turn hint.** New optional agent field **`keywords`** (`meta.keywords`; `POST/PATCH /v1/agents`, in `GET`, export/import, version restore; at most 30, each ≤ 40 characters, lowercase; whole words or phrases, a final `*` = word prefix). When the person's message contains an agent's keywords, plain ERI's **user message** (never the system prompt: cache) gets one line: `[Routing hint (from the agents' keywords, may be wrong): this request may belong to X (matched: …) …]`, at most `CONSULT_HINT_MAX` agents, most hits first. Not in an agent's own chat, not in a Deep Search turn. `CONSULT_HINT=0` turns it off. Web Studio: «Parole chiave (per ERI)» under «A cosa serve (per ERI)» (comma-separated). Android has no Studio form for these fields (as for `summary`): nothing to keep at parity.
- **Tool description** (`consult_agent`): when to use it, what the agent sees, relay and background, parallel calls for two domains. New optional parameters `relay` (boolean, default true) and `background` (boolean, default false).

### 154.2 The brief (context handoff)

The agent reads `consult.brief(question, context, recent)`: the self-contained question, then one bracketed block «Context from the conversation with ERI» with ERI's `context` («What ERI knows or already tried») and the person's last `CONSULT_RECENT_TURNS` (3) messages of the chat, each ≤ 300 characters (multimodal text parts only), the block at most `CONSULT_CONTEXT_CHARS`. Never the whole history, never ERI's tool results. The person's attachments held by ERI's session and the turn's image go to the sub-turn too (an agent can read the PDF or photo the person sent to ERI).

### 154.3 Relay: no telephone game, one model round less

- A successful consult with `relay` (the default) appends `{agent, text}` to `ToolContext.relays` (the full answer up to `CONSULT_RELAY_CHARS`, 12 000) and tells ERI «It is shown to the user as it is, under its name».
- When **every** call of a step is a `consult_agent` that relayed (no phone action), the turn **ends there**: the reply is the agents' answers in call order, each under its name — `**ERI Finance:**\n\n…` on chat clients, `ERI Finance: …` where the reply is read aloud or sent as plain text (`prompt.style_for`). It is streamed as one delta (like `_summary_step`), its `[n]` already renumbered into the turn's sources, recorded like any answer; `timings.relayed` lists the agents. ERI's own rewrite step is skipped.
- Otherwise (another tool in the same step, a failed consult) the turn goes on and the relayed results are rewritten to «It was NOT shown to the user: … keep its figures and quotes exactly and say which agent said what» (`consult.unrelay`).
- `relay=false`: the answer goes back to ERI with the same instruction (figures and quotes kept, the agent named).
- Never relayed: an empty answer, an error, a sub-turn stopped by its loop guard (`timings.loop_stopped`: ERI says the agent stopped and offers a background retry or a chat with it), and a draft ERI cannot confirm itself (ERI says where to confirm it).

### 154.4 Confirmations and approvals

- The sub-turn runs under **ERI's session id** (`_sub_turn`): a two-step draft an agent's tool prepares (`mail_send`, `calendar_add`/`calendar_move`, the upload tools: `{id, tool, text}`) is bound to the session where the person's «sì» arrives. When ERI itself can call that tool (`ctx.may_call`), the Sì/No card is passed on (`ctx.confirm`) and the tool result starts with «… Only if their NEXT message says yes, call `<tool>` with confirm_id="…"» (first: the history keeps a tool result's head). A tool only the agent has: no card in ERI's chat, ERI points to a chat with the agent.
- Approvals asked by the agent's MCP/OpenAPI tools are unchanged (§117.3): the card names the agent, belongs to ERI's conversation and its outcome resumes there (§26.5).

### 154.5 Background consults (§151 follow-through)

`background=true` (only with a conversation, never in a long job's step, never on WhatsApp: there the answer would reach the app instead) queues a job of origin **`consult`** (`bgtasks.ORIGIN_CONSULT`, meta `{agent_id, agent, text, client}`, goal «<agent>: <question>»); the same agent and question still queued/running in the conversation is returned instead of a second job. The worker runs `consult.run_job`: the agent's sub-turn on the background lane, up to `CONSULT_BG_MAX_STEPS` (12) steps and `CONSULT_BG_TIMEOUT_S` (540 s); its answer under the agent's name is the job's report (up to 24 000 characters in the chat, 300 in the push). `consult` is in `bgtasks.FOLLOW_THROUGH`: the report lands in the chat and ONE continuation turn finishes the request (§151.A). A consult that times out tells ERI to call it again with `background=true`.

### 154.6 Channels

WhatsApp (owner and partner: open profile) and voice get the same mechanism; the relayed reply is plain text («ERI Finance: …») sent or spoken in the same channel. Closed profiles (couple group, secretary, follow-up runs) still never get `consult_agent` (§117.2).

### 154.7 Routing eval

`assist/agents/routing_cases.json`: 30 generic Italian questions → the expected agent(s) by a part of their name, or none (timers, weather, lights, small talk, a quick mail or calendar look, a pharmacy nearby), one cross-domain case; plus the offline roster (agent names and keywords, the same words as the packaged presets — a test keeps them equal).

- **Offline** (CI): `python -m assist.agents.routing_eval` scores the keyword hint over the fixture roster (an expected agent must be among the hinted ones; «none» must get no hint). Test: ≥ 90 %, every «none» case clean. Being the words the cases were written against, it guards regressions of the matcher and the words, not the model.
- **Live** (owner, read-only): `docker exec -w /app brain-assist python -m assist.agents.routing_eval --live --user <id>` builds the real first step of a plain ERI turn of that user (system prompt, tools, roster, hint) and asks the model once per question on the background lane; the `consult_agent` calls are the prediction (exact match). No tool runs, nothing is recorded.

Measured on 2026-11-04 (qwen38-27b, the owner's 9 agents, three runs each): **old prompt and agent lines 70–74 %** (delegated 10–11/18); new prompt and lines without the hint 87–97 %; **with the hint 90–97 %** (delegated 18–20/21); never a false delegation (9/9 «none» in every run). Remaining misses: «organise my week» answered with ERI's own calendar tools; a vague download request answered with a clarifying card.

### 154.8 Latency (measured 2026-11-04, real stack, read-only, nothing recorded)

Same question, warm prompt cache: direct chat with the agent 22.8–31.1 s; **via ERI with relay 9.3–19.9 s** (ERI's routing step 2.0–5.4 s; one more run, 28.2 s, ended on the agent's loop guard, which is why such an answer is no longer relayed); the sub-turn took fewer steps than the direct chat, probably because `CONSULTED` asks for one complete reply; via ERI with `relay=false` (ERI rewrites) 12.3–29.1 s, ERI's own model time +2–5 s — and in that run the rewrite turned «15 015 MiB of 16 311 (92 %)» into «(60 %)». The first call after a roster change pays one cold prefix (13.8 s once). A tax question through ERI Fiscale (chat channel, 5 runs, delegated and correct every time) took 116–193 s: each call to the tax-law server takes 20–30 s; asking the agent to put its searches in one step (they run in parallel) brought the agent's part from ~190 s to 96–150 s. For such agents `background=true` or a faster tax-law server is the next lever.

### 154.9 Data on this install (not code)

The agents' `summary` and `keywords` and two new agents (owner's, private) are data written through the agents/MCP API; `agents.sqlite` and `mcp.sqlite` were backed up first. New: **ERI Posta** (mail triage and reply drafts with the mail tools; `mail_send` stays a draft + Sì/No) and **ERI Fiscale** (the install's Italian tax-law MCP server, registered agent-only with `offer_to_eri` off and its seven read tools marked read; plus web search for this year's deadlines and French law). Not created: a «documents» agent — main ERI already has the same document tools (`elenca_documenti`, `conta_documenti`, `estrai_da_documenti`) and §151's follow-through; a specialist would add a hop without adding a tool.

### 154.10 Environment

| Variable | Default | Meaning |
|---|---|---|
| `CONSULT_HINT` | `1` | `0` = no per-turn routing hint |
| `CONSULT_HINT_MAX` | `2` | agents named in one hint |
| `CONSULT_NUDGE` | `nudge` | strong match: `nudge` = firm instruction, `ask` = ERI asks first with a question card (§22), `off` = soft hint only |
| `CONSULT_RECENT_TURNS` | `3` | the person's recent messages in the brief |
| `CONSULT_RELAY_CHARS` | `12000` | a relayed answer's length cap |
| `CONSULT_BG_MAX_STEPS` | `12` | tool steps of a background consult |
| `CONSULT_BG_TIMEOUT_S` | `540` | time for a background consult |

**Tests.** `brain-assist/tests/test_consult_delegation.py` (keywords API and cleaning, matcher words/prefixes/ranking, hint in the user message with an identical system prompt and tool block, hint off and in agent chats, the brief and its bounds, the earlier messages reaching the agent, relay ending the turn with no ERI step, plain text for voice/WhatsApp, two agents relayed in order, a mixed step going on with «NOT shown», `relay=false`, failures never relayed, a loop-stopped agent never relayed, the confirmation card only when ERI can confirm, ERI's session id and attachments in the sub-turn, background job + report + no duplicate, WhatsApp never in background, the offline eval and its CLI, presets equal to the eval roster); `test_consult_agent.py` adapted (`relay: false` where ERI answers), `test_bg_followthrough.py` (`consult` follows through), `test_agent_studio.py` (the presets' keys); `mem0-dashboard/tests/agents.test.mjs` (keywords in the form round trip, `parseKeywords`).

### 154.11 Strong-match nudge and the consult card (2026-12-01)

**Why.** An owner's French micro-entreprise VAT question went to the web: ERI Fiscale's keywords were Italian («iva», «tasse», «tax»…) and its summary says «Italian tax law», so no hint was written at all and the local model used its own search; it consulted the agent only when reminded.

- **Concepts.** `consult.CONCEPTS`: words that mean the same in it/en/fr (iva/vat/tva, tasse/tax/impôts, forfettario/micro-entreprise/urssaf, speso/spent/dépensé…). An agent whose keywords name one also answers to the others. Whole words only, as before.
- **Strong match.** Two different keywords, or one keyword in a real question or request (`consult.is_request`: «?», or it opens with a question word or an asking verb, at least 4 words). «Ho pagato le tasse stamattina» stays a soft hint.
- **Nudge** (default, `CONSULT_NUDGE=nudge`), in the user message like the hint (the system prompt stays constant): «your FIRST action must be consult_agent with that agent: no web_search, ask_brain or other tool first». `ask`: the line tells the model to put ONE question card «Do you want me to consult X?» (needs `ask_user`; otherwise the nudge). The model still makes the call: the server does not call the agent for it.
- **Once per agent per conversation** (memory, keyed by conversation id, 6 h): after a nudge or a consult of that agent, later matches get the soft hint only. Not in an agent's own chat, not in Deep Search (as the hint).
- **Consult step.** The `consult_agent` step also carries `think` (the specialist's own reasoning, ≤ 8000 characters, live as it streams and stored with the step) and `at` (start, epoch ms); `sub` keeps up to 24 calls. Stored with the assistant message only: nothing for a temporary chat (§713), which has no stored steps.
- **Consult card** (Android, iOS, desktop: shared `chatui` `ConsultCard`; web: `js/chat/consult-card.js`). One card per consulted agent in the steps: avatar, «Asking X…» / «Asked X», a status line (the call it is on, then Done/Failed), elapsed time, collapsed to one line; opened, the last four calls with state and duration; **Open** shows a read-only panel (bottom sheet / side panel) with the specialist's reasoning and every call, also after it finished. Old servers (no `think`/`at`): the card shows the calls only.
- **Tests.** `test_consult_delegation.py` (concepts, `is_request`, nudge once per conversation, modes), `test_consult_agent.py` (`think`/`at` on the step, live and stored), `ConsultCardModelTest.kt`, `mem0-dashboard/tests/chat-consult-card.test.mjs`.
