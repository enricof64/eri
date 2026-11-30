## 779. The session board: the agent's own Kanban in ERI Code and QuERI, and the plan for both boards (2026-11-30, branch `docs/spec-kanban`)

Design only, no code. Tool B: a board the **agent keeps for itself** inside one session. It splits a big job into small cards, runs them **one at a time**, and lets the person see, reorder, edit, pause, stop, retry, add and **delegate** cards. It is **ephemeral**: it belongs to the session and disappears with it (an explicit «Salva come…» button turns it into tasks or tickets). It uses the component of [§778.2](0778-kanban-project-board.md) and, for the phone, the channel of §771; it creates no parallel system.

### 779.1 What exists today (read in the code, 2026-11-30)

| Piece | Where | Today | Consequence |
|---|---|---|---|
| ERI Code sessions | `code-runner/code_runner/*` (runner), `brain-assist/assist/code/*` (REST + SSE: `GET /v1/code/sessions/{sid}/events?after=` stream with `id: seq`; `POST …/message {delivery: prompt\|steer\|follow_up}`, `…/abort`, `…/model`, `…/mode`, `…/plan`, `…/plan/review`, `…/approvals/{id}`) | Four modes Classic/Plan/Semi-auto/Full-auto (`modes.py`); events `step`, `file_changed`, `checkpoint`, `check`, `pr_status`, `budget_warning`, `mode`, `model`…; wall/LLM-call budgets; loop guard; GPU slot | The board rides the same REST/SSE: new routes and one new event type, no new transport |
| Plan mode | `eri-pi/core/src/plan.ts` (`exit_plan`: shows the plan, the person approves, mode changes by the person's choice, never the model's); runner `session_plan.py` + `modes.py`: Plan = read-only, then an **OpenSpec change**; on approval **the runner feeds the `tasks.md` tasks one by one, verifies and archives** (`plan_tasks`: «run the tasks one by one», commit after each) | **A one-at-a-time task runner already exists in ERI Code**, driven by `tasks.md` (`parse_tasks`, `mark_done`, `progress`) | B must not add a second decomposer. For a session with an OpenSpec change the cards ARE the `tasks.md` tasks (projected); where there is **no OpenSpec or no git workspace** (host and direct projects: Plan is only the read-only flavour) the board needs its own card store |
| `working.md` | `eri-pi/core/prompts/working.md`, appended by `engine.working_note()` (§173): «3–7 item checklist for multi-step work» | The procedure already tells the model to checklist | The board is that checklist made visible and controllable |
| QuERI `todo` | `eri-pi/core/src/worktools.ts` (`todo`, `/todos`, widget `eri.todo`): the model's own checklist, **kept in the tool-result details so `/resume` and branching restore it**; only in the `eri` CLI, not in the runner | The seed of the board | The board **extends `todo`** (a `todo` item = a card without prompt); `todo` stays as an alias so nothing breaks |
| Background and sub-agents | QuERI `background.ts` (`bash_bg`, max 8), `subagents.ts` (`task`: a child `eri` process, **headless — what would need a yes is refused**, no `task` tool in the child, depth 1; project agents only if the folder is trusted). In ERI Code the sub-agent tool is **off** (`PI_TOOLS`, `engine.py:17`: the 14/09 three-hour loop) | Parallelism exists in QuERI and is deliberately absent in Code | Sub-agents on the board are phase-E / F3 of the plan, behind the same flag, **off by default** |
| Budgets | session `wall_s` / `max_llm_calls` + `budget_warning` (`session_limits.py`); per project `work_budget.record_code_run` (§106.3); paid models per key with monthly budget (§73, §373, §773) | Caps already exist | A card has caps of its own that can only be **lower**; spend is counted by the same paths |
| Models | `POST /v1/code/sessions/{sid}/model` (`set_model` event); egress claims `ecs1` list the allowed model ids; QuERI `roles.ts` (§670: plan/execute/review); `/model` (another agent is changing `provider.ts`, `store.ts`, `args.ts`…) | A session switches model mid-run | Delegation reuses `set_model` / roles; it adds **no** per-card provider logic and waits for `/model` to merge |
| Remote channel | §771 phase 1 (in implementation): SSE `…/stream` of mirror events (`seq`, `state`, `request`, `ack`), closed message kinds `prompt·interrupt·mode·answer`, no command/path/tool field, nonce, rate limit 10/min, approvals expire in 45 s, audit without content; the mirror's events are a **pure function of the session's entries** (`sync/events.ts`: kinds `message·tool_call·tool_result·model·compaction`) | QuERI → phone | Board changes are session entries, so the mirror gets them for free and redaction applies; one new event kind and one new message kind (§779.5) |
| ERI Chat «lavoro lungo» | `assist/longjob.py` (§109), `piano_lavoro` | Chat-side plan-and-execute with a turn per subtask | Not touched (ERI Chat is not in scope) |

