## 915. Chat board: split a multi-question message into cards, run them, weave one answer (2026-12-13, branch `docs/chat-board-spec`)

Design, and **slice 1 (backend) as built, see §915.12**. **Why (the owner's words, condensed).** With small local models, a burst of questions in one
message gets shallower answers: the model spreads one pass of attention over all of them. The **chat board** splits
such a message into **cards** (one per question or independent subtask), works on them **one at a time or in
parallel up to N** (a setting), then **weaves the answers into one final synthesis**. It is useful in every chat,
not only in one domain: for example an agent that has to consult two specialists, an Italian-tax one and a
French-tax one, and then reconcile them.

It is the chat-side sibling of the session board of [§779](0779-kanban-session-board.md) (ERI Code, QuERI) and an
**extension of the long job** of [§109](0109-long-jobs-lavoro-lungo-a-plan-one-chat-turn-per-subtask-a.md)
(`assist/longjob.py`, `piano_lavoro`), reusing the consult sub-turn of
[§117](0117-eri-consults-the-specialist-agents-a-generated-roster-and.md) and
[§264](0264-agents-p2-autonomy-levels-proposals-alias-consult-opt-in.md). It creates no new runtime.

### 915.1 What exists and what the evidence says

| Piece | Today | Use here |
|---|---|---|
| `piano_lavoro` + `longjob.py` (§109) | Model-written plan of 3..15 subtasks, run **sequentially** by a background task, one chat turn each, then a synthesis turn; no confirmation; «Ferma» stops all; a failed subtask does not stop the job | The board **reuses its plan validation, cancel, restart and synthesis**; it adds a visible card model, parallelism and per-card executors |
| `consult_agent` (§117, §264) | A fresh sub-turn for one specialist: clean context (question + short `context`), same principal and approvals, sources merged into the caller's `[n]`, depth 1, `CONSULT_MAX_PER_TURN` per turn, `CONSULT_MAX_PARALLEL` at once (§264.8, PR `fix/consult-limits`: semaphore per turn and per process, extras WAIT) | A card assigned to a specialist **is** a consult; the board does not invent a second limit mechanism |
| Session board (§779, §787) | Ephemeral, per session, one card at a time, shared live context, `clean` is an option per card, flag off, person-written board needs no gate, model-written plan behind a second switch | Same data-model vocabulary, same «ephemeral, save-as optional» rule |
| Steps in the chat | Web: `mem0-dashboard/js/chat/steps.js` + `consult-card.js` (one card per consult step, live tool list, elapsed time, collapsed to a line). Kotlin: `ChatStep` + `TurnTimeline` in `apps/brain-android/core/chatui` (the web's test vectors, §312.5) | The board view is **a grouping of steps the clients already render**, not a new transport |

**Evidence** (`docs/design/2026-11-15-local-dag-planning.md` §7, 126 scored runs, local model, synthetic tasks
of 6-22 tool calls): the plain loop succeeded **90 %**, `longjob` as it is **71 %**, clean per-node micro-contexts
**74 %** with **340 repeated identical tool calls against 4** and **3.7x** the wall time. The rule written in
advance («ship only if clean beats the loop by 15 points») failed and DAG v1 was not built. Three consequences:

1. Those tasks were **dependent** multi-step work, where a clean node loses what its predecessors found. A burst of
   **independent questions** is the opposite regime, so a clean micro-context is *expected* to help there, but this
   is a **hypothesis to measure (§915.9), not a claim**; the benchmark neither supports nor refutes it.
2. The benchmark's prompts were short (about 2.6 k tokens at step 1); it says nothing about 14-40 k contexts, which
   is where a burst answered in one pass is supposed to degrade.
3. Therefore: the board is **off by default**, the person-written / person-requested board needs no gate (it adds
   no model behaviour), and the **model-decided** board is gated by §915.9.

### 915.2 When it activates

Never silently. Three ways in, all visible:

1. **The model decides**, with an explicit tool `board_plan {cards: [{title, prompt, depends_on?, agent?, parallel_ok?}]}`.
   It is offered only when `CHAT_BOARD` is on for the person and the agent (§915.8) and the turn has an open tool
   profile (as `consult_agent`, §117.2; a closed profile such as a channel or a follow-up never gets it). The tool
   description says when to use it: **two or more independent questions or subtasks** in one message, or a request
   that needs two specialists; **not** for a single question, a chain where each step needs the previous result
   (use the normal loop, §915.1), or small talk. The model may also call it after a first look, not only at the
   start. There is **no hidden heuristic that triggers the board**; at most, a *hint block* in the prompt (a message
   with 3+ question marks or a numbered list) tells the model the tool exists. The decision stays the model's, and
   it is always shown as a tool step.
2. **The person asks**: «split into cards», «spezza in schede», a «/schede» prefix (stripped, like «/lavoro» in
   §109), or a **«Board» toggle** in the composer for that message. The model then must call `board_plan`.
3. **The person turns it off** for a message («answer in one go», «tutto insieme», toggle) or for good (§915.8).
   Off always wins over the model's wish.

`board_plan` validates 2..`CHAT_BOARD_MAX_CARDS` cards (a wrong plan goes back to the model in words, as in
§109), needs a stored conversation, and refuses inside a card (no nesting, as `piano_lavoro`). `piano_lavoro` and
`board_plan` are **one decision, not two**: the model picks `board_plan` for independent questions that are each
small and `piano_lavoro` for one large background job; with the board off nothing changes for `piano_lavoro`.

### 915.3 Data model

One board per **conversation turn that created it**; it lives **in the conversation** as entries (kind `board`,
event `{board_id, rev}`) so it survives reload, restart and the person's other devices, and **disappears with the
conversation**. It is **ephemeral** like §779: nothing is stored outside the conversation; an explicit
**«Save as…»** turns the cards into tasks (§4) or a note. No separate table in this slice (the entries and
`bgtasks.meta` hold it, as the long job's results do).

```
Card { id "k_<ulid>", n (1,2,3… in the board), title ≤ 120, prompt ≤ 2 KiB,
       state todo|doing|done|blocked,
       result ≤ CHAT_BOARD_RESULT_CHARS (default 1500) , result_short ≤ 200 (one line for the ledger and the card face),
       sources [ {n, title, url?} ] (the card's own, renumbered at synthesis),
       deps [card ids] (optional, acyclic),
       executor { kind: model | agent, agent? },      // §915.4
       context clean|shared  (default clean for independent cards),
       parallel_ok bool (default true if no deps; false = «run alone»),
       error { code: failed|timeout|cancelled|refused|budget|dependency, text ≤ 300 } | null,
       attempts, started_at, elapsed_s }
Board { id, rev, state planning|running|synthesizing|done|stopped, cards[], limits {cards, parallel}, source model|person }
```

`blocked` means «cannot run now» (a dependency failed, an approval is pending, the budget is exhausted); the
reason is in `error`. A card **waiting for a parallel slot** is `todo` with a `waiting` flag, not a fifth state.
Limits: at most `CHAT_BOARD_MAX_CARDS` cards (§915.5; the hard ceiling is 10), prompt ≤ 2 KiB, board ≤ 64 KiB;
text is redacted by the masks the steps already use. The person can add, edit, delete and reorder `todo` cards
before they start and add cards later (a person-written card is `source: person`).

### 915.4 Who runs a card, and with what context

| Executor | What it is | Context |
|---|---|---|
| `agent` | a **consult sub-turn** (§117.3) to a specialist the person may use: the same resolution, allowlist, principal, approvals, sources, `CONSULTED` block | **Clean** by construction: question + short `context` ≤ `CONSULT_CONTEXT_CHARS` |
| `model` | the conversation's own model with **all its normal tools**, as a long-job subtask turn (§109: same approvals, artifacts, `allowed_tools` None) | `clean` (default) or `shared` |

- **`clean`** (the default for independent cards): a fresh session that gets the **verbatim card prompt**, the
  person's **original message** (so no intent is lost to the planner's paraphrase), and, for a card with `deps`,
  the typed results of those dependencies capped at 600 characters each. It sees **no other card's work**.
  The benchmark's lesson is applied on purpose: the failures of clean nodes came from *dependent* nodes seeing
  600-char summaries and re-fetching what they could not see (340 repeated calls). So a card with dependencies on
  data that must be exact **runs `shared`**, or the dependency is dropped and the card is merged into its
  predecessor by the planner prompt.
- **`shared`**: the card runs in the conversation's live context with the ledger (id, title, state, `result_short`
  of every card, ≤ 1200 characters) in its prompt, as §779.1 does for the session board. It is **sequential only**
  (`parallel_ok` is ignored), because two turns cannot extend one live context at once.
- **When to prefer which**: independent questions, a specialist per card, a long burst on a small context window →
  `clean` (expected to win: shorter prompts, no cross-talk, parallelizable). Chains, writes that must reflect an
  earlier result, anything where card B needs the exact output of A → no board, or `shared`/sequential. The
  planner prompt says this; §915.9 measures it.
- A card never calls `board_plan`, `piano_lavoro`, or `consult_agent` to a *different* depth: a `model` card may
  consult a specialist like any turn (one level, counted in the consult limit of §915.5), an `agent` card consults
  nothing (§117.3, depth 1).

### 915.5 Execution and the two limits

The board runs as **one `bgtasks` task** (origin `chat_board`, reusing §109's worker, restart recovery
`attempts < 2`, and «Ferma»). It is a scheduler over cards: `ready` = `todo` and every `dep` is `done`. Two
**distinct, configurable** limits (the owner's decision):

| Setting | Meaning | Default | Range |
|---|---|---|---|
| `CHAT_BOARD_MAX_CARDS` | **total** cards (board cards and the consults they start) per turn | **6** | 2..10 (clipped, never an error) |
| `CHAT_BOARD_PARALLEL` | how many cards run **at the same moment** | **3** | 0 = board **off**, 1 = one at a time (a single model or a single call at a time), up to the global gate |

Names follow §264.8 (`CONSULT_MAX_PER_TURN` = total, `CONSULT_MAX_PARALLEL` = at once, `CONSULT_MAX_PER_TURN_CAP`
= ceiling of 10), which the open PR `fix/consult-limits` introduces; this section **depends on that PR and does
not redefine them**. Rules:

1. **One global gate.** The board takes a place from **the same process-wide semaphore as the consults**
   (`CONSULT_MAX_PARALLEL`, shared by all people and turns), then also respects its own per-board
   `CHAT_BOARD_PARALLEL`. So `CHAT_BOARD_PARALLEL` **can never exceed** the global gate: the effective
   parallelism is `min(CHAT_BOARD_PARALLEL, gate places free)`. If the operator wants the board to have more places
   than consults, there is **one** new operator value, `LLM_MAX_PARALLEL` (the backend's real capacity: llama-swap
   `parallel` setting, default 3), and both consult and board take places from it; `CONSULT_MAX_PARALLEL` and
   `CHAT_BOARD_PARALLEL` become per-feature ceilings below it. (If that PR has merged by implementation time, name
   and reuse its gate; do not build a second one.)
2. **Excess cards WAIT**, never refused. A waiting card shows «waiting for a free place»; its timeout and retries
   start **when it really starts**. Places are released on every path (success, error, timeout, stop).
3. **A card that is a consult counts in both**: it takes a board place and counts toward the total of §915.5
   (`CHAT_BOARD_MAX_CARDS`) and toward the consult total of the caller (§264.8); the stricter wins. A `model`
   card that itself consults a specialist takes **one more** place only while that sub-turn runs, never above the
   gate, and never holds its own place while waiting for the consult's place (the card's place is released and
   re-acquired, so a board of N cards cannot deadlock the gate).
4. **Priority.** Interactive turns outrank board cards: a normal chat turn (any person) is never queued behind a
   board card for a place; board cards use the background LLM lane like §109, and **one board per person at a time**
   (a second one is queued, `bg.too_many` as for `delegate_task`).
5. `CHAT_BOARD_PARALLEL=1` with sequential order is the **baseline mode** and must always work; parallelism is an
   optimization, never required for correctness.
6. Order: the planner's order, then `deps`; the person can reorder `todo` cards.

### 915.6 Synthesis

After the last card ends (done, failed, or stopped), **one synthesis turn** runs in the conversation's context: the
person's original message, the cards' titles, states and results (each ≤ `CHAT_BOARD_RESULT_CHARS`), and the
instruction to answer **the person's whole message, in their language, one answer, not a list of cards**.

- **Order and form**: the answer follows the person's own order of questions; a short per-question answer is
  fine when it reads better, with no card jargon («card 3») in the text.
- **Conflicts**: if two cards disagree (two specialists on one point), the synthesis **says so, names both
  sources and does not pick silently**; if a card is more specific to the person's case, it says why it leans
  that way. It never invents a reconciliation.
- **Citations**: each card's sources are merged and **renumbered** into the final `[n]` list (as §117.3's
  `TurnSources` does for consults); a fact keeps the card's source. An `agent` card is named («the tax agent
  said…», §117.1).
