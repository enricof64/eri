# Reversible action log: an «annulla» for a local model

- Status: **proposal** (research only, no code, config or service changed, no write traffic sent); 2026-11-15
- Scope: `brain-assist` tools and device actions. Builds on the idempotency work (SPEC §218, branch
  `feat/idempotency-keys`, design in `2026-11-15-resilient-session-state.md` phase 1), which had **not landed**
  when this was written (no remote branch, no PR): everything below is phrased as an addition to its
  dispatcher declaration, not as a second store.
- Method: tools inventoried from `main` (`452e4d06`) by reading every `register(ServerTool(...))` site, the
  `CANONICAL` list, `agents/service.py:DEVICE_TOOLS` and the MCP/OpenAPI adapter. Numbers come from the
  recorded conversations in the running service, read-only, copied out and deleted (counts only).

## Riepilogo in italiano

L'idea ha senso ma il valore misurato è basso e concentrato in un posto inatteso. In 30 giorni le scritture con
effetto esterno sono state 42 in 13 turni su 6 giorni; **32 su 42 sono `home_control`** (luci, clima), 2 sono
`task_add`, 0 sono eventi di calendario. Gli strumenti dove l'annullamento è esatto e ovvio (task, calendario)
quasi non vengono usati, e quelli più rischiosi (calendario, upload, mail, ticket, terapia) **hanno già** una
bozza da confermare con un «sì» nel turno dopo. Non esiste uno strumento che metta tag a documenti Paperless né
che scriva note. Il caso reale è «spegni tutto» o «rimetti com'era»: lì il before-image è già in mano al
codice. Raccomandazione: log unico agganciato al dispatcher dell'idempotenza, esecutore deterministico, e solo
4 strumenti nella prima fase (`home_control`, `task_add`, `task_update`, `calendar_add`), circa 5 giorni;
il resto si decide dopo 4 settimane di contatori.

## 1. Verdict on the hypothesis

| Claim of the outside review | Verdict | Evidence |
|---|---|---|
| «A write tool can return its inverse and the orchestrator rolls back without the LLM» | **Right in shape, wrong place** | The model must never produce or see the inverse (it could be wrong, or injected through a tool result). The handler emits it on the existing per-call `report()` channel (`tools/__init__.py`, opened per call in `_exec_tool`), which is already invisible to the model. |
| «The model may misread a date across 5 created events» | **Already mitigated** | `calendar_add`/`calendar_move` build a draft and execute only on `confirm_id` in a LATER turn whose text is an explicit yes (`agenda._take`, `mail_rules.is_confirmation`). The same holds for `paperless_upload`, `nextcloud_upload`, `mail_send`, `camera_privacy`, `ticket_create/update/comment`, `terapia_pianifica`. A blunder over 5 events is fixed by a **batch draft**, not by an undo. |
| «Wrong tag on 3 Paperless documents» | **No such tool** | `paperless_upload` creates a document; no built-in tool edits tags of existing documents, and no tool writes Nextcloud notes (the notes API is app-only, with `if_match` and the Nextcloud trash). Only an MCP/OpenAPI server a person connects could, and its inverse is unknown. |
| «Writes are frequent enough to need it» | **Not shown** | Section 5: 1.4 write calls/day on average, 76 % are home control. |

What is genuinely **without a net** today is the set of *direct* writes (no draft): `task_add`, `task_update`,
`remember`, `journal_note`, `home_control`, `whatsapp_trust`, `timer`, `follow_up`, `save_skill`, plus MCP/OpenAPI
tools and the phone actions. The design targets those and nothing else.

In-house precedents to reuse rather than reinvent:

- `calls.py` `POST /v1/calls/{id}/undo`: per-item result `deleted` / `gone` / `failed`, HTTP 502
  `calls.undo_partial` when something failed, status `undone`. **This is the result contract of the executor.**
- The §74 trash (30 days, `trash.py`): chats and ticket comments are restorable, notes use the Nextcloud trash.
- Tasks backend: `if_match` on `update`/`delete` and `ConflictError(412, current)`: a ready guard against clobbering
  a concurrent edit. The task `uid` may be client-supplied, which makes a re-created task keep its identity.
