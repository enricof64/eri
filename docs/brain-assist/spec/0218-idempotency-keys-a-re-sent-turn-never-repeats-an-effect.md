## 218. Idempotency keys: a re-sent turn never repeats an effect (2026-11-15, branch `feat/idempotency-keys`)

Phase 1 of `docs/design/2026-11-15-resilient-session-state.md` (finding 3.3). Checked on the code: after a restart the client re-sends
the turn with the same `turn_id`; `turns.seen()` returns `None` for a turn that failed or was cut (so it runs again), and
`TurnState.executed` is in RAM and gone, so a server tool that already wrote outside ERI could write again, and so could a phone action.
This section is the mechanism; the code is `assist/idempotency.py` and the dispatcher `orchestrator._exec_tool` (one place, not per tool).

### 218.1 Inventory (87 server tools, 20 phone actions, plus MCP/OpenAPI tools)

Declared per tool: `ServerTool(idempotency="key"|"natural"|"none")`. The explicit list is `brain-assist/tests/test_idempotency_declarations.py`
(CI fails on a tool that is registered but undeclared or missing from the list).

| Class | Count | Tools |
|---|---|---|
| **key** (effect outside ERI, harmful twice) | 20 | `mail_send` (only the call that is not a `confirm_id` follow-up; refusals returned as text are released), `calendar_add`, `task_add`, `remember`, `journal_note`, `paperless_upload`, `nextcloud_upload`, `timer` (`start`), `follow_up`, `delegate_task`, `piano_lavoro`, `deep_research`, `code_task` and `azione_server` (they create a phone approval: a second request would ask the owner twice), `leave_message`, `terapia_pianifica`, `ticket_create`, `ticket_comment`, `save_skill`, `home_control` (`toggle` only) |
| **natural** (read-only, or the same state when repeated) | 62 | every search/read/list tool (`ask_brain`, `web_search`, `read_url`, `mail_search/read/triage/accounts`, `calendar_list/free`, `task_list`, `home_state`, `weather`, `location`, `github_*`, `ticket_get/list`, `cerca_wiki`, `percorso`...), plus `task_update`, `calendar_move`, `ticket_update`, `terapia_annulla`, `camera_privacy`, `whatsapp_trust`, `artifact`, `convert_file`, `consult_agent`, `ask_user`, `mostra_ui`. `calendar_add/move`, `ticket_*`, the uploads and `camera_privacy` also need a single-use `confirm_id` draft, which is a second lock |
| **none** (another mechanism owns it) | 5 | `browser_click/type/select/login` (a page is a state machine ERI drives; consequential steps are phone approvals, §157), `use_tool` (a wrapper: the inner tool is dispatched under its own name and classified there) |
| MCP / OpenAPI tools | dynamic | `natural` if the server says `readOnlyHint` (and the risk is read) or `idempotentHint`, else `key` (a write that creates an approval must create it once) |
| Phone actions (`idempotency.DEVICE`) | 20 | **key**: `call`, `send_sms`, `reply_notification`, `calendar_create`, `set_alarm`, `set_timer`, `tasker_run`, `media_control` (`toggle`/`next`/`previous` only). **natural**: `read_notifications`, `calendar_events`, `contacts_search`, `clipboard_read`, `current_location`, `take_photo`, `share_screen`, `open_app`, `navigate`, `set_volume`, `flashlight`, `dnd`. A phone tool not in the table is guarded unless the phone declares it `low` risk |

Memory, journal and task writes are inside the ERI stack, not «outside ERI», but a duplicate is noise the person has to clean, so they are `key` too. Web fetches are read-only.
`consult_agent` is `natural` because the consulted agent's own tools go through the same dispatcher and are classified there.

### 218.2 The key

`key = HMAC-SHA256(install secret, person | work space | scope | tool | canonical identifying arguments)`.