- **Failure and timeout**: a failed, timed-out or stopped card **does not stop the others**. The synthesis gets
  the card's error and **must state what is missing and why** («the French-tax specialist did not answer in
  time»), and offers to retry that card. If **every** card failed, no synthesis: a short note with the reasons
  (the long job's `long_job_report` pattern, kind `board_report`).
- A failed synthesis turn is replaced by the same `board_report` note holding the cards' results, so nothing
  computed is lost.
- **Push**: the usual `bgtasks` push for a board that took long (≥ `CHAT_BOARD_PUSH_AFTER_S`, default 60), body ≤ 300
  characters; none when the person is watching.

### 915.7 UI (web and apps)

**Principle: no surprises. Every card is visible; nothing runs that is not on screen.**

- **One component per client, drawn from the steps the clients already receive**: a new step kind `board`
  (alongside tool and reasoning, `ChatStep` on Kotlin, `steps.js` on the web) carrying the board's `rev` and card
  deltas. Web: `mem0-dashboard/js/chat/board-card.js` (the sibling of `consult-card.js`); Kotlin: a `BoardCard`
  composable in `core/chatui` fed by `TurnTimeline`; Android, iOS and desktop share it through the KMP core, so
  each platform adds only its list container. The model of the view is a **pure function** with shared test
  vectors (the web's `steps.test.mjs` and Kotlin's `TurnTimelineTest` pattern, §312.5).
- **Layout**: a **vertical list of cards**, not columns (the chat is narrow): number, title, state chip
  (To do / Doing / Done / Blocked, plus «waiting» and the executor: model or specialist avatar and name as in the
  consult card), elapsed time, a one-line `result_short`, expandable to the card's own tool steps (the same
  collapsed «work» row, §312) and full result. A header line: «3 of 5 cards · 2 running · limit 3».