- `terapia_annulla` (undo of a therapy plan) and the `timer`/`follow_up` `cancel` actions: inverses that exist.

## 2. Inventory

Classes: **E** exact (inverse restores the same state), **A** approximate (needs a before-image captured *before*
the change; something observable may differ), **N** none (a message left, a physical or external effect).
«Needs» = what the handler must capture. Service support is what the upstream documents; items marked (v) are
**to verify on the installed version before coding**.

### 2.1 Built-in server tools (about 86 registered; 35 can write)

| Tool | Effect | Class | Inverse | Needs / failure modes |
|---|---|---|---|---|
| `task_add` | creates a task (maybe a subtask, shared list, assigned) | **E** | `backend.delete(list_id, id, if_match)` | the created `id`/`uid`+etag (today only a text line is returned). In a shared list `shared.after_write` already notified other members: the undo is E for data, **A for what others saw**. Subtasks: delete children only if the log recorded them |
| `task_update` | done / due / title / priority / notes / assignee | **A** | `update` with the old fields | whole `Task` before (completing a recurring task advances `rrule`, `due`, `start`: restore all three). 3-way field check (§3.4). Completion notification in shared lists is not recalled |
| `calendar_add` | event in the person's CalDAV | **E** | `brain.calendar_delete(uid)` | uid of the created event (`calendar_create` returns the event dict and the handler drops it; that the dict carries the uid is (v)). Nextcloud keeps deleted calendar objects in a trash for a while (v) |
| `calendar_move` | edits an event; **recurring = whole series** | **A** | `calendar_update(uid, old fields)` | full event before; `calendar_update` has no `if_match` → read-compare-write (§3.4). Attendee notifications (if any) not recalled |
| `remember` | background `add_memory(infer=True)` | **A** | delete created memory ids | handler discards the response and runs in a background task: needs a code change to capture the returned events. **mem0 inference can ADD, UPDATE or DELETE other memories** in one call: the before-image must include the touched ones; the mem0 delete is hard (v), restore = re-add from before-image |
| `journal_note` | journal entry | **A** | delete entry | `journal_add` return value not kept; id needed |
| `home_control` | light/switch/climate/media service call | **A** (state) | service call back to the previous state | `ent` (previous state and attributes) is **already read before the call**, but from `_states()`, a cache with a **2 s TTL**: the dispatcher's `capture` must do its own fresh read, not trust the handler's. Physical time passed (heating ran) is not undone. Highest value (§5) |
| `camera_privacy` | privacy switches on/off, draft-confirmed | **A** | switch back | previous states are read back already; recording that happened in the meantime stays |
| `whatsapp_trust` | add/remove a trusted contact | **E** | the opposite action | previous membership |
| `timer` / `follow_up` | start a timer / schedule a check | **E** | their own `cancel` | the id they already return; `follow_up` may have fired |
| `save_skill` | saves/overwrites a procedure | **A** | restore previous text | previous text; the description already points to a UI undo |
| `artifact` / `mostra_ui` | versioned panel content / card | **E** (internal) | previous version | outside the scope: ERI-internal and already versioned |
| `convert_file` | produces a file | **E** | delete output | internal |
| `ticket_create` / `ticket_comment` | ticket / comment in a work space, draft-confirmed | **E** | §74 trash | id; trash is 30 days |
| `ticket_update` | status/fields, draft-confirmed | **A** | restore fields | ticket before; provider sync (`tickets/sync`) may have propagated outward |
| `terapia_pianifica` | check-ins + N events + a task, draft-confirmed | **E** | `terapia_annulla` | exists; log it as one composite action |
| `terapia_annulla` | cancels a plan | **A** | re-plan from the stored plan | the plan row |
| `paperless_upload` | new document (+ new tags created) | **A** | delete document, delete tags *created by this call* | document id, created tag ids; Paperless trash (v) |
| `nextcloud_upload` | new file, never overwrites | **A** | WebDAV delete → Nextcloud trash | path; folder created by the call is removed only if empty |
| `delegate_task`, `piano_lavoro`, `deep_research` | start a background job | **E** | cancel job | job id; side effects the job already produced are its own log rows |
| `mail_send` | **sends mail** | **N** | none | «Undo send» in mail clients is a delay queue, not a recall. Only a *send delay* (hold N seconds) could change this: out of scope |
| `leave_message` | notifies the owner (secretary) | **N** | none | a push was sent |
| `azione_server` | restart etc. on the host, approval from the phone | **N** | none | already gated by `approvals`; effects are in the host, not here |
| `code_task` | starts an ERI Code session, approval-gated | **N** | none | the session's git work has its own history |
| `browser_open/click/type/select/login/download` | acts on web sites | **N** | none | forms submitted, logins performed |
| read-only (≈ 51: `ask_brain`, `task_list`, `calendar_list`, `weather`, `web_search`, `read_url`, `github_*`, `mail_read/search/triage`, `camera_look`, `python`, `consult_agent`…) | none | – | – | `consult_agent` runs another agent's tools: log rows must carry the **inner** call, attributed to the outer turn |