**The evidence that shapes B** (`docs/design/2026-11-15-local-dag-planning.md` §7, 126 scored runs on the local model, synthetic tasks of 6–22 tool calls): the plain loop **90 %** success, `longjob` as it is 71 %, **clean per-node micro-contexts 74 % with 340 repeated tool calls (against 4)**; wall time 3.7× for the clean arm. The rule written in advance («ship only if clean beats the loop by 15 points») failed and DAG v1 was not built. That test was on chat tasks, not on coding; B does not assume the result transfers, but it must not repeat the losing design.

**So B is a ledger and a control surface, not a different way of thinking:**
1. **Cards run in the same live session and engine** (shared context). The next card is a new prompt in the same conversation, the way `plan_tasks` already feeds `tasks.md`. A «clean» context (fresh child process, only the card + typed results of its dependencies, ≤ 600 chars each) is an **option per card**, used by sub-agent cards and by delegation to another model (which has no history anyway), never the default for the session's own model.
2. **What makes small cards useful is what the board adds around them:** a persistent state that survives compaction and restarts, a verification step per card, a visible log, and the person's ability to steer. The prompt of each card carries the **ledger** (id, title, status, one line of result for every card, ≤ 1200 chars) so a model that compacted its context still knows where it is.
3. **Acceptance gate before any claim** (phase PR-B1): run the board on 10 real tasks of the criteria of the plan (§5 of `piano-fasi-queri-code`) with the local model, **flag off by default**, compare with the same tasks without a board (success, minutes, repeated calls, loop-guard stops). Turning the *model-written plan* on by default needs it to be no worse; the **person-written board** (user adds the cards) needs no gate because it adds no model behaviour.

### 779.2 The model of a session board