- **Controls**: **Stop all** (the existing «Ferma»), **Stop** on a card, **Retry** on a failed/blocked card,
  **Reorder** and **Edit prompt** for `todo` cards, **Add card**, **Skip**, and «Save as tasks». A per-board
  «run one at a time» switch (sets the board's parallelism to 1). Reorder and edits send a closed op set
  (`board_ops`, `rev`-checked, as §779's ops) to a new route `POST /v1/app/boards/{id}/ops`; the server validates;
  no client can start a card the scheduler would refuse.
- **Live**: the cards update through the **existing turn stream and bgtasks status** (no new transport); a
  reload rebuilds the board from its stored entries. When the board finishes, the synthesis streams as a normal
  assistant message below it, and the card list **collapses to one line** («5 cards · 1 failed») with «Open».
- **The plan is shown before anything runs** when the model decided it (`source: model`): the cards appear as
  `todo` and the board starts after a **short, visible countdown (default 5 s) with «Start now», «Edit», «Cancel»**;
  `CHAT_BOARD_CONFIRM=always` makes it wait for the person, `never` starts at once. The person-requested board
  starts at once. (This differs from §109's «no confirmation» on purpose: a board can spend several consults.)
- **Accessibility and i18n**: the state is text, never colour alone; announced to screen readers. Strings in
  **English and Italian** (`board.*` keys in `mem0-dashboard/locales/{en,it}.json` and the Android/Kotlin resources
  as the repo's i18n lint and the Android string ratchet require; other languages through Weblate). Card
  titles and prompts are the model's/person's text and are **not translated** (§114.1).

### 915.8 Settings, privacy, security, costs

- **Flags**: `CHAT_BOARD` (operator, **off by default**) is the master. When on, it is **per person** (a
  settings toggle, default off) **and per agent** (`agents.meta.board`, the same path as `can_consult`, §264.1;
  default inherits the person's setting; an agent may force it off). Both must allow it for `board_plan` to be
  offered. `CHAT_BOARD_PARALLEL` and `CHAT_BOARD_MAX_CARDS` are operator defaults; the person may **lower** them
  (never raise above the operator's) in the same settings area as the consult limit, and an agent may carry
  its own `board_max_cards` like `consult_per_turn` (§264.8), clipped to 10.
- **Same rules as a normal turn**: every card turn goes through the same approval policy (§26, §264.2); an
  approval inside a card belongs to the conversation, names the card, and the card is `blocked: approval` until
  answered, **without holding a parallel place**; an approval that expires blocks that card only. An agent's
  autonomy level and tool allowlist apply to its cards. **Nothing a normal turn may not do** is possible
  through a board; a card cannot raise a permission.
- **Costs**: every card and the synthesis count in the person's budget and token accounting exactly like the
  turns they are (a board of 5 cards ≈ 5 sub-turns + 1 synthesis ≈ 6 turns of tokens, which the planner prompt
  states: a **small burst is cheaper in one message**; the board is for when quality matters more). A budget
  exhausted mid-board blocks the remaining cards (`error: budget`) and the synthesis says so. The
  rate limiter's per-person tier, if present when this is built, applies per card turn (no
  such section exists at the time of writing, so none is assumed).
- **BYOK / cloud models**: a card uses whatever model the conversation or agent already uses; a cloud BYOK model
  counts as it does today. **No new data goes to any external service**: the board adds no tool, no provider, no
  telemetry. The cost warning of a paid model appears **once per board** with the plan (cards × model), not per
  card.
- **Privacy**: card text, results and the ledger are conversation content (same scope, same redaction, same
  retention and deletion with the conversation); the global gate and the board log carry **no content**, only
  ids, states and timings. A shared account's conversation keeps its shared scope (§16.6).
- **Cancel and time**: **Stop all** cancels the board task, every running card's turn (cooperatively, as
  §109's cancel, WebSocket `cancel` or the route), frees all places, and runs **no synthesis** except a short
  `board_report`; **Stop card** cancels one card (the others go on; the synthesis says it was stopped).
  Timeouts: `CHAT_BOARD_CARD_TIMEOUT_S` (default 600) per card, `CHAT_BOARD_BUDGET_S` (default 1800) for the board,
  after which `todo` cards are skipped and the synthesis starts with what exists, as `LONGJOB_BUDGET_S`.
  A server restart resumes from the unfinished cards with saved results (§109 restart).

| Variable | Default | |
|---|---|---|
| `CHAT_BOARD` | `0` | master flag; the person and the agent switch it on |
| `CHAT_BOARD_MAX_CARDS` | 6 | total cards per turn, ceiling 10 |
| `CHAT_BOARD_PARALLEL` | 3 | at once; 1 = sequential; 0 = off; never above the global gate |
| `CHAT_BOARD_CARD_TIMEOUT_S` | 600 | wall time per card |
| `CHAT_BOARD_BUDGET_S` | 1800 | wall time for the board |
| `CHAT_BOARD_RESULT_CHARS` | 1500 | kept per card result |
| `CHAT_BOARD_CONFIRM` | `countdown` | `never` / `countdown` / `always` for a model-written plan |
| `CHAT_BOARD_PUSH_AFTER_S` | 60 | push when the board ran longer |

### 915.9 Acceptance gate (mandatory before any default-on)

The board is **off** until this passes; a person or agent may still switch it on earlier, knowing it is
unmeasured (the settings text says so).

- **Set**: **20 synthetic bursts**, each a message of 3-6 questions or independent subtasks, mixed: factual
  lookups in the person's data, calculations, short writing, and **at least 6 bursts that need two specialists**
  (for example an Italy-tax and a France-tax agent, built from synthetic agents with fixed tool servers). Invented
  data only; the harness lives beside `brain-assist/tests/bench_dag/` (§227) and reuses its state-based oracles
  (a checklist per question, no LLM judge); 3 seeds, arm order rotated, same model for both arms.
- **Arms**: **A** the burst as one message (the plain loop with `consult_agent`, as today); **B** the board with
  `clean` cards, `CHAT_BOARD_PARALLEL=1`; **C** the board with `clean` cards, `CHAT_BOARD_PARALLEL=3`; **D**
  optionally the board with `shared` cards. Local model through llama-swap with the parallel slots production uses.
- **Metrics**: per-question correctness (all checks, and partial credit), **minutes** (median, p90), **LLM
  calls and tool calls**, repeated identical calls, prompt tokens, synthesis faults (a card's answer lost or
  contradicted without being said).
- **Rule, written now**: the board (B or C) is allowed to be on by default **only if** (1) its success is **not
  more than 3 points below A** overall and **no worse than A on the specialist bursts**, (2) its median wall time
  is **no more than 1.5x A** (parallel C) , (3) it loses **no question silently** (zero synthesis faults of the
  «dropped / contradicted without saying» kind) and (4) a card's failure leaves the other answers intact in every
  seeded fault-injection run. **To make it the default for a person** it must **beat A by ≥ 10 points** of
  per-question success on the independent-question bursts; **«not worse»** alone justifies only offering the toggle
  (which is already allowed). Parallelism C is kept as the default only if its time is ≤ B's and its success is
  within 2 points of B's; otherwise the default `CHAT_BOARD_PARALLEL` becomes 1.
- If it fails, the flag stays off, the result is written to `docs/design/` as the DAG report was (including the
  disclosed deviations), and only the **person-requested** board ships. Applying the rule after seeing results
  and moving it is not allowed.

### 915.10 Phases (small PRs) and what is NOT included

1. **PR-1, backend board + tool.** Model and entries (§915.3), `board_plan` validation, `CHAT_BOARD*` settings
   (operator, person, agent), sequential execution with `CHAT_BOARD_PARALLEL=1` on the `bgtasks` task, `clean`
   `model` cards and `agent` cards (consult), stop, restart. Flag off; unit tests with a fake model.
2. **PR-2, parallel execution with the semaphore.** The global gate (reusing `fix/consult-limits`' semaphore),
   waiting cards, deadlock-free consult-inside-card, per-person queue, priority of interactive turns; tests with
   a fake backend for ordering, release on every path and the cap.
3. **PR-3, synthesis.** The synthesis turn, source renumbering, conflicts, failed cards, `board_report`, push.
4. **PR-4, web UI.** `board-card.js`, step kind `board`, controls and ops route, countdown, collapse, `en` + `it`.
5. **PR-5, apps.** `BoardCard` in the KMP `core/chatui`, Android first, iOS/desktop through the same core; shared
   test vectors; `en` + `it` resources.
6. **PR-6, evaluation.** The §915.9 harness and report; flip nothing by itself.

**Not included, on purpose**: no change to the session board (§779) or ERI Code; no DAG scheduler or
`needs`-typed outputs (§915.1: DAG v1 was not built); no automatic activation by heuristic; no card that
**writes to the person's data without the normal approval**; no cross-conversation boards; no nested boards or
specialist-to-specialist fan-out (depth stays 1); no persistence beyond the conversation except «Save as…»; no
new model, provider or external service; no rate-limiter integration until a tier exists; no default-on before
§915.9; no kanban columns in the chat (the project board of §778 is a different product).

### 915.11 Tests and what is verified

Written as design (slice 1 is built, §915.12). What was read to write this (origin/main at
`4c9055355`): §109, §117, §264 (and §264.8 on `origin/fix/consult-limits`, **not merged**: the names
`CONSULT_MAX_PARALLEL`, `CONSULT_MAX_PER_TURN`, `CONSULT_MAX_PER_TURN_CAP` are taken from its text and must be
re-checked at implementation time), §779, §787, §854, `docs/design/2026-11-15-local-dag-planning.md` §7, and the
web (`consult-card.js`) and Kotlin (`TurnTimelineTest`) step renderers. Decided by the owner (2026-12-13): the countdown default of 5 s with «Start now» / «Edit» / «Cancel» stays; the defaults `CHAT_BOARD_MAX_CARDS` 6 and `CHAT_BOARD_PARALLEL` 3 stay; `LLM_MAX_PARALLEL` **is introduced** as the backend's real capacity (llama-swap slots; 1 for a single model that takes one call at a time), and the consult and board ceilings (`CONSULT_MAX_PARALLEL`, `CHAT_BOARD_PARALLEL`) are clamped under it, so a person configures the backend once. No open points remain.


### 915.12 Slice 1 as built (backend, 2026-12-15, branch `feat/chat-board`)

Everything is **off**: the board needs `CHAT_BOARD_ENABLED=1` (operator) **and** the person's own switch
(`chat_prefs` field `board`, `PUT /v1/app/chat/prefs`), and nothing runs without both. The spec's own defaults
(`CHAT_BOARD_PARALLEL` 3, `CHAT_BOARD_MAX_CARDS` 6) are kept, but they only matter once the master flag is on.
Code: `brain-assist/assist/chatboard.py` (a leaf module: only `errors` and `user_texts` at the top),
the tool `board_plan` in `assist/tools/background.py` (next to `piano_lavoro`, so no module joins an import cycle), wiring in `bgtasks.py`, `agents/consult.py`, `llm.py`,
`orchestration/turn.py`; tests `tests/test_chatboard.py` (27, fake LLM or fake card executor, no network).

**What exists**

- **`board_plan {cards: [{title, prompt, agent?, depends_on?, parallel_ok?}]}`** (§915.2 way 1, and way 2 when the
  message starts with `/schede`: the model is then expected to call it, the board source is `person` and it starts
  at once). Offered **last** in the tool list (`chatboard.offer`, not in `CANONICAL`) only to a plain ERI turn of
  an open profile of a chat client: never to an agent's turn, a voice/WhatsApp/API/channel turn, a work space, a
  temporary chat or inside a card. Validation (`clean_plan`): 2..`CHAT_BOARD_MAX_CARDS` cards (clipped to 2..10),
  title ≤ 120, prompt ≤ 2 KiB, `depends_on` only EARLIER card numbers (so the graph is acyclic by construction),
  `agent` must resolve in the consult roster of the person; a wrong plan goes back to the model in words. One
  board per person at a time; a stored conversation is required.
- **The board** lives in the `meta` of a `bgtasks` task of origin **`chat_board`** (the whole board, ≤ 64 KiB by
  the card limits) and is saved after every card change; a restart re-queues the task (`bgtasks.recover`), cards
  left `doing` start again, `done` cards keep their result. The conversation holds ONE entry of kind `board`
  (`event {type: "board", board_id, rev}`) written when the board starts, then the answer (`board_answer`) or a
  `board_report`. `GET /v1/app/tasks-bg/{id}` returns `board` (below).
- **Cards**: `todo|doing|done|blocked`, `waiting` flag, `error {code, text}` with the §915.3 codes, executor
  `model` or `agent`. Only **`clean`** context is built (§915.4): a card is a fresh sub-turn that reads its own
  prompt, the person's original message and its dependencies' results (600 chars each); nothing is written into
  the conversation (`channel.board_card` makes `start_turn` skip the history binding, like an eval or a consult).
  A `model` card has every tool of a normal turn; an `agent` card is `consult._sub_turn` (same resolution,
  allowlist and approvals as `consult_agent`, depth 1). Inside a card `board_plan`, `piano_lavoro` and in-turn
  waiting for a job are refused.
- **Scheduler** (§915.5): ready = `todo` with every dep `done`; a card with a failed dependency becomes
  `blocked: dependency`; `parallel_ok=false` runs alone; a failed card never stops the others; at the budget the
  remaining `todo` cards become `blocked: budget`. Parallelism is `min(CHAT_BOARD_PARALLEL, LLM_MAX_PARALLEL)`
  and every running card ALSO holds a place of the **process-wide consult gate** (`consult.global_place()`,
  `CONSULT_MAX_PARALLEL`): excess cards wait (`waiting: true`), places are released on every path. A consult
  started INSIDE a card rides on the card's place (`consult.PLACE_HELD`), so a board of N cards cannot deadlock the
  gate. Cards run in the background LLM lane (`llm.background()`), so interactive turns keep priority.
- **`LLM_MAX_PARALLEL`** (default 3, `llm.max_parallel()`) is introduced as decided: `consult.cfg()["parallel"]` and
  the board parallelism are clamped under it (with the default 3 nothing changes for consults).
- **Start gate** for a model-written plan (§915.7): `CHAT_BOARD_CONFIRM` `countdown` (default; `CHAT_BOARD_COUNTDOWN_S`
  = 5), `always` (waits for «Start now», at most 15 minutes, then the board is cancelled) or `never`; a
  person-requested board starts at once. `POST /v1/app/tasks-bg/{id}/board/start` is «Start now».
- **Synthesis** (§915.6): one tool-less sub-turn that reads the original message and every card's result (sources
  renumbered into one `[n]` list, an `agent` card named, a failed card shown as `NOT ANSWERED (code)` with an
  instruction to say what is missing and why and to offer a retry, disagreements to be named). Written to the
  conversation as an assistant entry of kind `board_answer` (`sources` in its meta). A failed synthesis, or no
  card done, writes a `board_report` (kind) with the results or the reasons instead. It is NOT streamed in slice 1.
- **Stop**: `POST /v1/app/tasks-bg/{id}/cancel` (existing route) stops the whole board: running cards are
  cancelled, no synthesis, a short `board_report`, no push. `POST /v1/app/tasks-bg/{id}/board/cards/{card}/stop`
  stops one card (`blocked: cancelled`); the others go on and the synthesis says it was stopped.

**The event and the snapshot the clients render (the contract for slices 4-5)**

- Live: the existing `conversation_updated` message (`turns.announce`) with `reason: "board_update"`,
  `board_id`, `rev` (grows by one on every change) and `board`: the snapshot below. (`reason: "board"` is the
  announcement of the stored `board` entry itself, like any note.) A client redraws from the snapshot with the
  highest `rev`; a reload rebuilds from the stored entry's `event.board_id` and `GET /v1/app/tasks-bg/{id}`.
- Snapshot (`public_board`, no prompts, no full results): `{id, rev, state: planning|running|synthesizing|done|stopped,
  source: model|person, confirm, starts_at, limits {cards, parallel}, done, total, cards: [{id, n, title,
  state, waiting, deps [ids], executor {kind: model|agent, agent?}, result_short, sources [{n, title, url?}],
  error {code, text}|null, elapsed_s, attempts}]}`.

**Where the build departs from the design**

- The master flag is `CHAT_BOARD_ENABLED` (the table above says `CHAT_BOARD`). The person's switch is the
  `chat_prefs` field `board` (default false); the per-agent `agents.meta.board` switch is not built: an agent's
  own turns never get `board_plan` (conservative), and the person-lowered limits and `board_max_cards` per agent
  are not built either.
- The `/schede` prefix is not stripped from the message (the model sees it and the tool strips it for the board's
  `message`); the composer toggle and the «answer in one go» off-switch need the clients (slice 4-5).
- `shared` context cards are not built (only `clean`); `CHAT_BOARD_PUSH_AFTER_S` is not built (the usual
  `bgtasks` push applies, none when the person watches); ops (`board_ops`: reorder, edit, add, skip, retry) and the
  «run one at a time» switch are not built: only «Start now», «Stop all» and «Stop card». The route is under the
  existing `tasks-bg` router, not `/v1/app/boards/{id}/ops`.
- An approval needed inside a card is not routed to the person as a card that blocks the card without holding
  a place: a card whose turn ends asking for an approval ends with that text as its result. Until the clients
  can answer it (next slices), prefer read-only work in boards. (Corrected in §915.13: the approval does reach the chat.)
- The consult gate is the one that already existed in `consult.py` (merged before this slice), exposed as
  `consult.global_place()`; no second gate was built.
- The board runs one clean sub-turn per card, which is **not** the long job's «one chat turn per subtask»: cards
  do not appear as turns in the conversation, only on the board.
- The §915.9 acceptance gate is NOT run: the board stays behind both switches, and the model-decided board must
  stay off by default for people until it passes. Slice 1 changes no default.

**Variables added** (also in `docs/operate/env-reference.md` and `.env.full`): `CHAT_BOARD_ENABLED` (0), `CHAT_BOARD_MAX_CARDS` (6),
`CHAT_BOARD_PARALLEL` (3), `CHAT_BOARD_CARD_TIMEOUT_S` (600), `CHAT_BOARD_BUDGET_S` (1800),
`CHAT_BOARD_RESULT_CHARS` (1500), `CHAT_BOARD_CONFIRM` (countdown), `CHAT_BOARD_COUNTDOWN_S` (5),
`CHAT_BOARD_CARD_STEPS` (12), `LLM_MAX_PARALLEL` (3).

**Next slices** (replace §915.10's numbering for what is left): (2) a per-board «run one at a time», person-lowered
limits and per-agent switch (`agents.meta.board`, `board_max_cards`), `shared` cards, `CHAT_BOARD_PUSH_AFTER_S`,
the closed `board_ops` set (reorder, edit, add, skip, retry) with its `rev`-checked route; (3) approvals inside a
card (block the card, not a place) and a streamed synthesis; (4) web UI (`board-card.js`, countdown, controls,
`en` + `it`); (5) apps (`BoardCard` in the KMP core, Android first, iOS and desktop); (6) the §915.9 evaluation
harness and report (flips nothing by itself).


### 915.13 Slice 2 as built (the board card in the clients, 2026-12-15, branch `feat/chat-board-ui`)

Still everything **off** (`CHAT_BOARD_ENABLED=0`, `chat_prefs.board=false`); this slice only draws what slice 1 sends.

**What is visible where**

- **ERI Chat (Android and iOS, shared KMP `core/chatui`)**: `BoardCard` (`ui/BoardCard.kt`) fed by the pure `BoardCardModel`
  (`conversation/BoardCardModel.kt`), drawn by `ConversationPane` in place of the stored `board` entry. Same for the iOS chat host
  (`ChatPane` in `ChatPaneHost.kt`, used through `ChatScreens`; written by reading, iOS cannot be built or run on the server). Live: `ServerMessage.ConversationUpdated` now carries `board_id` and `board`; the view model keeps the
  snapshot with the highest `rev` (`ConversationVmBoard.kt`) and does NOT reload the chat per card change. Reopened chat: the pane
  asks the view model for the snapshot of each stored `board` entry once (`GET /v1/app/tasks-bg/{id}`); a gone task leaves the
  stored text (the checklist). A chat with a running board also keeps listening: the server counts the board's task in `bg_pending`.
- **Web (`mem0-dashboard`)**: `js/chat/board-card.js` (pure `boardModel`, markup), `js/chat/page/board.js` (snapshots, the three
  controls), wired in `page/turns.js` (`board_update` goes to the card, not to the «what is new» check), `page/messages.js` (the
  stored entry), `page/events.js` (clicks). The routes the card calls are added to the nginx allowlist (the crews location, which has room).
- **Switch**: `chat_prefs.board`. Web: Settings → Chat, «Split several questions into cards». Apps: shown, not changed (web-first);
  the Kotlin field is nullable so another pref's save never sends `board`.
- **The card**: header «Board · 3 of 5 cards · 2 running» with «Stop all» (and «Start now» while the plan waits for its countdown);
  one row per card: number, title, state as text (To do / Doing / Waiting for a free place / Done / Blocked), the specialist's name
  for an `agent` card, elapsed time (ticks from the moment the snapshot arrived), one line of result or the error, «Stop» on a
  `todo`/`doing` card. Open while the board works, one line when it ended; the person's tap wins.

**Cards, write tools and approvals: what was verified (read in the code and pinned by tests)**

- A `model` card runs with the same tools as a normal turn, write tools included. An `agent` card is `consult._sub_turn`
  (same allowlist and approvals). Nothing is read-only.
- An approval a tool needs creates an approval row with `conversation_id` = the person's chat, so the Approve/Deny card shows in the
  MAIN conversation (and as a push when nobody watches); every write path (`azione_server`, MCP writes, finance cards) passes
  `ctx.session.id` as the approval's `session_id`, which for a card is `board-{task}-{card}`. **Defect found and fixed here**: for a `model` card the session had no
  `conversation_id` (`consult.new_sub` does not copy it, a board card has no history binding), and `approvals.origin()` then
  overwrote the channel's conversation with `None`, so the card went to the phone only and `autoresume` had no chat to continue.
  `_exec_card` now sets `sess.conversation_id = cid`, as `_sub_turn` already did for an `agent` card.
- The tool call returns at once («NOTHING has been done yet; it expires in N minutes»), so the card's turn ENDS: the card becomes
  `done` with that sentence as its result. **There is no wait, so the 600 s card timeout never applies** and no place is held.
  The approval lives for `TTL_S` (900 s) on its own clock.
- After the person decides, `autoresume` (called from `approvals_pkg/outcome.py`, keyed only on the row's `conversation_id`; read in code, not run) writes the `approval_outcome` entry and starts ONE continuation turn in the main chat
  (not in the card); the card stays `done`. The board's synthesis may already have been written: it says what the card reported.
  A second state «blocked: approval» was NOT added: the board does not wait, so it would be false.
- **Small backend change**: the snapshot lists `approvals` (ids of the approvals the card's turn asked) per card, and `elapsed_s`
  of a running card is now live (up to the snapshot's time). The clients show «Waiting for your approval in the chat» while one of
  those ids is a pending approval card they hold; afterwards how it ended (approved, denied, expired…) from the chat's own
  `approval_outcome` entries, or the neutral «No longer waiting for approval» when no such entry is known (never a claim that
  someone answered). No new event: the card does not change when the approval is decided.

**Not in this slice** (unchanged from §915.12): ops (reorder, edit, add, skip, retry), «run one at a time», `shared` cards, a
streamed synthesis, the composer toggle and «answer in one go», the countdown seconds (the card says «planned» and offers «Start now»).
