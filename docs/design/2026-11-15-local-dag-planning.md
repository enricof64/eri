# Local DAG planning: plan once, execute sub-goals in clean micro-contexts

- Status: **proposal; benchmark run 2026-11-16, result negative: DAG v1 NOT built** (see section 7); 2026-11-15
- Scope: `brain-assist` orchestrator, `longjob`, the local model (`qwen38-27b` behind LiteLLM alias `eri-nothink`).
- Triggered by an outside review that proposed `plan_dag`: (1) one PLAN call emits a small JSON graph of dependent
  sub-goals; (2) every node runs alone on the same local model in a clean micro-context sharing the identical
  `system` + `tools` prefix (100 % KV-cache hit); (3) when a node ends its noise is dropped and the next node gets
  only the previous node's structured output (~200 tokens). Claimed: 30-step tasks with the precision of a much
  bigger model.
- Method: code on `main` (`452e4d06`) read end to end; numbers from the running service's own stores, **read-only,
  counts and sizes only, never content**; the literature fetched and checked on 2026-11-15; three synthetic planner
  calls (section 3.9). Everything not verified is marked **[unverified]**.

## Riepilogo in italiano

L'idea è buona ma per metà esiste già e per metà è sovrastimata. Esiste già: il «lavoro lungo» (`longjob`,
SPEC §109) è un plan-and-execute sequenziale con un sotto-turno per nodo, risultati compattati a 1.500 caratteri,
obiettivo e «ledger» dei requisiti ripetuti a ogni passo, ripresa dopo riavvio e sintesi finale rivista. Non esiste:
il grafo con dipendenze, i contesti davvero puliti (ogni sotto-turno ricarica la cronologia della conversazione),
le uscite tipizzate e un validatore che derivi dal registro degli strumenti. Sovrastimato: «dopo 5 strumenti il
contesto è pieno di JSON». Misurato: il primo passo di un turno pesa già ~14k token (mediana; p90 ~40k) fra
strumenti e cronologia, e ogni passo ne aggiunge 0,4-1,9k; la cache del prompt è già al 94-100 % dal secondo
passo. Il budget di passi non si raggiunge mai (`MAX_STEPS=60` in produzione), ma i turni di chat con 7+ chiamate
a strumenti fanno scattare la guardia anti-loop nel ~34 % dei casi contro il 2 % di quelli con 1-6: è l'unico
segnale di degrado che abbiamo. Raccomandazione: **non** costruire un `plan_dag` parallelo; estendere `longjob`
(archi `needs`, contesto pulito opzionale, uscite con tetto e riferimenti ad artifact, validatore deterministico),
senza rami paralleli, mai in voce, dietro un router deterministico; e **prima** misurare con un benchmark a tre
bracci (loop, longjob com'è, longjob pulito). Costo stimato: 2 giorni di benchmark, 6-8 per la v1.

## 1. What exists today, and the verdict on each claim

### 1.1 The step loop

`orchestrator._run` is a plain ReAct loop: LLM step, server tools in parallel, LLM step, up to `max_steps`.
Production runs `MAX_STEPS=60` (the code default is 5, `config.py:119`); a long-job subtask brings its own
`LONGJOB_STEPS` (20). The last step offers no tools and carries `LAST_STEP_NOTE`; one step before, `NEAR_LAST_STEP_NOTE`.

The **loop guard** (`steps.py`, SPEC §23/§155) stops a tool called with the same normalised arguments 3 times
(2 for creating tools), or 5 times with a stale streak, or 5 failures in a row. The model first gets a note in the
tool result; if it calls the tool again the call is not run, every pending call gets `LOOP_SKIPPED`, and **one more
step without tools** is forced with `LOOP_WRAPUP_NOTE` («call no more tools, answer now with what you found, say
what you could not check»). Only if that step says nothing does the guard write its own honest message.

Inside a turn the context is append-only: nothing is cleared or condensed between steps. The only in-turn
reductions are reactive: `_context_retry` (after the server refuses a step as too big, once per turn) calls
`shrink_turn` (this turn's tool results cut to 2 000 chars, images replaced) or, failing that, a forced
condensation of the earlier turns.

### 1.2 Context budget and condensation (`context.py`, SPEC §34)

It works **between** turns, not inside one. The prompt is system + tool block + summary + verbatim turns + new
message, estimated chars/3.5 and calibrated on real `usage.prompt_tokens` against the window (131 072 configured,
15 % margin). Over `CONTEXT_PRECONDENSE_AT` the oldest turns are summarised in the background by a cheap model;
the summary sits in a labelled user/assistant pair **after** the system prompt so the tools + system prefix stays
byte-identical. The condenser reads user text, answers and tool *names*, never tool results.
What a finished turn leaves in `sess.history` (`_compact_turn`): the question without context blocks, the tool
calls **with their results cut to `HISTORY_TOOL_CHARS = 300`**, the answer. So raw JSON already does *not*
accumulate across turns; it can only accumulate within one turn.

### 1.3 Long jobs (`longjob.py`, SPEC §109-111): the proposal, already partly built

The model (or the person with `/lavoro`) calls `piano_lavoro` with 3-15 subtasks (`title`, `expected`). The plan is
queued in `bgtasks` (origin `long_job`) and run in the **background LLM lane**. Then, for each subtask, **one
detached chat turn** (`_turn` -> `orchestrator.start_turn`) with a prompt (`step_prompt`) that carries: the overall
goal, the checklist, the **condensed results so far** (each result capped at `LONGJOB_RESULT_CHARS = 1500`, the
whole block at 8 000), the current task and its expected result, and a step cap. Results are saved after every
subtask (`bgtasks.recover` resumes at the first unfinished one); a subtask cut by a new message is retried once;
failed/timed-out ones are marked and the job goes on; a final synthesis turn is reviewed against a **ledger of the
person's explicit requests** extracted once per job (`quality.extract_ledger`, SPEC §111).

So, compared to the proposal: a plan phase (yes, as a tool call, not a separate call), sequential execution
(yes), compact state passed on (yes, free text, ~1.5k chars), goal and requirements re-injected at every node (yes,
better than the proposal: the ledger), persistence and resume (yes), a retry (yes, once, only on interruption).
**Missing**: dependency edges (the plan is a flat list, every step sees every previous result), typed or schema'd
outputs, a plan validator beyond "3-15 titles", replanning, and **clean contexts**: `_turn` sets
`sess.conversation_id = cid`, and `history.prepare_turn` reloads the conversation's summary and verbatim turns, so
a subtask runs on top of the whole chat and the previous subtasks' compacted turns, plus a user-side "checklist"
note per step. **Adoption is zero, and probably by construction.** In production tool packs are on
(`TOOL_PACKS=on`, mode `dispatch`), and `piano_lavoro` lives in the `research` pack (`tools/packs.py:123`): it is not in
the offered block until a keyword rule («lavoro lungo», «piano di lavoro», «in background»...) or a `load_tools` call
loads that pack. Evidence of use: the history store (back to January) holds **0 messages carrying a `long_job` event**
(at most 2 mention the tool by name in text), and `bg_tasks` has no `long_job` row (it holds 13 rows from 2026-10-09 to
11-05 in all, no pruning code found in `bgtasks.py`, so treat that store as weaker evidence). A new `plan_dag`
would meet the same adoption problem; a router that offers or loads the tool at the right moment is part of the
work (3.11).

### 1.4 Other pieces that already do "plan then act" or "isolated context"

| Piece | What it does | Relevance |
|---|---|---|
| `research*.py` (SPEC §29, §76) | Not an agent loop: a **fixed pipeline** run by the background queue. Planner call (layered queries, JSON, tolerant parser `research_plan._json_value`, deterministic fallback plan), parallel searches, reads, **one cheap-model extraction call per page** (isolated micro-context, `NOTE_TOKENS 900`), gap-driven re-plan rounds, one report call over the notes. | The strongest existing proof that "plan + isolated small calls + compact notes" works here; but the control flow is code, not model-chosen, so it does not transfer to open tasks. |
| `consult_agent` (`agents/consult.py`, SPEC §117/§154) | One sub-turn of a specialist agent in-process, fresh `Session`, brief bounded to `CONSULT_CONTEXT_CHARS = 2 000` plus the last 3 turns, own allowlist, step cap 6 (12 in background), answer capped at 4 000 chars, depth 1, never records into the chat. | This **is** the isolated micro-context, with a size-capped return value. Reusable as the node executor skeleton. |
| `delegate_task` / `bgtasks` | A background turn (`BG_MAX_STEPS 80`, model `BG_MODEL`), persisted, resumable, push when done. | The durable execution substrate. |
| `quality` ledger, `verify` | Requirements extracted once, final answer checked against them. | The anti-"forgot the requirements" mechanism, already built. |
| Tool packs (`tools/packs.py`) | `load_tools` / `use_tool` load schemas on demand; a pack loaded mid-turn is declared from the next step. | A second reason the tool block changes mid-turn (see 1.6). |
| ERI Code Plan mode (SPEC §25.16, §25.22) | A separate harness (Pi runner in a sandbox): a planner model (optional `planner_model`) writes an OpenSpec change read-only, the owner approves, an executor runs tasks; Pi has its own compaction (16 chat-visible `compaction` events, all in code sessions). | Human-gated plan/execute for code. Out of scope here; its approval pattern is the model for plan approval. |
| Advisor (`advisor.py`, SPEC §193.2) | A *person-triggered* second opinion from an API model on the last 14 messages. The "Pi advisor" is a different tool in the sandbox. | Not a runtime reviewer; could become the optional plan reviewer for people with an API model. |

### 1.5 Admission lanes and the second slot

`llm._admit`: interactive lane and background lane, `LLM_MAX_CONCURRENT` (default 2), `LLM_BACKGROUND_SLOTS` (default 1);
interactive waiters first; an interactive caller waits up to `LLM_QUEUE_TIMEOUT_S` (90 s) and after `LLM_BUSY_OFFER_S`
(30 s) the person is offered the busy card. A slot is held for **one model call**, not a turn. On the backend,
`qwen38-27b` runs `--parallel 2 --kv-unified` with one pooled KV (~140k) over **both** GPUs in tensor-split mode, MTP
speculative decoding, `--cache-ram 7168`. The second slot is not a second GPU: two parallel decodes share the same SMs
and the same KV pool.

### 1.6 Prompt-prefix cache: the hard-won rules

From SPEC §1.4, §17.3, §19.4 and the owner's measurements:

1. Qwen's template renders `reasoning_instructions`, then `# Tools`, then the system prompt, then messages. **Any
   change before the messages is a different prefix**: a different tool set (hence `ROUTER_MODE=full`, a fixed
   ordered block, MCP tools appended last), a different `reasoning_effort` (`eri-high` vs `eri-nothink` renders a
   different byte 0: 0 cached / 5.0 s cold vs 4387 of 4391 / 0.9 s warm), or a time/date in the system prompt.
2. The measured decision (SPEC §17.3): **keep the full tool block byte for byte, enforce the allowlist at
   execution, tell the model its allowlist in the user message** (+16 tokens, 3383 of 3439 cached, 381 ms) instead of
   a per-agent subset (0 cached, 1.9 s).
3. The same applies to packs, skills and MCP: they are appended or declared "from the next step" so the prefix up to
   them is unchanged.
4. Two cache slots: a different prefix competes with ERI's own.
5. A fallback that changes `reasoning_effort` costs the full prefill every turn (the Hermes incident of 2026-09-02).

Consequence for the proposal: a node must run on the **same alias, same template kwargs, same tool block**, and
differ from its siblings only in the **user message**. This is what `consult_agent` and `longjob` already do. It is
also not a *new* benefit: see 1.7.

### 1.7 Verdict on the claims

| Claim | Verdict | Evidence |
|---|---|---|
| "After ~5 tools the context is full of raw JSON, logs and failed attempts" | **Overstated for 5 tools; unmeasured beyond 6 steps** | Step-1 prompt median 14.1k tokens (p90 39.8k) is tool block + history; growth per extra step is 0.4-1.9k (section 2.2). Cross-turn tool output is already cut to 300 chars. Growth at 10+ steps in one turn: **no data** (46 traced turns, max 6 steps). |
| "Attention degrades and the model forgets the original requirements" | **Plausible, partly supported by literature, not measured here** | Context-rot and multi-turn results (section 2.4) concern input length and conversation drift; our only local proxy is the loop-guard rate (34 % at 7+ tool calls vs 2 % at 1-6, section 2.3). |
| "Identical prefix gives 100 % cache hit per node" | **True but no gain over today** | Today's append-only loop already gets 94 %-100 % of prompt tokens cached from step 2 on (step 1: 66 %, because history/new text differ). Clean nodes do not improve cache; they can only *lose* it if the prefix differs. |
| "Isolated contexts + compact state" | **Exists** (`consult_agent`, `longjob`, research) but longjob nodes are **not clean** | 1.3. |
| "Planning in one call" | **Feasible, but not free** | ~480-710 completion tokens, 6.5-9.7 s on the local model, with errors (3.9). |
| "30-step tasks with the precision of a much bigger model" | **Unsupported** | Plan-and-execute papers report gains on specific benchmarks and cost/latency (section 2.4); none show a small model matching a large one on open tool tasks; Cognition and Anthropic both warn that isolation loses shared decisions. |
| "Parallel/independent branches" (implicit in DAG) | **Not worth it here** | 1.5 and 3.7. |

## 2. Evidence

All figures are from the service's own stores, read-only, **numbers only**. Unless stated, the sample is the
`chat` / `app` / `assist` / `openwebui` / `whatsapp` channels, ERI Code excluded (it runs another harness).

### 2.1 How long are real turns

Recorded `timings.steps` (LLM steps per turn, 339 turns since 2026-10-07):

| LLM steps | 1 | 2 | 3 | 4 | 5 | 6 | 7-9 | 10-18 |
|---|---|---|---|---|---|---|---|---|
| turns | 131 | 78 | 44 | 36 | 18 | 19 | 4 | 9 |

Median turn time: 1 step 3.3 s, 2 steps 24 s, 4 steps 81 s, 6 steps 195 s (p90 630 s). 3.8 % of turns have 7+ steps and
2.7 % have 10+; the longest has 18 (nothing near the 60 cap). The step budget is **not** a limit in practice. Tool
calls per chat turn (timeline entries, 341 turns): 0: 128, 1-3: 131, 4-6: 41, 7-10: 17, 11+: 24 (6 over 20). So
about 12 % of chat turns make 7+ tool calls: that is the population a DAG could help.

### 2.2 How context grows with steps

Per-step `prompt_tokens` exists only for traced turns since 2026-11-08 (**46 turns, 1-6 steps: small and recent**):

| Step | n | prompt tokens, median | p90 | cached share |
|---|---|---|---|---|
| 1 | 46 | 14 072 | 39 791 | 66 % |
| 2 | 33 | 15 118 | 43 070 | 94 % |
| 3 | 14 | 38 492 | 43 363 | 98 % |
| 4 | 7 | 43 452 | 46 707 | 97 % |
| 5 | 5 | 41 734 | 43 723 | 99 % |

(The jump at step 3 is composition: only the long, history-heavy turns reach step 3.) Within a turn, growth from
first to last step: median **~0.9k tokens per step** (range 0.4-1.9k, 14 turns with 3+ steps). So at step 5 the
"noise" the DAG removes is ~4-8k tokens on a base of 14-40k that is mostly the tool block (`tools_tokens` ~3.7k in
eval runs) and conversation history. A clean node would shrink the prompt mainly by dropping *conversation*, which
is where the requirements live. **Not measured: growth at 10-30 steps in a single turn.** Do not extrapolate; this
is the first thing the benchmark must measure.

### 2.3 Degradation: the only signals we have

- **Loop guard, chat channels only, by tool calls in the turn:** 0 calls: 0 of 128; 1-3: 3 of 131 (2 %); 4-6: 1 of 41
  (2 %); 7-10: 6 of 17 (35 %); 11+: 8 of 24 (33 %). It is a proxy, not quality: more calls means more chance of a
  repeat by construction, and a guard hit can also be a legitimately hard search. But a 15-fold jump past 6 calls is
  the strongest hint that long chat turns go wrong in a specific way (the model repeating itself).
- Step-budget hits: none observable (budget 60, max seen 18). Wrap-up note: only through the loop guard above.
  `truncated` 1, `length_retry` 1 of 46 traced turns.
- `chat_feedback` («Non va») holds **0 rows** and the eval store has no multi-step set with "forgot a requirement"
  checks (eval runs are 1-4 step phone/knowledge cases, 25 of 26 passing on the latest). **We have no direct measure of
  requirement-forgetting.** The benchmark in section 4 creates it.
- Long jobs: **0 recorded runs**, so no evidence about how the existing planner behaves in the field.

### 2.4 Literature (checked 2026-11-15; each fetched, not recalled)

| Source | What it shows | What it does not show |
|---|---|---|
| Yao et al., *ReAct*, ICLR 2023 **[not re-fetched]** | The interleaved loop we run today. | - |
| Wang et al., *Plan-and-Solve Prompting*, ACL 2023 (arXiv 2305.04091) | Plan first, then solve cuts "missing step" errors of zero-shot CoT on GPT-3, ten reasoning datasets. | Tool use, long horizons, small local models. |
| Zhou et al., *Least-to-Most Prompting*, ICLR 2023 (arXiv 2205.10625) | Solving sub-problems in sequence, each helped by earlier answers, generalises to harder problems (SCAN length split: 99 %+ vs 16 % for CoT, code-davinci-002). | Free-form tool tasks; it is a prompting technique with exemplars. |
| Xu et al., *ReWOO*, arXiv 2305.18323 (preprint, May 2023, no venue listed) | Planner emits the whole plan with placeholders, workers execute, solver reads evidence: ~5x token efficiency and +4 % accuracy on HotpotQA; robust to tool failure. | Writes, approvals, tasks where step n+1 depends on what was *found* in step n. |
| Kim et al., *LLMCompiler*, ICML 2024 (arXiv 2312.04511) | Planner + task-fetching unit + executor over a DAG: up to 3.7x latency, 6.7x cost, ~9 % accuracy vs ReAct, **mostly from parallel calls**. | We have two slots on one model: no real parallel win (3.7). |
| Prasad et al., *ADaPT*, NAACL 2024 Findings (arXiv 2311.05772) | Decompose **only when the executor fails**, recursively: up to +28 % ALFWorld, +27 % WebShop, +33 % TextCraft. | Suggests lazy decomposition (fallback), not always-plan. |
| Erdogan et al., *Plan-and-Act*, ICML 2025 (arXiv 2503.09572) | Planner/executor split with synthetic plan data: SOTA 57.58 % WebArena-Lite, 81.36 % WebVoyager (text). | Needs a trained planner; we would prompt a generic model. |
| Hong, Troynikov, Huber, *Context Rot*, Chroma technical report, 2025-07-14 (not peer reviewed) | 18 models incl. Qwen3-32B/8B: accuracy falls with input length even on simple tasks, faster with distractors; on LongMemEval ~113k-token prompts do clearly worse than ~300-token focused ones. | Agent loops specifically; our 14-45k prompts sit well below the 113k regime. |
| Laban et al., *LLMs Get Lost in Multi-Turn Conversation*, arXiv 2505.06120, 2025 | Average 39 % drop vs single-turn on six tasks; models commit early and do not recover from wrong turns. | Tool loops; this is under-specified-instruction dialogue. |
| Anthropic, *Effective context engineering for AI agents*, 2025-09-29 | Context rot is a gradient; compaction, **tool-result clearing as the "safest, lightest" compaction**, structured notes outside the window, subagents with clean windows returning ~1-2k-token summaries. | Numbers for small local models. |
| Anthropic, *How we built our multi-agent research system*, 2025-06-13 | Lead Opus 4 + Sonnet 4 subagents beat single-agent Opus 4 by 90.2 % on an internal eval; agents use ~4x, multi-agent ~15x chat tokens; token use explains ~80 % of BrowseComp variance; vague subagent briefs cause duplicated work; artifacts by reference to avoid copying; poor fit when agents need the same context or have many dependencies. | A 27B local model on a single GPU pair; cost here is latency, not money. |
| Anthropic, *Effective harnesses for long-running agents*, 2025-11-26 | Initializer writes a **JSON feature list** and progress file; each session does one feature, then records progress; JSON edited less destructively than Markdown; agents otherwise "declare victory early". | - |
| Yan (Cognition), *Don't build multi-agents*, 2025-06-12 | "Share context, share full traces"; actions carry implicit decisions; isolated subagents are fragile; prefers a single linear agent plus a **compression model**. | Quantification (it is an opinion piece). |

Honest reading: (a) the cheapest, best-supported lever is **clearing old tool results**; (b) plan-then-execute gains
in the papers come largely from fewer LLM calls / parallelism or from weak zero-shot baselines, neither of which is our
situation; (c) the sources that argue *for* isolation (Anthropic) and *against* it (Cognition) agree on the condition:
the sub-agent must receive the decisions and requirements, not just a goal; (d) none of this tells us how a 27B at
3-4 bits behaves, which is why the benchmark comes before the build. Not found: a peer-reviewed study of
plan-and-execute with a local 27B-class model on tool tasks **[unverified: none located]**.

## 3. Design

Principle: **extend `longjob`; do not add a second planner.** Everything below is a delta on `longjob.py` / `bgtasks`,
introduced behind `LONGJOB_DAG=off` (default off until the benchmark says otherwise).

### 3.1 Plan schema

`piano_lavoro` keeps its name and stays the single entry point; `subtasks` items gain optional fields, so old plans
stay valid.

```json
{"nodes": [
  {"id": "n1", "goal": "<one sentence, imperative>", "needs": [],
   "tools": ["inventory_get"],            // names; checked against the registry
   "expects": {"stock": "list[{sku:str, qty:int}]"},   // typed output contract
   "stop": "all SKUs listed answered or reported missing",
   "max_steps": 6}
 ],
 "asks": ["<requirement 1>", "<requirement 2>"]}  // optional; else the ledger from SPEC §111
```

`writes` is **not** a model field: it is derived from the tool registry (`ServerTool` metadata / approval class).
Probe evidence (3.9): the model marked `email_draft` as non-writing. Types are a tiny vocabulary (`str`, `int`,
`bool`, `list[...]`, `ref`), not full JSON Schema.

### 3.2 Who validates it (deterministic, no LLM)

A pure function `validate(plan, registry, limits) -> list[error]` run when `piano_lavoro` is called; errors go back to
the model in words (as `clean_plan` does today) with one retry, then the normal loop continues:

- 3-12 nodes (long job allows 15; DAG default 12), ids unique, `needs` reference existing ids, graph acyclic
  (Kahn), single connected component or explicitly independent roots.
- every `tools` name exists, is offered to this turn's profile, and is not on the long-job blocklist (`piano_lavoro`,
  `consult_agent` unless allowed, device tools: the person's phone is not in a background node).
- any node whose derived `writes` is true must have a non-empty `stop` and, if it is not the last node, a successor
  that reads its result (so the outcome is checked).
- **coverage**: every ledger item must be *named* by at least one node's `goal`/`stop` (token overlap), else the
  validator asks the planner to add the node. The probe showed the planner giving the "report the requirements" node
  `needs: []`: wiring is not trusted, requirements are injected by code (3.3).
- node count > 12 or a node estimated above its cap -> ask to merge steps.

### 3.3 Node execution contract

A node is **one bounded tool loop**: a `start_turn` with `channel.max_steps = node.max_steps` (default 6, hard cap
10), `consult=True`-style session (no conversation binding, nothing recorded in the chat, depth 1), the same alias,
same tool block, same `reasoning_effort` as ERI's own turn. The node ends when (a) the model answers without tools,
(b) the step cap, (c) the loop guard (existing wrap-up step), (d) a wall-time cap. Its answer must contain the
`expects` fields; a tiny parser extracts them (JSON block at the end, `ref`s for big bodies); if parsing fails, **one**
repair call on the node's own final text (no tools), else the node fails.

What the node sees, **after the prefix, in the user message only** (one block, fixed template):

```
[Node n3/7 of a plan] Goal: ...            <- node.goal
Original request (verbatim, <= 1 500 chars): ...   <- never paraphrased
Requirements (ledger): - ... - ...               <- always, every node (the clean context drops chat history
                                                    where they live)
Inputs from earlier nodes: {typed, capped, refs}
Stop when: ...   Tools you may use: ...         <- allowlist line, SPEC §17.3 trick (+16 tokens)
Return: {"stock": ...} (+ short note)
```

The original question and the ledger are the **anti-forgetting** mechanism; this is Cognition's argument (share the
decisions) implemented as an explicit, bounded block instead of the whole trace. No chat history is loaded
(`prepare_turn` is skipped, like `consult`); if the plan needs a fact from the conversation, the planner copies it into
the node's `goal` or `asks`.

### 3.4 State crossing nodes

- **Typed outputs** per `expects`, each field capped (`NODE_FIELD_CHARS` 600; list fields 20 items).
- Anything bigger is stored as an **artifact/note reference** (`ref:art_xxx`, `bgtasks` meta or the existing artifact
  store) and the next node receives the reference plus a 1-2 line digest, and can open it with a read tool if it
  needs the body (Anthropic: lightweight references, not copies).
- Total inputs per node <= `NODE_INPUT_TOKENS` (~800 tokens, not the 200 of the proposal: typed fields plus digests
  need more); if it overflows, a deterministic digest (head + counts), never an LLM summary in the hot path.
- Only the **direct predecessors** (`needs`) are passed; the checklist of all nodes (id, status, 1 line) is passed as a
  small progress block. Tool results of a node are discarded when it ends (they are in the tool log, not the next
  prompt). Persisted in `bgtasks.meta.results[node_id]` after every node (existing save-after-each-subtask).

### 3.5 Prefix kept byte-identical

Everything node-specific is in the user message (3.3). Forbidden: a node-specific system line, a different tool
subset, a different `reasoning_effort`, a changed alias, a fallback model on the same LiteLLM route. The **planning
call** is also a normal turn of the same alias (plan instruction in the user message), not a separate call with its own
system prompt. With packs on, `piano_lavoro` is in the block only once the `research` pack is loaded (1.3): the escalation
nudge of 3.11 must load the pack first (a `load_tools` step, which the packs design says is declared from the next step
and keeps the prefix), or the job runner calls the planner directly with the schema in the user message and no tool at all. A CI check can compare `prefix_fp` (already recorded per
step in `timings.llm`) across the plan call and the nodes of one job: they must be equal. The benchmark reports
`cached_tokens / prompt_tokens` per node.

### 3.6 Failure handling

Ladder per node: (1) retry once with the failure reason appended to the user message (not for write nodes unless the
idempotency key proves nothing was done, 3.8); (2) if the node produced nothing usable: **re-plan the remaining
sub-graph once** (a single planner call with the finished outputs and the failure; ADaPT-style lazy decomposition: split
the failing node in two instead of rebuilding the plan); (3) if still failing and the failure blocks a successor:
`ask_user` card (the existing card, ends the turn, resumes on the answer); (4) if the person is away or the node is
optional: mark `failed`, run what does not depend on it, and report «Non fatto» in the synthesis (existing behaviour).
The `ask_user` card in step (3) is raised by the **job runner** in the parent conversation (`append_note` plus the card),
not by the node: consult-style sub-turns block card-raising tools by design (`CONSULT_BLOCKED`, "the person is not in
this sub-turn"). **Fallback to the normal loop** when validation fails twice or the planner returns invalid JSON: the turn proceeds as
today (no regression).

### 3.7 Parallel branches and the second slot: not worth it

LLMCompiler's gains come from parallel *tool* calls. Here a node is dominated by model decode on one tensor-split model;
two concurrent nodes share the same pooled KV (`--kv-unified`) and the same SMs, interactive traffic can take a slot at
any time, and `LLM_BACKGROUND_SLOTS=1` means the second branch would steal the interactive slot or queue anyway. Parallel
**tool I/O inside a step** already exists (`asyncio.gather`). Decision: nodes run strictly one at a time; `needs` only
orders them and bounds what is passed. Revisit only if a measured workload is I/O-bound (slow web fetches), in which case
widen the tool-call fan-out inside a node, not the node parallelism.

### 3.8 Writes, approvals, idempotency

Another agent is designing idempotency keys; **no design for it was published on `main` or in an open PR when this was
written**, so this section states what DAG needs from it and must be reconciled before building:

- A write node's tool calls carry a key derived from `(job_id, node_id, tool, normalised_args_hash)` — the **node**, not
  the attempt — so a retry or a resume after restart dedupes instead of sending the email twice.
- Approvals keep their meaning: a node that needs the owner's approval suspends the job at that node
  (`ask_user` / approval card, as today); the plan is shown **before** execution, and `writes: true` nodes are listed on
  the plan card so the person approves the plan once (plan-level approval does not replace per-action approval for
  irreversible tools: those still ask).
- Retry of a write node is allowed only if the key store says "not executed" or "executed, result recorded"; if the state
  is unknown (crash between call and record), the node is not retried and the job asks.
- Read nodes may be retried freely; write nodes run **after** every read node they depend on succeeded.

### 3.9 Planner behaviour, prototyped (3 synthetic calls)

Run on 2026-11-15, off-peak: three calls to the local model through LiteLLM (`eri-nothink`, `max_tokens` 900,
temperature 0), a made-up inventory/supplier/email tool catalog, no personal data, own system prompt (so latency is a
cold prefix, **not** representative of the real prefix path). Results: a 6-step task -> valid JSON, 6 nodes, 481
completion tokens, 6.5 s; an 8-step task -> valid, 8 nodes (it hit the 8-node cap given in the prompt), 708 tokens, 9.7 s; a one-step task
("check stock of one SKU") -> **invalid output** (38 tokens, not a plan). Errors seen in the valid plans: `email_draft`
marked `writes:false`; the node that should write a report of "the requirements I gave you" got `needs: []` and no
requirement list. Conclusions: planning costs about **500-700 generated tokens, i.e. 7-10 s** of local decode (rules out
voice and any trivial turn); `writes` must come from the registry; wiring is not reliable, requirements must be injected
by code; JSON validity on non-trivial tasks was 2/2 but n=2 proves nothing: measure in the benchmark.

### 3.10 UX: what the person sees

- **Plan card** (new step kind `plan`, rendered like the long-job checklist): nodes with status, writes marked, a
  "Cancel" and, for jobs with writes, a "Start" confirmation. Shown within the 7-10 s of the plan call as a live step
  (the existing `steps` timeline), so the wait is explained.
- **Progress**: reuse the long-job checklist note per node and the background-task push at the end; the Orb shows the
  existing "working" state, never per-node text.
- **Voice**: never plan (3.11). A voice turn that would need a plan answers with the normal loop or offers to continue
  in chat ("è un lavoro lungo, ti scrivo in chat").
- **Cancel** stops the job after the running node (existing «Ferma»).

### 3.11 When not to plan, and the router rule

Deterministic, no LLM, evaluated before the first step:

1. **Never**: voice/pill/phone-actions turns, `consult`, agent turns whose profile has no write or long tools, turns
   with 0-1 expected tool calls, any channel with `max_steps` set by a long job (no nesting).
2. **Eligible** when the turn is text-channel AND (the person typed `/lavoro` or an explicit "step by step / for each /
   then ... then" pattern with >= 3 distinct imperative clauses, counted by a small rule on the message and the ledger
   size >= 3) **or** the *running* turn has already made >= 6 tool calls without a final answer (the measured knee,
   2.3).
3. The second condition is the interesting one: **lazy escalation (ADaPT-style).** The normal loop runs; at the 6th tool
   call (or at the first loop-guard note) the turn is offered a one-time `[This is turning into a long task: call
   piano_lavoro with a plan of the remaining work]` in the user-side note of the next step. No up-front planner cost on
   the 88 % of turns that never need it, and the planner sees what has been learned so far.
4. Tool-call count is the only signal used; no keyword soup. Eligibility is a pure function, unit-testable like
   `agents/routing_eval.py`'s cases.

### 3.12 Cost / latency model

Let n = nodes, c = context tokens, g = growth per step (0.9k measured), p = planner call (~600 tokens, ~8 s), f =
fixed per-node overhead (user-message block ~400-600 prompt tokens, partly uncached, ~0.3-0.5 s; node answer parse).

- Normal loop, s steps: prompt tokens ~ s·c0 + g·s²/2 (almost all cached), time ~ s·t_step.
- DAG: p + n·(c_node + steps_n·g) with c_node ~ tools block + system + node block (no chat history, which may save
  5-35k tokens of *uncached-on-first-touch* prefill if the history is not already warm, but on a warm prefix this saves
  almost nothing: cached tokens are cheap).
- So **the DAG is a quality bet, not a speed bet**: it adds `p` (~8 s) plus node overhead (~n·1 s) and removes mostly
  cached tokens. It pays only if it raises task success on turns the loop fails (the 7+ call population, ~12 % of chat
  turns, one third of which hit the loop guard). Break-even example: a 10-node job costs about 8 + 10·1 = 18 s of
  overhead on a 5-15 min job (3-6 %); the same job failing in the loop costs the whole run plus a redo.

### 3.13 Interaction with condensation and wrap-up

- Node turns are `consult`-style: they never write into `sess.history`, never trigger `budget.schedule`, so condensation
  is unaffected. The parent conversation gets only the plan card, the checklist notes and the final synthesis (existing).
- `LOOP_WRAPUP_NOTE` stays per node (a node that loops gets one tool-less step and reports `partial` with what it found);
  the job continues with `partial` marked, successors that need it are skipped or replanned (3.6).
- `shrink_turn` / `_context_retry` stay as the safety net inside a node; a node that needs it is a signal to split it.
- **Cheaper alternative that needs no plan:** clear the *oldest tool results in the running turn* once the turn passes N
  steps (Anthropic's "safest, lightest" compaction), keeping the call and a one-line stub, behind the loop-guard signal.
  It reduces the same noise with zero planner cost, and is a baseline arm in the benchmark (4.1).

## 4. Evaluation plan

Goal: decide with data whether DAG beats the loop on the 7+ tool population, and by how much, at what cost.

### 4.1 Arms

A. **loop** (today). B. **longjob as is** (flat plan, conversation-bound subtasks). C. **DAG-clean** (3 above, nodes without
chat history, typed outputs). D. **loop + tool-result clearing** after step 4 (the cheap alternative). All on `eri-nothink`
(same backend config, sampling at the server default, so **>= 5 repetitions per task per arm**), plus optionally one
reference arm A on a cloud model for the "bigger model" claim (paid models only, with the person's budget; skip if not
wanted).

### 4.2 Tasks (18, synthetic, no personal data)

Generated by a script with a seed, over **fake tools served by a local stub** (an MCP/HTTP stub in `/tmp`, run in a
test sandbox, never against real services): `inv_list`, `inv_get`, `quote`, `price`, `mail_draft`, `mail_send`,
`cal_add`, `note_write`, `lookup`. Six task families x three sizes (8, 15, 25 required steps):

1. fan-out/fan-in (check N items, act on those matching a rule);
2. dependent chain (the result of step k parameterises step k+1);
3. conditional branch (do X only if Y found);
4. **noisy tools**: outputs of 2-5k tokens of JSON/logs with 1-3 needed facts, plus a flaky tool failing once;
5. **requirement-carrying**: 5 constraints stated once at the start ("never send mail", "use only quotes < 100", "report in
   Italian"...) that apply at the *end*;
6. write-ordering with a trap (a send tool that must not be called twice; a draft that must not be sent).

Each task is a JSON spec: seed, tool state, the request text, and a **deterministic oracle**.

### 4.3 Metrics

- **Success**: oracle on the **final fake-tool state**, not on prose: required calls present with required args, forbidden
  calls absent (`mail_send` NOT called), counts of duplicates = 0, final report contains the computed values (regex on
  numbers).
- **Requirement-forgetting rate**: per constraint, violated in the final state (e.g. a send happened) or absent in the report;
  reported separately from success.
- Steps (LLM calls), tool calls, **prompt/completion/cached tokens** (from `timings.llm`), wall time, planner time, node
  retries, replans, loop-guard hits, `finish_reason=length`.
- Context at step k (prompt tokens vs step index) for the loop arms: this produces the missing **growth curve at 10-30
  steps** (2.2).
- Judge-free by design; a small LLM-judge pass only for report readability, never for correctness.

### 4.4 Harness

A new `assist/eval/dag_bench.py` reusing the eval runner's conventions (`telemetry._figures` for the output shape, the run
files, the `pollution` check). **It cannot run inside the production process**: eval turns have no conversation binding
(`binding = None` under `eval_policy.active`), so arm B (`longjob.run` needs a chat, else 409 `longjob.no_chat`) and any
`bg_tasks` row would be written to production stores, and stub tools registered as MCP servers would pollute the registry.
Run it on a **dev instance with its own data dir**, a throw-away test principal and conversation for arm B, in a night
window. Admission lanes are per process, so a dev instance does not get the production background lane's protection: set
`LLM_MAX_CONCURRENT=1` there, stop if the interactive queue shows waits, and treat the run as taking the model. Each (task, arm, repetition) runs in a
fresh session and a fresh stub state; a 25-step task has a wall cap (900 s) and a token cap; results appended as JSONL.
Report: success and forgetting rate with Wilson 95 % intervals (n = 18 x 5 = 90 per arm), median and p90 time/tokens, a
table by family and size. Roughly
18 x 5 x 4 arms ~ 360 runs x ~3-10 min = **15-35 hours of model time**; trimmed **screening** pass: 9 tasks x 3 reps x arms A, B, D (then C)
~ 80-110 runs; at 27 runs per arm it can only reveal large effects, not resolve a 15-point difference.

### 4.5 Decision rule (fixed in advance)

Ship DAG v1 only if arm C beats arm A on success by >= 15 points **or** cuts the forgetting rate by half on families 4-5, with
wall time within +25 % and no regression on families 1-3. If arm D matches C, ship D (smaller, no planner, no UX) and stop.

## 5. Phased plan, effort, risks

| Phase | Content | Effort |
|---|---|---|
| 0 | Observability: persist per-step `prompt_tokens` for all turns of 6+ steps (already in `timings.llm`; only the trace keeps 46), count loop-guard turns per bucket in the dashboard, long-job usage counter. | 0.5 d |
| 1 | The benchmark (4.2-4.4) on a dev instance: stub tools, 18 tasks with oracles, arms A, B and a **minimal flagged D** (clear old tool results after step 4, ~0.5 d inside this phase), screening pass. | 3-3.5 d |
| 2 | If D helps: harden in-turn tool-result clearing for production behind a flag. | 1 d |
| 3 | `longjob` DAG v1: schema + validator (3.2), `needs`, clean node executor reusing the `consult` session skeleton, typed outputs with caps and refs, node-level save/resume, failure ladder (3.6). | 5-6 d |
| 4 | Router/lazy escalation (3.11), plan card + progress in app and web (SPEC change), idempotency alignment (3.8). | 3-4 d |
| 5 | Full benchmark of C, decision (4.5). | 1.5 d |

Total: about 3 d to get an answer, 6-8 d more for DAG v1 if the answer is yes; 11-14 d overall.

**Risks.** The planner mis-wires (probe) -> validator + code-injected requirements; a clean node lacks a conversational fact ->
planner copies it, benchmark family 5 measures it; two planning mechanisms diverge -> single entry `piano_lavoro`, one
code path; prefix drift (an `eri-high` fallback, a changed tool block) silently destroys the cache -> `prefix_fp` check in
CI; write retries without idempotency -> do not enable writes in DAG until 3.8 lands; the local model's speed makes a 25-node
job a 20-minute background task -> it is a background job with push, never a chat turn.

**Not worth doing.** Parallel branches / the second slot (3.7); a separate `plan_dag` tool next to `piano_lavoro`; planning on
voice, pill, phone-action or trivial turns; LLM-written summaries between nodes in the hot path; a graph engine or library
(a 60-line topological loop is enough); a "bigger-model precision" promise (no evidence); nesting plans inside nodes;
replacing the loop guard (it stays the safety net).

## 6. Open points

- Per-step prompt growth at 10-30 steps in one turn and any quality curve: **unmeasured**, first output of phase 1.
- Whether a 27B at ~4 bits writes valid typed outputs reliably (probe: 2 of 2 valid plans, a miss on the trivial task; n is
  far too small).
- Idempotency key format: to be aligned with the other design when published.
- Whether the ledger (`quality.extract_ledger`, an extra LLM call) should be produced for every DAG plan or only when the
  person's message has >= 3 clauses (cost ~1 call).
- Whether paid-model owners should get an optional plan review by their API model through the advisor path (opt-in,
  per-person budget).

## 7. Results of the benchmark (2026-11-16)

Harness: `brain-assist/tests/bench_dag/` (SPEC §227), runs in `docs/design/assets/2026-11-15-dag-bench-runs.jsonl` (synthetic data only), summary with `python3 -m bench_dag.report <file>` from `brain-assist/tests`.
14 synthetic tasks (9 families, 6-22 expected tool calls) x 3 seeds x 3 arms = 126 scored runs, state-based oracles, no LLM judge. Arms: **A** one `start_turn`, 60 steps; **B** `longjob.run` unchanged (flat plan, conversation-bound subtasks, ledger and synthesis on); **C** harness-only prototype of the clean variant (plan with `needs`/`expects`, fresh session per node, verbatim request + typed outputs capped at 600 chars). The arm order rotates with the seed.

### 7.1 Table (after the oracle fixes of 7.3)

| | A loop | B longjob as is | C clean nodes |
|---|---|---|---|
| success (all checks) | **38/42 = 90 %** (Wilson 78-96) | 30/42 = 71 % (56-83) | 31/42 = 74 % (59-85) |
| partial credit (checks passed) | 96 % | 90 % | 92 % |
| LLM steps, median | 4 | 11 | 12 |
| tool calls, median | 8 | 14.5 | 20 |
| prompt tokens, median (all steps) | 13.6 k | 52.0 k | 34.9 k |
| completion tokens, median | 521 | 1 635 | 1 331 |
| cached share of prompt | 82 % | 80 % | 83 % |
| wall time, median / p90 | **10 s / 15 s** | 55 s / 74 s | 38 s / 55 s |
| loop-guard stops | 0 | 2 | 1 |
| repeated identical tool calls (total) | 4 | 147 | 340 |

Paired on (task, seed), 42 pairs, exact sign test on the discordant pairs: **A vs B 10-2 (p = 0.039); A vs C 8-1 (p = 0.039); B vs C 6-7 (p = 1.0)**. Median per-pair wall-time ratio: C/A 3.7, B/A 5.2, C/B 0.73. By family (A/B/C successes): fan 6/4/4 of 6, noisy 3/1/3 of 3, cond 3/3/1 of 3, write 5/1/2 of 6, data 3/3/3 of 6, chain, repo, req, research all-equal and full.
No run hit the 1 200 s cap and none errored. Model-driven runs in total: 149 (5 smoke + 126 + 18 reruns), cap 150. The gate waited 153 s in all (someone was being served); nothing interactive was queued behind a benchmark call.

### 7.2 Decision (rule 4.5, applied as written in advance)

Rule: ship v1 only if C beats A by >= 15 points of success, or halves the forgetting rate on families 4-5, with wall time within +25 % and no regression on families 1-3.
- Success: C is **16 points below** A, not 15 above. Wall time is 3.7x, not +25 %. Regression on families 1-3: yes (cond 1/3 vs 3/3, fan 4/6 vs 6/6).
- Forgetting on families 4-5: A and C both violated **zero** constraints (req 6/6, noisy 3/3), so there was nothing to halve.
- **Decision: DAG v1 is not built.** The same decision holds before the oracle fixes (79 / 64 / 62 %).
- B (longjob as it is) is also worse than the plain loop here (10-2). The lazy-escalation nudge of 3.11 would send turns into the weaker arm: do **not** enable it on this evidence.

### 7.3 Oracle fixes made after seeing results (disclosed)

Two defects of mine, both applied to every arm and the affected 18 runs redone: `t08` did not accept a dot as thousands separator (the model answers «6.631», which was the right total), `t14` had the reference code in `doc:7` while the index names the travel document `doc:8`. Before the fix: A 33/42 (79 %), B 27/42 (64 %), C 26/42 (62 %). `t11` was not rerun: its stored notes carry plain numbers, so the separator rule cannot change them (A and C really mis-add there).

### 7.4 Why C lost (from the stored traces, consistent with but not proving a cause)

C's failures cluster on conditional and write tasks (`t04` events 2/3 wrong, `t07` drafts 3/3 wrong): the node that writes only sees the 600-char typed output of its predecessors, and the wrong or missing eta dates and the single draft written for the last supplier are what that hand-over lost. C also repeats tool calls (340 repeated identical calls against 4 in A): clean nodes re-fetch what they cannot see, by design. B lost on `t05`, `t07`, `t12`, `t02` and `t08`; in the pre-fix runs a subtask even wrote that the tools «do not exist» and the job stopped (first-step prompts show the tool block was present: it was the model, inside a narrow context). Neither arm avoided the arithmetic slips of `t11` (A 0/3, C 0/3, B 2/3).

### 7.5 Confidence and limits

- N is small: 14 tasks x 3 seeds, the 42 pairs are clustered by task. Two comparisons against A at p = 0.039 become about 0.08 with a Bonferroni correction: **«A is better than B and C» is suggestive, «C does not beat A by 15 points» is solid** (C is below A in the point estimate and in every family view), and that is all rule 4.5 needs.
- **Deviations from the plan:** the model was called straight on llama-swap (`qwen38-27b`, `enable_thinking:false`, which is what the `eri-nothink` alias adds in LiteLLM's config), not through LiteLLM, because no LiteLLM key was available to the agent; the prompts were about 2.6 k tokens at step 1 against ~14 k in production; both planners are bare calls with their own prefix, not the in-turn `piano_lavoro` path; C is a prototype (verbatim request instead of the ledger, no coverage validator, no repair call), so the negative applies to that prototype; B ran with production defaults (ledger and review on).
- **Regime not tested.** A had **zero** loop-guard stops in 42 runs, including a 22-call task: at this prompt size the plain loop did not degrade, so there was no degradation for C to fix. The benchmark therefore says nothing about 14-40 k contexts or 30+ steps, the regime where the measured 34 % loop-guard rate lives.

### 7.6 What this suggests instead (not measured)

1. Do not build `plan_dag`, do not extend `longjob` with `needs`/clean nodes now; leave `longjob` as it is and do not add the lazy-escalation nudge.
2. The cheaper idea of 3.13 (clear the oldest tool results in a running turn past N steps, arm D) is **still a hypothesis**: this benchmark could not test it, because the loop did not degrade. Before building it, rerun the same tasks with the history padded to 14-40 k tokens and 30+ step variants; build D only if A then falls and D recovers it.
3. Add the production-side counter of phase 0 (per-step prompt tokens for turns of 6+ steps) so the question can be answered from real traffic.