- **Not the model's tool-call id**: after a restart the turn is generated again and the ids are new (the phone's `srv_` ids are random too).
- **scope**, in this order: (1) `channel["idem_scope"]` when the caller knows what a re-run shares: a long job's step (`job:<id>:<step>`, so the step `longjob`
  re-runs after a restart finds its keys) and a consulted agent (`<parent scope>:c<n>:<agent>`, so a re-sent parent turn that consults again finds them);
  (2) a client's `turn_id` joined to a hash of the message text (`<turn_id>:<texthash>`): unique per message and identical on a re-send, and not every client's id is
  globally unique (the voice session's is a counter plus a clock fragment), so an id reused for another text is another message, and so is an edited resend;
  (3) none (REST, WhatsApp, the OpenAI-compatible API, a consult under an unstable parent): a hash of the normalised text, the channel (`channel`, `chat`, `sender`,
  `room`, `message_id`) and a time bucket (`IDEMPOTENCY_BUCKET_S`, default 120 s). A call is looked up in its bucket and in the previous one, so the protection spans 2 to 4 minutes
  whatever the phase of the clock; two chats that say the same words are two messages. The conversation is deliberately NOT in the key: the first message of a conversation
  is re-sent before its id is known and lands in a new conversation, which is the very case to catch. Card actions (`card_actions.execute_approved`) run through the same dispatcher `_exec_tool` (2026-11-16; before, `handler(...)` was called directly and skipped the key, the log line and any dispatcher hook): scope `card:<approval id>`, so a second run of the same approval is answered «already ran» (reported as done, not failed); `task_add` is `key`, `task_update` `natural`. `tests/test_card_actions_dispatcher.py` fails if any code outside the dispatcher calls `.handler(...)`.
- **canonical arguments**: only `idem_fields` when the tool names them (`mail_send`: account, to, subject, reply_to_id; not the body the model
  rewords), else all; strings trimmed, whitespace-collapsed and case-folded, empty values dropped, keys sorted.
- A deliberate second identical call in the SAME turn is therefore answered «already ran» (parallel duplicates collapse to one); the person
  who really wants it again sends a new message, which is a new key. A model that rewords the identifying arguments of a re-sent call makes
  a different call: not covered, on purpose.

### 218.3 The store and the semantics

`/data/idempotency.sqlite` (`IDEMPOTENCY_STORE`; WAL, 0600 with the other stores, versioned migrations in `PRAGMA user_version`). Table `idem_keys`:
`key_hash` (PK), `tool`, `status` (`running|done|failed|unknown`), `boot_id`, `attempts`, `created`, `finished`, `expires`, `err_code`, and a nullable
`inverse` reserved for a future undo log (unused, nothing reads it). **No argument, result, name or address is stored**; the replay text is fixed-form.
Retention `IDEMPOTENCY_TTL_H` hours (default 24), purged on claim at most every 10 minutes (no worker). `IDEMPOTENCY=0` switches it off.

| Situation | What happens |
|---|---|
| first call | claim (`BEGIN IMMEDIATE`, committed BEFORE the handler), run, then `done` |
| repeat, `done` | NOT run; the tool result says «this same call already ran (N min ago) and finished without error; NOT repeated; tell the person it was already handled» (it does not say «sent»: an approval requester only asked); the step is ok and `executed` is set |
| repeat, `running` in this process | waits up to `IDEMPOTENCY_WAIT_S` (5 s), then «already running, do not call it again» |
| repeat, `failed` | runs again (attempts + 1): a call that raised an `ApiError` below 500, or that came back as a plain-text refusal (`idempotency.refused()`: «NOT created», «Missing…», «Nothing was started»…, or the tool's own `idem_ok`), never took effect. A wrong guess goes either way: a missed refusal gives a false «already ran»; a success text that looked like a refusal would allow one retry, so the phrases only count in a short result (220 chars) and the real success text of the keyed tools whose handler was read (`code_task`, `azione_server`, `piano_lavoro`, `timer`, `follow_up`, `leave_message`, `home_control`, `remember`, `journal_note`, `mail_send`, `calendar_add`) is pinned in a test; the others (`delegate_task`, `deep_research`, `task_add`, `save_skill`, uploads, `ticket_*`, `terapia_pianifica`) were not |
| repeat, `unknown` | NOT run, ever (until the retention ends): «outcome unknown, may or may not have gone through, check; only a new message of the person tries again» |
| a draft (the handler set the confirmation card, and the card names THIS tool: `ctx.confirm` is shared by the calls of a step), `WaitingForPhone` | the claim is dropped: it was not an effect |

### 218.4 Crash safety, decided explicitly

The claim is committed before the effect and settled after. If the process dies in between, the row stays `running` with the dead process's `boot_id`:
at the next sight it becomes **`unknown`** (also a leaked claim older than the tool timeout + 30 s). A timeout, a non-`ApiError` exception, an `ApiError` of 500+
and a soft error reported by the tool (`report(err=...)`) whose text does not read as a refusal (e.g. «mail sent but not copied to Sent», `mail_send`'s «Sending NOT confirmed… may have gone out») are `unknown` too; a soft error that reads as a refusal («… is not linked») did nothing and is `failed`. **«Never twice» wins over «at least once»** for
every irreversible effect: the model and the person are told plainly that it may have gone through and to check (the Sent folder, the calendar); a new message
retries. The cost is a possibly missed effect that the person is told about, never a silent duplicate. Not done: a visible mark in the app beyond the tool result and the
step (`idempotency: replay|unknown|in_progress` on the step entry and the tool log).

### 218.5 Phone actions

`_device_guard` runs when the model's phone call is about to be sent: it claims `device:<name>` with the same key material (recipient fields for `call`/`send_sms`,
title+start for `calendar_create`...). A new key is sent with an **additive `idempotency_key` field** on the `device_action` message (and stored on the awaiting action);
`resume_turn` settles it from the phone's `action_result`: `ok` = `done`, a failure the phone reports = `failed` (may be asked again). A key already `done`, `unknown`
(the server restarted while the action was out and the answer never arrived) or running is answered to the model, **never sent to the phone again**; `unknown` for
`call`/`send_sms`/`reply_notification`/`tasker_run` means the model says it cannot tell and asks the person. A phone that never answers leaves the claim `running`; it
becomes `unknown` after 15 minutes. Server-asked phone actions (`srv_…`, the `timer` tool's `set_timer`, the position request) are covered by their parent tool's key.

### 218.6 Not done / not verified

- **The apps do not use `idempotency_key` yet** (additive field; Kotlin untouched): a phone could dedupe a retried `device_action` on it. Whether the app resends an `action_result` after reconnecting to a new container is still untested (design finding 3.2).
- No chaos test with a real `kill -9`; the restart is simulated (new session, new `boot_id`, same `turn_id`). The store is exercised against a real SQLite file with threads for the concurrent claim.
- Unattended runs (background jobs, schedules) use read-only tools; if one ever calls a `key` tool it falls back to the time-bucket scope, which does not survive a long outage. A long job's step and a consulted agent do carry a stable scope (218.2), but `bgtasks` background consults (`background=true`) and a retry of a failed long-job step are not re-checked beyond that.
- The plain-text refusal check is a conservative heuristic plus `mail_send`'s own positive check (`Sent from…`); a new `key` tool whose refusals do not look like the patterns in `idempotency.refused()` must set `idem_ok`. The `ServerTool` handlers' refusals were NOT all audited one by one (20 tools): the unit test pins the patterns, not each handler.
- No «undo»: `inverse` is only reserved in the schema.

### 218.7 For Phase 2 (suspended turns)

A persisted suspended turn must also persist `TurnState.device_keys` and each `awaiting[*].idem_key`, and rebuild `ctx.idem_scope` on resume
(`<turn_id>:<texthash>`, see `orchestrator._idem_scope`); otherwise the resumed turn never settles its claims and they fall to `unknown` after 15 minutes.