One board per session, **at most 60 cards**, prompts ≤ 8 KiB, board ≤ 256 KiB. Columns are fixed (this scope's use of the §778.2 component): **Da fare** `todo`, **In corso** `doing`, **In verifica** `verify`, **Fatto** `done`, **Bloccato** `blocked`. «Pause all» is a flag of the board, not a column. `skipped` is `done` with a mark.

```
Card { id "c_<ulid>", n (1,2,3… per board), title ≤ 120, prompt ≤ 8 KiB,
       column, rank, priority low|normal|high, deps[card ids], source user|agent|openspec|import,
       executor { kind: session|model|subagent, model?, where: "here"|"server"|"api" },
       context shared|clean, parallel_ok bool (read-only card: may run beside another),
       verify { kind: none|project_check|command, command? },       // goes through the normal permission gate
       limits { max_steps ≤ session's, wall_s ≤ session's },
       blocked { reason approval|denied|expired|failed|interrupted|budget|dependency|stopped, text ≤ 300 } | null,
       started_at, elapsed_s (paused/approval waits excluded), attempts,
       steps [{t, text ≤ 120}] (last 5), files [{path, op}] (≤ 50), links [{kind pr|commit|branch, ref}],
       test { state none|running|passed|failed, summary ≤ 300 }, result ≤ 600 }
Board { rev, state idle|running|paused|done, running_card?, review_each bool, subagents { on, cap (default 2) },
        cards[], created_by }
```
Text of steps, files and results is **redacted** by the same masks as the mirror (`sync/redact.ts`; server side the existing masks). Nothing is stored outside the session.

**Where it lives.**
- **ERI Code:** the runner's session state (next to `plan`), persisted with the session; deleted with it (`DELETE /v1/code/sessions/{sid}` and the retention sweep). For a session **with an OpenSpec change**, cards with `source: openspec` are **projected from `tasks.md`** (`tasks.md` stays the truth for done / not done; the board adds state, log, files, tests); cards of other sources live only in the board. There is one runner for both: the existing `plan_tasks` loop gains the board as its source and its view; its commits-per-task and archive behaviour are unchanged.
- **QuERI:** the board is a **session entry** (the same mechanism that restores `todo` on `/resume` and branching), so closing the terminal and `eri --resume` restores it; no file outside the session, no server needed (works in the recovery kit, §772). The mirror derives `board` events from the entries.

### 779.3 The card state machine and the driver (the same rules in Python and TypeScript; golden-tested)

| From → to | Who / when |
|---|---|
| (new) → `todo` | the person, or the model with `board_add` (see rule 7), or import of `tasks.md` / of an exit_plan plan |
| `todo` → `doing` | the **driver**, only while `board.state = running`: the first `todo` card in rank order with all `deps` done, and no other writing card running |
| `doing` → `verify` | the model calls `board_done {summary}` (a turn that ends without it is asked once to call `board_done` or `board_block`; a second miss = `blocked(failed, «no report»)`) |
| `verify` → `done` | verification passed (`test.state = passed`, or `verify.kind = none`); with `review_each` on, only after **«Approva»** |
| `verify` → `blocked(failed)` | verification failed (the last 600 chars of output are the reason) |
| `doing` → `blocked(approval)` | an approval request is open for this card (the existing card; the board only shows it) |
| `blocked(approval)` → `doing` | the request is answered **allow**; answered **deny** or expired (45 s on the phone, §771.1) → `blocked(denied\|expired)`: **not** a silent permanent refusal: the person sees the card with «Riprova» / «Salta» |
| `doing` → `blocked(stopped)` | «Ferma la scheda» (abort of the current turn) |
| `doing` → `todo` | «Pausa subito» (pause + interrupt; attempts not counted, log kept) |
| `blocked` → `todo` (Riprova) / `done` (Salta, marked) | the person; `Riprova` may carry a note that is appended to the card's prompt |
| any → `blocked(interrupted)` | on resume after a crash or a closed terminal (rule 6) |
| `blocked(budget)` | a delegated card hit the key's monthly budget or the session cap; never retried by itself |

**Rules of the driver.**
1. **Nothing runs until the person starts it.** A board begins `idle`. The person (or the approval of a plan) presses **▶ Esegui** (all, in rank order) or ▶ on one card; **only then** does `state = running`. After a plan: in **Plan mode** the model-written plan goes through `exit_plan`/`plan/review` exactly as today and approving it creates the cards (`idle`; one more tap on ▶, or «approva ed esegui» as one tap); in the other modes the first `board_plan {goal, cards[3..30]}` shows a **confirmation card** («N schede, modello X: avviare?») and does nothing until answered. Moving, editing, adding and reordering never start anything.
2. **One card at a time.** Exactly one *writing* card runs. Parallelism is **off**: only with the session's sub-agent switch on (`/subagents on`, per session, **default off**, **cap default 2**, configurable, visible in the board header) may up to `cap` cards run **in parallel, and only cards flagged `parallel_ok` (read-only analysis) or marked by the person**; writing cards stay serialised by a per-session write lock. Children are headless (§779.1): what needs approval becomes `blocked(approval)` with «Esegui in sessione», which turns the card into a shared-context card of the main session.
3. **Permissions = the session's mode.** Cards run under the session's current mode (Classic/Plan/Semi-auto/Full-auto, changed in the usual way), the same deny list, exfiltration guard, approval cards. A card can be tighter (`read-only`) never wider. Changing mode mid-run applies to the next tool call. The board has no permission of its own.
4. **Per card caps:** `max_steps` (default 40) and `wall_s` (default 20 min) counted without approval waits; the loop guard (§23/§155) per card; hitting a cap = `blocked(failed, «limite»)`. **No automatic retry** (setting `auto_retry` 0 or 1, default 0).
5. **Pause.** «Pausa» (soft): no new card starts; the current one finishes. «Pausa subito»: also interrupts the current turn at the next step boundary and puts the card back to `todo`. «Ferma la scheda»: aborts only the current card (`blocked(stopped)`); the board stays `running` and goes on to the next eligible card only if the person chose «Ferma e continua», else it pauses.
6. **Crash, restart, closed app.** The state is **written before it is acted on** (card `doing` + `attempts` in the session store / entry), so what the board shows is what happened. The server session keeps running when a phone app closes (the phone is a viewer). After a **runner restart or a closed terminal** the session comes back with the board `paused` and the `doing` card `blocked(interrupted)`; **nothing resumes by itself.** «Riprendi» re-runs that card once with the note of §427.2 («check what you already did before repeating any step»); interrupted twice = `failed` with the §427.2 wording and a push. A remote QuERI that goes offline shows the last snapshot with «offline» (§771).
7. **Cards added mid-run.** The **person** adds at any time (a card goes to `todo` at the end, or after a chosen card; priority is a drag or «Prima di…»). The **model** may `board_add` only cards that decompose the current work and only up to **+50 % of the board or 30 in all**; each is marked ✦ (source `agent`); beyond that a confirmation is asked. A card never runs before the cards ranked above it.
8. **Priority.** The driver always takes the lowest rank first, so «Prima di…» changes what runs next; a card already `doing` is not preempted.
9. **Verification.** A card with `verify` runs it through the **normal gate** (the project's own check, e.g. the oracle `check` of the runner, or a command classified like any other); the result goes to `test`. No verify = the model's `board_done` is the only signal and the card shows «non verificata».
10. **End.** All cards `done` → `state = done`, one summary message, the «Salva come…» button. **No automatic push, PR or merge**: those stay where they are (§97, approvals).

**Tools the model sees (names fixed in the PR, English prompts per the repo rule):** `board_plan`, `board_add`, `board_done`, `board_block`, `board_note`, `board_status` (read-only: the ledger). They are in the no-ask list like `todo` (they change nothing outside the session's own board) and are **not** available to children.

### 779.4 API and protocol (one shape on two transports)

**ERI Code (brain-assist, owner of the session; same `require_code` / `owned` checks as the other session routes):**

| Route | |
|---|---|
| `GET /v1/code/sessions/{sid}/board` | `Board` snapshot (`rev`) |
| `POST /v1/code/sessions/{sid}/board/ops {rev, ops[≤20]}` | the **closed op set**: `add {title, prompt, after?}` · `edit {card, title?, prompt?, priority?, verify?, limits?}` · `move {card, before\|after\|column}` · `deps {card, deps[]}` · `run {card?}` · `pause {now?}` · `resume` · `stop {card}` · `skip {card}` · `retry {card, note?}` · `approve {card}` · `delegate {card, to}` · `review_each {on}` · `subagents {on, cap}`. `409 board.stale` returns the snapshot. A running or done card's prompt cannot be edited (the edit applies to `todo` and `blocked`; for a running one the person uses the normal message with `steer`) |
| `POST /v1/code/sessions/{sid}/board/export {target: "task"\|"project", …}` | §779.7 |
| `GET …/events` (existing SSE) | gains `{"type":"board","rev",cards[],removed[],order?,state}` (the delta of §778.2: full changed cards, idempotent by `rev`), a snapshot on connect, and `card` on the existing `step`/`file_changed`/`check`/`pr_status` events so the log attaches to the card |

**QuERI → phone, over the §771 channel (no second one).** Two additions to §771, both **closed** like the rest of it:
- mirror event kind **`board`**, body = the same delta, derived from the board entries (so `seq`, resume from `Last-Event-ID` and redaction come with the mirror);
- machine message kind **`board {rev, ops[≤20]}`** with the **same op set** (no command, path or tool field). Free text in `title`/`prompt` has the **same power as the existing `prompt {text}`** (it is text the model will read, run under the session's mode and approvals), so it adds none; `delegate` obeys §779.6. Same nonce and `ecm1.` secret; **own rate bucket** (60/min) because a drag is many small ops; the audit stores kinds, ids and lengths only (`board.edit`, `board.run`…, never text). `approve`/`answer` of an approval request is still the §771 `answer`. Errors add `board.stale|board.bad_op|board.too_big`.
All of `remote/*`, `approvals.ts`, `cli_remote.py`, `cli_sync.py`, `CodeController` belong to the 771-phase-1 agent: the board code sits in **new files** (`remote/board.ts`, `board_remote.py`) and adds **one dispatch line** each after that merge.

### 779.5 Where the person sees it

| Place | What |
|---|---|
| ERI Code, web and apps (chat or work area) | a **«Bacheca»** tab next to the chat/Piano (component of §778.2: five columns on wide screens, a pager on a phone) and a one-line header chip `Bacheca 3/9 · ▶ scheda 4 · 6m` that opens it; the chat keeps streaming under it |
| QuERI terminal | a widget under the editor (`eri.board`, replaces `eri.todo`) and **`/board`**; the commands `/board add|edit N|move N before M|run|pause [now]|stop|skip N|retry N|delegate N <model>|export` work in every terminal; the interactive column view is used when the TUI offers a custom component (to verify against Pi, §779.9); otherwise `/board` prints the columns and takes the commands |
| Phone with a QuERI session | the QuERI viewer of §771 (an ERI Code chat screen) gets the same Bacheca tab, fed by the `board` events |

```
Bacheca · migrazione API v2        Esegui ▶   Pausa ‖   ⚙ review ogni scheda ▢   Sub-agenti: off
┌ Da fare (4) ───┐┌ In corso (1) ──┐┌ In verifica ──┐┌ Fatto (3) ────┐┌ Bloccato (1) ─────┐
│ 5 Aggiorna doc ││ 4 Handler /v2  ││               ││ 1 Schema   ✓  ││ 6 Deploy staging  │
│   ▲ ✦          ││   ▶ 6m  ✎ 3 f. ││               ││ 2 Modelli  ✓  ││   attesa approv.  │
│ 7 Test e2e     ││   ultimo: edit ││               ││ 3 Client   ✓  ││   [Approva][Salta]│
│   →modello API ││   routes.py    ││               ││   test ok     ││                   │
└────────────────┘└────────────────┘└───────────────┘└───────────────┘└───────────────────┘
 [+ scheda]   Ferma la scheda ■   Salva come… ▾
```
Card sheet (click): title, **prompt (editable)** while `todo`/`blocked`, priority («Prima di…»), dependencies, executor (here · another model on the server · API model), context shared/clean, verify, time, **last 5 steps**, **files touched**, linked **PR/commit**, **test outcome**, buttons **Approva · Riprova · Salta · Ferma · Delega**.
```
QuERI terminal (widget)                      /board
 ── bacheca ─ 3/9 ─ ▶ 4 Handler /v2 · 6m ──   Da fare   In corso   Verifica   Fatto   Bloccato
  ✓1 ✓2 ✓3 ▶4 ·5 ·7 ⛔6                        5,7       4 ▶6m                 1,2,3   6 (approv.)
```

### 779.6 Delegating a card that has not started

Allowed only on `todo` cards and only by the person (never by the model, never silently). Targets: **another model of the server** (the registry of `/v1/models/registry`), or a **BYOK API model** (Anthropic, OpenAI, Gemini, OpenRouter, Mistral) of the right scope. Delegation never changes the session's own model.
- **Preview before the first send** (per session and per provider, then remembered for that session; «sempre mostra» available): what leaves the machine — the card's prompt, the results of its dependencies, and the files the person ticks; an estimate of tokens and cost from the registry's prices; the key and its remaining monthly budget. A card whose context holds data read from the private Brain (the exfiltration guard is on) is **not** sent to a cloud model unless the clean packet is shown and confirmed.
- **Context:** `clean` by default for an API model (cheap, auditable, no history leaks) — a fresh child with the typed packet and **headless** (§779.3 rule 2); «in sessione (contesto completo)» is available with the cost and privacy warning, runs as a normal turn under `set_model` and keeps interactive approvals.
- **Scope of keys:** in a work space only the **space's** keys (§73.2); in a personal session only the person's. A model not in the session's egress claims (`ecs1`) cannot be used. Spend goes through `record_code_run`; at the key's or the session's cap the card becomes `blocked(budget)`.
- **Server models:** llama-swap's `everyday` group evicts the resident driver when another member loads (it is shared by everyone on the server). The picker therefore marks such models «scarica il modello attivo» and asks for one explicit confirmation; models that co-reside (embedders, OCR) are not offered as chat models.
- **QuERI:** delegation to a model uses the key store and `setModel` of the `/model` work and `roles.ts` (§670); **hard dependency: PR-B2 waits for the `/model` merge.** ERI Code uses `POST …/model` and the egress claims.

### 779.7 «Salva come…» (the only way a board outlives its session)

- **As tasks in ERI Task:** cards → tasks of the person's **personal** CalDAV list «Bacheca – <title>» (title; notes = prompt; done by column; priority mapped; a `blocked` card keeps the label `bloccata`). **Never from a work-space session into personal CalDAV, and never the reverse by default**: space separation as in §73.2 — a work-space session offers only «come schede del progetto».
- **As cards of a work project:** tickets in a work project the person is a member of (`tickets.write`): title, body = prompt, status by column (`done`→done category, `todo`→to do, `blocked`→to do + label), `code_session` link to the session, PRs/commits as links. One **`Idempotency-Key = <session>/<card>`** per ticket so pressing twice never duplicates.
- A **preview** lists what will be written and where (including that a personal session's text goes into a project others can read); secrets masks apply; no Brain memory, no journal entry is created. After export the board is untouched and still ephemeral.

### 779.8 Security, privacy, failure — the short list

1. Nothing starts without the person's ▶; no card starts from a drag; the model cannot delegate, cannot widen the mode, cannot edit a card that runs or is done.
2. The board adds **no capability**: every card turn passes the same gate, approvals, deny list, caps, loop guard, budgets as a normal turn; the remote ops are text and ids, like `prompt`.
3. State is written before acting; after any crash it comes back **paused**; nothing resumes by itself; a second interruption is reported, not retried.
4. Sub-agents **off by default**, per session, cap default 2 and shown; a card in a child can only do what the mode allows without asking.
5. Data leaves the machine only by delegation with a preview, or by export with a preview; redaction masks everywhere the board is mirrored; the mirror keeps the board as long as the session is mirrored, no longer.
6. Multi-user: a session belongs to its owner (§55.3); the board follows the session's visibility; work-space sessions use space keys and the project budget.

### 779.9 Plan in phases, PR grouping, estimates, order, conflicts

**Mapping assumed for `piano-fasi-queri-code-20261130.md`** (the file spells out only «E with B+C in PR 1» and «F3 with F+G in PR 3»; correct this one line if it is wrong): PR 1 = phases B+C+E (hooks, local-model fixes, sub-agents in the CLI); PR 3 = F+G (Code harness, PR/CI flow). The board PRs below are **separate** and are named PR-A, PR-B1, PR-B2.

| PR | Content | Days | Depends on |
|---|---|---|---|
| **PR-A** — project board + the shared component (§778) | migration `0022_ticket_board`, board/move routes, §85 change (person kept), `core:kanban` + `js/kanban` + goldens, Work «Bacheca», ERI Task «Progetti» | **11** | nothing in flight. Can start **now** |
| **PR-B1** — the session board engine | board model, state machine and goldens (Python + TS), QuERI tools + `/board` + widget (extends `todo`), runner driver over `plan_tasks` / own store, routes + `board` event, export, **acceptance run on 10 tasks, flag off** | **8** (model/goldens 1, QuERI 2.5, runner + brain-assist 3, export 0.5, acceptance and tests 1) | plan PR 1 merged (hooks/`index.ts` rebase); starts after `/model` is merged if it touches `index.ts`; **before** plan PR 3 touches `engine.py`, or rebase on it |
| **PR-B2** — session board in the apps, remote, delegation, sub-agents | Bacheca tab in ERI Code (web + Android/iOS from PR-A's component), QuERI viewer on the phone through §771 (`board` kind), delegation with preview and budgets, sub-agent switch and cap | **8** (UI 2.5, remote 1.5, delegation 2.5, sub-agents 1, tests/i18n 0.5) | PR-A (component), PR-B1, **§771 phase 1 merged**, **`/model` merged**, plan phase E (QuERI sub-agents) for the switch; the **Code** sub-agent part also needs F3 (`CODE_SUBAGENTS`) — if F3 is not merged yet, that part ships later as a small follow-up |
| Total | **three PRs** | **≈ 27 agent-days** (not calibrated; ≈ 14–16 calendar days with two agents: PR-A in parallel with PR-B1) | |

**Order against the plan:** PR-A now, in parallel with plan PR 1. PR-B1 right after plan PR 1 (and after `/model` if `index.ts` moved). PR 2 of the plan (advisor, notifications consumers) does not touch the board. PR-B2 after PR-A + PR-B1 + §771 phase 1 + `/model`; ideally also after plan PR 3. The recovery kit (§772 phases 0–1): the board is local to QuERI and needs no server, so it works in kit mode; no kit file is touched. **Notifications phase 2:** board pushes («scheda bloccata: serve approvazione») use their API after it merges; PR-B2 creates no category.

**Files in conflict (and the rule):**

| Area | Files | With whom | Rule |
|---|---|---|---|
| QuERI wiring | `eri-pi/core/src/index.ts` (one `installBoard` line), `worktools.ts` (`todo` becomes an alias), `commands.ts` (`/board`) | plan PR 1 (hooks), `/model` (`index.ts`) | one line in `index.ts`, rebase just before merge; new code in `eri-pi/core/src/board/*` |
| Remote | `remote/*`, `approvals.ts`, `cli_remote.py`, `cli_sync.py`, `CodeController` | §771 phase 1 | **do not touch before its merge**; board code in new files, one dispatch line each |
| Models | `provider.ts`, `roles.ts`, `store.ts`, `args.ts` | `/model` | not touched; delegation calls their API after merge |
| Runner | `engine.py` (`PI_TOOLS` + argv), `session_plan.py`, `sessions.py`, `api.py` | plan PR 3 (F, G) | PR-B1 adds the board tools to the allowlist and a mixin `session_board.py`; keep changes additive |
| Policy | `policy.py`, `policy.ts`, `golden.jsonl` | plan phase H | the `board_*` tools join the no-ask list: additive rows, golden first |
| Apps | `core/chatui`, `core/brainshell`, `core/tasks`, `settings.gradle.kts` | §771 (CodeController), notifications | PR-A adds a module and dependency lines only |
| Tickets | `mem0-api/tickets.py`, `ticketing/*`, `eri_work.py` | none in flight | PR-A alone |

### 779.10 Decisions for the owner (max 3)

1. **Boards on work projects only.** The project board is a view of the existing work tickets; ERI Task gets a «Progetti» section that opens it, **editable**, which lifts §79's «read-only» for projects (the list «assegnati a me» stays read-only). Personal ERI Task lists (CalDAV) stay plain lists, **without columns**. Alternative: also give a personal list a board with columns as tags — more work and a second model. Recommendation: **yes, work only.**
2. **Context of a card: shared by default, clean as an option.** Measured on the local model, clean micro-contexts lost to the plain loop (74 % against 90 %, 3.7× slower). The board is therefore a ledger and a control surface in the same live session; the claim that small cards make Qwen better is **not** made until the PR-B1 acceptance run says so. Recommendation: **shared by default; the model-written plan stays flag-off until the 10-task run is no worse than no board; the person-written board ships on.** Alternative: clean by default (the original idea) — the evidence is against it.
3. **What may leave the machine on delegation.** The first delegation to an API model per session and per provider **always shows a preview** (prompt, dependency results, ticked files, token/cost estimate, key budget) and is remembered for that session; a card with private-Brain data is never sent without the confirmed clean packet. Alternative: ask every time (safer, noisier) or never ask after the first use of a key (quicker, weaker). Recommendation: **preview once per session and provider.**

### 779.11 Tests and what is verified

Goldens (rank, state machine, reducer, ops) read by Python, Kotlin, JS and TS. Runner: driver (one at a time, deps, priority, pause soft/now, stop, cap, verify pass/fail, `tasks.md` projection both ways, restart ⇒ paused + interrupted, one re-run with the note), ops (stale, closed set, a running card's prompt refused), no capability change (a denied command inside a card still denied; mode change applies next call), export idempotency and space separation, delegation (preview required, scope of keys, budget ⇒ `blocked(budget)`, egress claims). QuERI: entry restore on `--resume`, `todo` alias, mirror `board` events with redaction and `seq` resume, `board` message kind and rate bucket, audit without text. Not verified here and listed in the PRs as manual: real model runs (the acceptance run), a real phone on the real channel, iOS, Tauri desktop, Pi's custom TUI component, and whether Pi's `appendEntry`-style custom entries exist (otherwise the tool-result details of `todo` are used, which is the verified mechanism).

### 779.12 Not done, on purpose

A model-written plan on by default; clean context by default; sub-agents on by default; running a card without the person's ▶; automatic retries; a persistent board outside the session; boards in ERI Chat (§109 untouched); any new transport, any new permission mode; cards that push, merge or deploy by themselves; a general scheduler.