Count of the 35: **E 14** (`task_add`, `calendar_add`, `ticket_create`, `ticket_comment`, `timer`, `follow_up`,
`whatsapp_trust`, `delegate_task`, `piano_lavoro`, `deep_research`, `convert_file`, `artifact`, `mostra_ui`,
`terapia_pianifica`), **A 11** (`task_update`, `calendar_move`, `remember`, `journal_note`, `home_control`,
`camera_privacy`, `save_skill`, `ticket_update`, `terapia_annulla`, `paperless_upload`, `nextcloud_upload`),
**N 10** (`mail_send`, `leave_message`, `azione_server`, `code_task`, 6 `browser_*`).

### 2.2 Phone actions (`DEVICE_TOOLS`, 19; run on the phone, result returns by `action_result`)

| Class | Actions | Notes |
|---|---|---|
| read (4) | `calendar_events`, `contacts_search`, `read_notifications`, `clipboard_read` | no log |
| **E** (3) | `set_timer`, `set_alarm`, `calendar_create` | undo needs the id the phone returns and **another phone round trip**: only while the app is connected; otherwise «can't now» |
| **A** (4) | `set_volume`, `flashlight`, `dnd`, `media_control` | previous value must be read on the phone first: today it is not |
| **N** (8) | `call`, `send_sms`, `reply_notification`, `tasker_run`, `take_photo`, `share_screen`, `open_app`, `navigate` | `call`/`send_sms`/`reply_notification` already have a confirm text (`_confirm_text`) |

### 2.3 MCP and OpenAPI tools (open set, per person)

Not knowable in advance. The adapter already derives `readOnlyHint` and `destructiveHint` (`mcp_client/registry.py`,
`openapi.py`: GET/HEAD = read, anything else = write, DELETE = destructive). Rule: **default class N**; a
read-only hint means no log; an *author-declared inverse* (an optional annotation `x-eri-undo`) is a possible later
extension, never inferred by the model. In the recorded traces 535 calls went to MCP/OpenAPI tools and about 154
carry a write-looking name (a rough name heuristic, an upper bound): media-library actions and server-ops commands.

### 2.4 Out of scope: writes the person makes by hand

Notes, the tasks UI, schedules, settings and chat prefs written from the apps or web are not model actions. They
have their own guards (`if_match`, trash, 30-day chat trash). The log must not record them.

## 3. Design

### 3.1 One declaration per tool, shared with idempotency

The idempotency work adds a central dispatcher with a per-tool declaration. Extend the **same declaration** (no
second registry):

```python
effect(tool="task_add",
       cls="E",                          # E | A | N | READ
       key=lambda ctx, args, call_id: f"{ctx.turn_id}:{call_id}",   # the idempotency key
       capture=task_before,              # async; runs BEFORE the call; returns the before-image or None
       inverse=task_inverse)             # pure function(result_ref, before) -> InverseSpec
```

