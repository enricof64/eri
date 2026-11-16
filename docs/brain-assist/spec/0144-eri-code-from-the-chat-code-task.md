## 144. ERI Code from the chat: `code_task` (branch `feat/chat-code-task`)

From ERI Chat the person says «aggiorna il progetto Atlas in locale» or «sistema il bug X nel progetto Y» and the chat starts
an ERI Code session on that project, after the person's approval on the phone, and gets the result back in the same
conversation, like a subagent. Nothing new decides who may do what: the session is opened by the ERI Code routes
(§25, §55), the approval is an ordinary phone approval (§26), the task is a background-task row (§16, `bgtasks`).

**The tool.** `code_task(project, task, mode?)` (`assist/tools/code_task.py`). Offered last (after
`code_architecture`, so every other prefix of the tool block is unchanged), to the chat clients only (they show the
card), without a closed channel profile, to whoever passes `require_code` here: the ERI Code owner in a personal
chat, the code permission in a work chat. In `SPACE_TOOLS`. `CODE_TASKS_MAX=0` turns it off.

1. **Resolution.** The project is matched by name or slug (case, accents and punctuation ignored; an exact match wins
   over «contains») in the person's ONE list (ADR 0008): in a work chat the projects of that space where they may use
   ERI Code (`work.projects`); in a personal chat every space's (`project_catalog`), the space being the project's
   (§128). No match: the tool lists the projects with a codebase and tells the model to ask with `ask_user`; several:
   the same with the candidates (space named when there are two or more). A project must have a checkout: a work
   project the ticket flow's own (`eri_work.checkout`, extracted from §85: the PRIMARY repo in a local folder, else a
   clone through a connection of the space); a personal project the owner's local folder holding it
   (`work.matches`). Otherwise nothing starts and the reason is said.
2. **Approval first.** A `bg_tasks` row (origin `code_task`, status `waiting`, the conversation, the person and the
   space as for every background task) and an approval of kind `code_task`: «Avviare ERI Code su <progetto>?», body
   «Compito: … · Modalità: …», parameters progetto / compito / modalità. The turn answers at once and carries the
   card (step `code_task`, `state: approval`, `live: true`). No session exists before «Approva». A denial, an expiry
   or a withdrawal (`approvals.register_outcome_handler`, new: called once per settled request) closes the row
   (`failed`, `error` denied | expired | cancelled) with «ERI Code non avviato su <progetto>: …» in the chat;
   `code_task` is in `NO_RESUME_KINDS` (no automatic chat turn: the task writes its own notes).
3. **Start.** On approval the executor rebuilds the person as they are NOW (`current_scope`: membership, code
   permission), checks the checkout again and calls `routes.create` with: the checkout, the project (work), the mode
   (`semi_auto` by default, `CODE_TASK_DEFAULT_MODE` may say `classic` or `plan`; Semi-auto is confirmed by the
   approval, Plan carries the `openspec_init` consent; Full-auto is not offered), the person's default model and
   reasoning (none sent), the task as first message, and `host_off: true` (new `CreateIn` field, code-runner
   `meta.host_off`): the session starts WITHOUT the host tools, which only its own host-access request and phone
   approval turn on (§27.9; in a work space only for whom §143 allows). The row becomes `running` with `ref` = the session id;
   «Sessione ERI Code avviata su <progetto>» is posted in the chat with the card (`state: running`, `session`).
4. **Back in the chat.** The ERI Code watcher calls the task at the session's first finished run (`done`, no
   follow-up queued): the row closes (`done`, or `failed` for any other outcome) and the chat gets ONE message:
   «ERI Code su <progetto>:» + the ticket flow's summary (`eri_work._summary`: what it did or needs — a question, a
   plan to approve —, the files changed, the PR) with the card (`done`/`failed`, `url` = the PR). Its push
   (category `message`, source `code_task`, with the space) opens that chat and REPLACES the generic end-of-run push
   of ERI Code for that run (one push, not two; none while the person watches the session). While the run waits for
   an approval on the phone the chat says so (at most 5 times per task); a PR opened later (approved on the phone)
   is added. Later runs of the session (the person goes on in ERI Code) are ERI Code's as usual. Notes written
   while a turn runs in that chat wait for it (`turns.after_turn`).
5. **Limits.** At most `CODE_TASKS_MAX` (default 2) code tasks of one person `waiting` or `running` at once; they do
   not count against the background jobs' `MAX_QUEUED_PER_USER`. A `waiting` row whose request disappeared is closed
   when the next one is asked. The worker never runs these rows and a restart never re-queues them
   (`bgtasks.recover`). `GET /v1/app/tasks-bg` lists them (with `session_id`); `cancel` withdraws a request still on
   the phone, a started session is stopped from ERI Code (409).

**The card** (step `code_task`, `steps.code_task_step`): `task_id`, `state` (approval | running | done | failed |
denied | expired | cancelled), `name` (project), `text` (task, 300 chars), `mode`, `space` (work project), `session`
(once it exists), `url` (https PR), `live`. Kept past `MAX_STEPS` like the shared files. The card on the turn that
asked is `live`: `history.public_message` reads its state again from the task, so reopening the chat shows where it
is; the later notes carry a snapshot. Web: a card in the step list with «Apri sessione» (opens it in the chat's Code
view) and «Apri PR»; Android: `CodeTaskCard` under the answer, «Apri sessione» opens it in the chat's pane, «Apri PR»
the browser. Both drop a malformed session id, a non-https link and an unknown state.

Tests: `brain-assist/tests/test_code_task.py` (offer, resolution and ambiguity, no session before the approval,
session parameters — primary, mode, `host_off`, the task —, denial and expiry, a member gone, the summary posted
back with ONE push opening the chat, the approval note, a failed run, a PR later, the task list and cancel, restart,
limits, a personal folder and a work project from a personal chat); `mem0-dashboard/tests/code-task.test.mjs`;
`apps/brain-android/.../CodeTaskCardTest.kt`.