- `capture` runs inside the dispatcher before the handler; for `home_control` it reuses the `ent` the handler reads.
- The handler reports identifiers on the `report()` channel (`report(ref={"task":{"list":..,"id":..,"uid":..,"etag":..}})`).
  **Nothing about the inverse is ever put in model-visible text.**
- The dispatcher writes, **in one SQLite transaction with the idempotency record**, the action row. A crash between
  effect and write is the same hole idempotency has: so the dispatcher first writes the row as `pending` (with the
  before-image), then `done`. A `pending` row found at startup becomes `unknown`: surfaced to the person as «may have
  happened», **never auto-undone**.
- Undo itself runs through the same dispatcher under key `undo:<action id>`, so a double tap or a retried request
  executes once and returns the stored result.

**Every execution path must go through the dispatcher.** Reading the code, tools run from five places, and
only the first is `_exec_tool`:

| Path | Goes through `_exec_tool`? | Action |
|---|---|---|
| Model tool call in a turn (native tools, `consult_agent` sub-turns via `orchestrator.start_turn`, pack tools via `use_tool`, which re-enters `_exec_tool` under the **inner** name) | yes | none; the log row carries the inner tool name, `consult_agent` rows are attributed to the outer turn |
| Prefetch and reruns (`pre*` calls, the phone-location rerun) | yes | prefetch is read-only; a rerun must reuse the original idempotency key, never create a second row |
| **Approved UI-card actions** (`card_actions.execute_approved`, `task_add`/`task_update`) | **yes since 2026-11-16**: `orchestrator._exec_tool` with call id `card-<approval id>` and idempotency scope `card:<approval id>` | undo hooks added to the dispatcher apply to the card writes too |
| Phone actions (`resume_turn` with the phone's result) | separate path: the result arrives by `action_result` | log in `resume_turn` using the pending call's key; before-image needs a phone read-back (§2.2) |
| MCP/OpenAPI tools | yes (`extra_tools`) | class N audit row, plus the approval row link |

A test enumerates the call sites of `.handler(` and fails on any not routed through the dispatcher.

### 3.2 Data model (`/data/action_log.sqlite`, same volume and permissions as the other stores)

```
action(
  id PK, person, scope,            -- person = acting user (caller.acting_user), scope = space id or ''
  conversation_id, turn_id, call_id, seq,   -- seq orders calls inside the turn (undo runs in reverse)
  idem_key UNIQUE,                 -- shared with the idempotency store
  tool, cls,                       -- E | A | N
  label,                           -- ≤120 chars, no bodies: «task "Latte" in list Casa»
  target JSON,                     -- ids only: {service, list, id, uid}
  before BLOB NULL,                -- before-image: only the fields the call can change
  after_stamp JSON NULL,           -- what WE wrote (etag/modified/field values) for the conflict check
  inverse JSON NULL,               -- {op, args} resolved at write time, validated against an allow-list of ops
  state,                           -- pending|done|undone|undo_failed|stale|unknown|expired
  undone_by NULL, undo_of NULL,    -- an undo is itself a row, with its own inverse (redo = undo of the undo)
  created, expires)
```

- **Retention.** `expires = created + 24 h` for rows with a before-image; the before-image is **nulled** at expiry
  (the sweeper), the thin row (tool, label, ids, state) is kept 30 days as the audit trail, then deleted. A task or
  event is never worth restoring after a day: later the person uses the service's own trash.
- **Privacy.** The before-image holds personal data (task text, event title, memory text). Keep it minimal (changed
  fields only, truncated at 2 KB), never log it (`toollog` summarises args and never copies bodies: the new `UNDO`
  line follows the same rule), store it in the same volume as `history.sqlite` (the history is not encrypted either:
  encryption at the application level adds little against someone with the volume, but protects copies), so:
  encrypt the `before` column with a key derived (HKDF) from a server secret (that a suitable existing secret can be reused is (v), else a new one in the secrets store), **exclude the file from
  any long-term backup set**, list it in the privacy guard, and let only the owning `person` (and the owner, for the
  audit rows without before-image) read it through the API. Memory text of one person is never visible to another.
- **Composition.** *Idempotency*: same key and same dispatcher (above). *`toollog`*: stays the one-line-per-call
  trace; add `effect=E|A|N` and `action=<id>` to the entry so the history `meta.tools` can show which calls were
  undoable. *Approvals*: a gated tool (`azione_server`, `code_task`, UI-card actions) is class N and logged only
  as an audit row linking to `approval_id`; an approved execution that is later undone needs no second approval
  (the person pressing Undo is the authorisation; see §4). *History/«meta»*: the assistant message of the turn gets
  `meta.undo = {id, items:[{label, cls}], irreversible:[...], expires}` (the same place `meta.ask`, `meta.timers`
  live), so a reopened chat still shows the card; after the undo the meta is updated to `undone`.

### 3.3 Semantics

- **Unit.** The default unit is the **turn**: «annulla» reverses the undoable actions of the *last turn that had
  effects*, in reverse order (LIFO). A list of items (each with its own checkbox) lets the person undo only one
  («annulla solo la terza luce»). A selected older turn is possible from the card of that turn within 24 h; there
  is no global «last N actions» (it invites undoing something the person no longer remembers).
- **Partial undo.** Items succeed independently; the answer uses the `calls.undo` contract: per item `undone` /
  `gone` / `changed` / `failed`; the turn is `undone` only if all are, else `undo_failed` listing what remains.
- **Irreversible actions are said out loud.** If the turn had class N items the reply names them first and
  undoes the rest: «Ho annullato le 3 luci e il task. **Non posso annullare** l'invio della mail a … né il messaggio
  WhatsApp.» A turn with only N items answers «Non c'è niente che io possa annullare: la mail è già partita.»
- **Redo / undo of an undo.** Structural, not a feature: an undo row has its own `inverse`. Offer **«Ripristina»**
  for 10 minutes on the undo's result, only for E and A rows with a before-image. A deleted task is re-created with
  its original `uid`. No redo of redos.
- **The model must know.** After an undo, a short note is appended to the session (the same path as `sess.inbox`
  and the history «note») so the next turn does not believe the task still exists: «[ERI] undone by the person:
  task "Latte" removed.» Without it the local model contradicts the screen.

### 3.4 Not clobbering what changed since

Per class:

- **E, delete a created thing**: delete only if the object still has the **etag/version we recorded** (`if_match`
  for tasks; for CalDAV compare `modified`/etag read just before). Different → state `stale`, ask: «L'hai modificato
  dopo: lo elimino lo stesso?» (one card, one tap). A completed or edited task is *someone's work*.
- **A, restore old values**: a **3-way field check** per field: restore the old value only if the field's current
  value equals what we wrote; otherwise leave it and report `changed`. This restores a wrong date and keeps a title
  the person fixed by hand.
- **Home control**: if the entity's state is no longer the one we set (someone used the switch), do nothing and say
  so. Never «turn it off» blindly: «annulla» of «accendi la luce» on a light someone just turned off would turn it
  on again.
- A missing before-image on an A row = **cannot undo**, never guess.

### 3.5 Voice and chat UX

Collision: «annulla» is already the reject word of pending confirm cards (`mail_rules.NEGATION`, SPEC §13.2: the
card's «No» is sent as «no, annulla»), and «annulla la riunione» means *cancel the meeting* (a calendar write).
Rules, in this order, applied **before** the model, in the same place the confirmation check lives:

1. **A draft/confirm is pending** → «annulla» rejects the draft (today's behaviour). Never undoes.
2. The whole utterance is a **short bare command**: `^(annulla|annulla tutto|annulla quello che hai fatto|undo|rimetti com'era)\W*$`,
   ≤ 40 characters, no object → deterministic undo of the last effectful turn **if it is ≤ 30 min old and in the
   same conversation**. Reply by voice and text with the *list of what is being reversed*, executed immediately
   for E/A without conflict (no extra «sei sicuro?»: the person just asked; friction here is the failure mode).
3. «annulla <something>» or any longer sentence → **normal model turn** (the model sees the calendar tools). The
   model has no undo tool: it may *suggest* «vuoi che annulli le ultime azioni?», and that is just a card.
4. Conflicts (`changed`/`stale`) and anything involving N items always show a card and wait for a tap; voice reads
   the summary and asks «annullo?», answered by the normal confirm lock.
5. No effectful turn within the window → «Non ho niente da annullare di recente.»

Chat card (web, Android, iOS share one payload, `done.undo` + `meta.undo`): after a turn with undoable actions, a
quiet row «Fatto · Annulla» (not a modal). Tapping calls `POST /v1/undo/{action or turn id}` with the person's own
token, **not a chat turn and not an LLM call**; the card then shows per-item results, the irreversible ones, and
the «Ripristina» button. In WhatsApp/Matrix/voice-only channels there is no button: only rule 2. The existing
`confirm` field (§13.2) is for *before*; `undo` is for *after*: do not merge them, otherwise a «sì» could be read
as an undo.

Notifications: no push for an undo the person just asked; a push only when it ran in the background
(retry after the service came back).

### 3.6 The executor

A small module `undo.py`, **no LLM import** (a unit test greps for it), exposing `plan(turn)` (what would be
reversed, for the card) and `run(ids)`. It only accepts ops from an allow-list (`task.delete`, `task.update`,
`calendar.delete`, `calendar.update`, `home.service`, `whatsapp_trust.set`, `timer.cancel`, `follow_up.cancel`,
`memory.delete`, `memory.restore`…), each a thin call on the **same client the tool uses** (so credentials, space
rules and `acting_user` are reapplied at undo time, not replayed from a stored token).

## 4. Safety

- **Authorization.** The caller must be the row's `person` (or the owner for owner-visible rows); the principal is
  rebuilt at undo time like `approvals.execute_approved` does (a work space's only while the person still belongs).
  A couple group token acts as the person who spoke (`caller.acting_user`).
- **Limits.** Max 10 undos/person/hour, one in flight per turn, a window of 24 h, ≤ 30 items per turn (a larger turn
  is logged as a single *summary row without inverse*: «too large to undo»).
- **Never cascade.** The executor deletes **exact ids from the row**, never by search or by title; subtasks,
  attachments, list contents are touched only if they have their own row. A row whose target list was deleted is `gone`.
- **Service down / incomplete log.** Network error or 5xx: report «Non riesco a raggiungere il calendario, riprovo»
  and **retry up to 3 times in 10 minutes only for E rows**; after that state `undo_failed` with a manual «Riprova».
  No hours-later silent retries (a surprise deletion is worse than a visible failure). A turn with some rows
  missing (pre-feature, `unknown`, crash) is shown as «annullo X di Y».
- **Audit.** Every state change appends a thin audit row (who, when, result code) kept 30 days, plus a log line
  `UNDO action=… tool=… result=…` with no content. Undo failures feed the same counter family as tool errors.
- **Prompt injection.** The inverse never comes from text the model or a tool result wrote; an injected
  «annulla» inside a mail body cannot fire (rule 2 only reads the *person's* utterance, and the button needs a
  token).

### Decision rule: do-then-undo or preview-then-confirm

Score each tool call by **reversibility** (E, A, N) and **blast radius** (items × who else sees it × cost of a
wrong guess).

Blast radius is rated by **consequence, not by item count**: who else is affected, what it costs, how visible the
mistake is. Ten lights are ten cheap, instantly visible, self-correcting changes; three calendar events are three
invitations to a wrong date that nobody notices for a week.

| | low consequence (private, cheap, visible at once) | high consequence (others notified, costly, silent, outward-facing) |
|---|---|---|
| **E** | do, offer Undo | **batch preview** (one draft listing all items, one «sì») |
| **A** | do, offer Undo (before-image cheap, no conflict risk) | **preview** |
| **N** | **always confirm first** (already so for mail, calls, SMS) | confirm, and say it cannot be undone |

Application: lights, switches and media (any number of devices: 4 of the 7 multi-write turns in §5 are scenes of
4–10 devices, and a confirm there would tax the dominant, harmless pattern) stay do-then-undo, **one Undo for the
whole scene**; `climate` (energy cost, and the person is away) and anything with a safety flavour stay do-then-undo
only for small changes and get a preview for a large one; `task_*` stay do-then-undo, except a task in a **shared
list** (others notified) which gets a preview; `calendar_add` of 3+ events becomes a *batch draft* (the
5-wrong-dates case); `whatsapp_trust`, `remember`, `journal_note` stay direct; every N tool keeps or gains a
confirm. «Ask first» is the default for the dangerous corner, undo the comfort for the cheap one.

## 5. What the traces say (honest measurement)

Source: the recorded conversations (1,622 messages, 211 conversations; per-turn tool names are stored in
`meta.tools` only since June, in practice since October). Container logs reset at every redeploy, so the
`TOOL turn=` log lines are **not** usable; the feedback table has **0** rows; eval turns record nothing; voice/API
paths may not be recorded. So these are **lower bounds on volume** and say nothing about WhatsApp-only use.

Definition: «write» = the external-effect built-ins of §2.1 (pack tools called through `use_tool` are counted under their inner name, as `meta.tools` records them) (`artifact`/`mostra_ui`, which are
ERI-internal and versioned, counted apart: 84 `artifact` calls all-time).

| Measure (last 30 days) | Value |
|---|---|
| User messages / assistant turns that used ≥ 1 tool | 327 / 124 |
| Turns with ≥ 1 write / write calls | **13 / 42**, on **6 distinct days** (≈ 1.4 calls/day averaged over 30 days) |
| By tool | `home_control` 32 (76 %), `camera_privacy` 5, `whatsapp_trust` 2, `task_add` 2, `mail_send` 1 |
| Calendar writes, `task_update`, `remember`, `journal_note`, uploads, tickets | **0** |
| Turns with ≥ 2 writes | 7 of 13: four are `home_control` bursts of 4/7/8/10 devices, two are `camera_privacy` ×2, one is `whatsapp_trust`×2 + `mail_send` |
| Tools whose undo is exact and simple (tasks, calendar) | **2 calls** in 30 days |
| MCP/OpenAPI calls all-time / write-looking (name heuristic) | 535 / ≈ 154 (media-library, server-ops) |
| **Approval-gated executions** (`ops_approvals`, by `kind`, 30 days) | `code` 110 executed (101 per-tool, 4 direct, 5 full-auto: ERI Code session operations), `mcp` **11 executed**, 26 expired and 1 failed, `code_project` 1 |

The approvals line is the largest write number in the service and is **deliberately out of the 42**: the `code`
rows are ERI Code operations inside a project (files, git, shell) that have their own history and diff; they are
class N for this log, audit link only. The 11 executed MCP writes are the same N class (approval already gates them).
The 26 expired ones show the gate works: the person simply did not approve.

Corrections: across **all** recorded history, 20 write turns, **0** followed within 30 minutes by a user message
that looks like a correction (`annulla`, `no`, `rimetti`, `non volevo`…). With 0 events in 20 trials the 95 % upper
bound on the correction rate is about **15 %** (rule of three: 3/20); the data cannot tell «never» from «one in
seven». Conclusion: the value of the feature is **not established**; what the data does establish is that the
exact-undo tools are almost unused and the dominant write is a home-state change. That is why the first
phase starts with `home_control` and adds a **measurement** before building more.

## 6. Plan

| Phase | Content | Effort |
|---|---|---|
| **P0** (after the idempotency dispatcher lands) | Add the `effect` declaration (class only, no inverse) to every write tool; write `effect`/`action` into `toollog` and `meta.tools`; counters: `writes_total{tool,cls}`, turns with ≥ 2 writes, and **corrective follow-up within 2 min of a write** (the «annulla/no/rimetti» proxy) per tool. Run 4 weeks. | 1 day |
| **P1** | `action_log.sqlite`, `undo.py` executor, `POST /v1/undo`, result contract of `calls.undo`, tests; route `card_actions` through the dispatcher; tools: `home_control` (one Undo per scene), `task_add`, `task_update`, `calendar_add`; chat card on web + Android/iOS (shared KMP payload), rule 2 text path, session note after undo. | 5 days (3 core + 2 apps) |
| **P2** (only if P0 shows ≥ 1 correction/week or P1 gets used) | `calendar_move` (read-compare-write), `remember`/`journal_note` (needs return ids from mem0-api, a change in the other service, +1 day), `whatsapp_trust`, `timer`, `follow_up`, `ticket_*`; voice confirm flow; batch drafts for ≥ 5 items. | 4–5 days |
| **P3** (optional) | Phone actions with a read-back (`set_volume`, `dnd`, `flashlight`), `x-eri-undo` annotation for MCP tools. | 3 days |

**Recommended commitment: P0 + P1 = 6 days**; P2 and P3 only on the P0 numbers.

Tests: executor has no LLM import; undo twice = one effect (idempotent key `undo:`); conflict matrix (changed
task, deleted list, edited event); crash between effect and row (`unknown`, never undone); expiry nulls the
before-image; the voice rule table (pending draft, bare «annulla», «annulla la riunione», empty window); another
person's row is refused; the privacy guard lists the file.

Risks: a before-image not captured **before** the change (the one bug that silently makes undo wrong; the
dispatcher must capture, not the handler); mem0 `infer` side effects (approximate only); undo notifications to
shared-list members (not recalled); users trusting «annulla» for mail (so say the N class every time).

**Not worth doing:** a generic undo for MCP/OpenAPI tools (no inverse is knowable); undo of sent mail, SMS, WhatsApp,
calls (no recall exists; a send-delay queue is a different product decision); an LLM that «undoes by reasoning»;
cross-day undo (use the services' own trash); redo beyond one level; recording the person's manual edits; building
Paperless tag undo before a tag-editing tool exists (when it does, give it a before-image from day one).

## 7. Prior art (from background knowledge, not re-fetched in this session)

- **Saga / compensating transactions** (Garcia-Molina and Salem, 1987; the cloud-architecture «compensating
  transaction» pattern): each step has a compensation, compensations must be idempotent and can fail, and some
  steps are *pivot* actions with none. That is exactly E/A/N, and the reason for `pending → unknown` instead of a guess.
- **Coding agents with checkpoints/rewind** restore **file edits** made through their own edit tools but not side
  effects of shell commands: the same line drawn here between an exact inverse and everything else.
- **Mail «Undo send»** is a delayed send, not a recall: why `mail_send` stays N.

## 8. P0 status and what to measure (2026-11-16)

P0 is implemented (SPEC §235, `brain-assist/assist/undo_log.py`), **default OFF**: set `UNDO_LOG=1` and restart brain-assist.
What changed against §3 and §6 of this doc, on purpose: the table lives in `undo_log.REVERSIBILITY` (a central dict, like
`idempotency.DEVICE`) instead of a field on each tool; the classes are named reversible / compensable / irreversible /
unknown (E / A / N / unknown); nothing is captured or undone, so there is no before-image and no `pending` row; a row is
the thin audit row only (tool, person, space, key hash, time, class, status, inverse name and id arguments, 30 days).
`browser_open/download` are not logged (navigation), MCP tools are `unknown` rather than N. Known gaps: `card_actions`
bypasses the dispatcher, phone actions are classified but not recorded.

**Read it after a week:** `python -m assist.undo_log 7` in the container, or `GET /v1/app/undo-log/stats?days=7` as the owner.
What P0 data answers: effectful calls per tool, the share of each class, the `unknown` count (each is a tool to
classify: it should go to zero), `refused`/`failed` per tool (a high rate means the model calls the tool wrongly,
not that undo is missing). What it does **not** answer: the **correction rate** (the «annulla/no/rimetti within 2
minutes» counter of the original P0 is not built; it is what gates P2 in section 6). Bias: phone actions (SMS, calls)
and `card_actions` writes are not recorded, so the irreversible share is a lower bound and the `task_*` reversible
share is undercounted. How to decide: apply this doc's own rules, the class x consequence table of section 4 for
do-then-undo versus preview, and the P2 gate of section 6. A *proposal*, not part of the doc's plan: if reversible +
compensable are a minority of effectful calls, or the volume stays near the 1.4 calls/day of the 30-day sample, put
the effort into preview-then-confirm rather than P1.
