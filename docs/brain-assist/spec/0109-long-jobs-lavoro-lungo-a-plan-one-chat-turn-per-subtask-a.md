## 109. Long jobs: «lavoro lungo» — a plan, one chat turn per subtask, a synthesis (2026-10-28, branch `feat/long-job`)

A chat turn has a step budget (`MAX_STEPS`) and no task list: a large request («esamina tutto in dettaglio e
crea un progetto completo») ended after a small piece. A long job splits it into a plan and runs it to the end
in the background, in the same conversation. No new scheduler: it is a `bgtasks` task (§4.8) with origin
`long_job`; the subtasks are detached chat turns (§16.8) like follow-ups (§48) and approval continuations
(§26.5). Code: `assist/longjob.py`, tool in `assist/tools/background.py`.

**Trigger.** The model calls `piano_lavoro {goal, subtasks: [{title, expected}]}` when the request is large or
multi-part; «/lavoro …» at the start of a message strips the command and tells the model (a block in the user
message) to write the plan. The tool validates 3..`LONGJOB_MAX_SUBTASKS` subtasks (a wrong plan goes back to the
model in words), needs a stored conversation (otherwise it says to answer in the turn or use `delegate_task`),
queues the job (`bg.too_many` / `bg.disabled` as for `delegate_task`) and returns the checklist; the model shows
it and says the job starts by itself. **No confirmation step**: the job starts as soon as the acknowledging turn
ends; to change the plan the person presses «Ferma» and asks again. Inside a subtask `piano_lavoro` refuses
(no nesting).

**Execution.** The `bgtasks` worker runs the job (background LLM lane, one background task at a time). For
each unfinished subtask it waits until no turn streams in the chat, appends a user-side entry (kind `long_job`,
`event.type: long_job`, `{task_id, step, steps}`) «Lavoro lungo · passo i/n: title» followed by the checklist
(✅ done, ⚠️ failed, ⏭️ skipped, ▶️ current, ⬜ to do), and answers it with `orchestrator.start_turn`
(`regenerate_of` = the entry, client `chat`, the conversation's agent, `allowed_tools` None: every tool of a
normal chat turn, with the same approvals and artifacts). The turn's prompt carries the goal, the checklist,
the condensed results so far (`LONGJOB_RESULT_CHARS` each) and its own task with the expected output. The
channel carries `max_steps` = `LONGJOB_STEPS` (the orchestrator's step limit for that turn). The result of every
subtask is saved in the task's `meta.results` right after it. A subtask that fails, times out
(`LONGJOB_STEP_TIMEOUT_S`) or returns nothing is marked failed and the job goes on; one cut by a new message of
the person is tried once more; when the total budget (`LONGJOB_BUDGET_S`, counted from the first start) leaves
less than 300 s, the remaining subtasks are skipped.

**Finish.** A last turn «Lavoro lungo · sintesi finale» writes the deliverable (an `artifact` when long) and
«Fatto: / Non fatto:». If it fails, a note (kind `long_job_report`) with the checklist and the condensed results
replaces it. The task's `result` is the synthesis; the push is the usual `bgtasks` one («Fatto: …», body
≤ 300 chars, deep link to the chat); no report note is added (the synthesis is in the chat already) and the
subtask turns send no push of their own.

**Cancel.** «Ferma» on a subtask turn (WebSocket `cancel`, `longjob.cancel_from`, the same person) or
`POST /v1/app/tasks-bg/{id}/cancel` stops the whole job: no synthesis, a `long_job_report` note «Lavoro fermato…»
with the checklist, task `failed` / `cancelled`, no push. The same endpoint cancels any queued task; a running
task that is not a long job answers 409 `bg.not_cancellable`.

**Restart.** `bgtasks.recover` re-queues a running task once (`attempts` < 2): the job resumes from the first
unfinished subtask with the saved results; the interrupted subtask turn shows as interrupted and runs again.
A job cut by two restarts is failed, as for every background task.

**API and UI.** `GET /v1/app/tasks-bg/{id}` of a long job adds `plan: [{title, expected, status
(pending|done|failed|skipped), error?}]`. The chat clients show everything with what they have: the subtask
turns live (steps, status, «Ferma»), the checklist in each entry, the `piano_lavoro` step labelled «piano di
lavoro» (app and web).

| Variable | Default | |
|---|---|---|
| `LONGJOB_MAX_SUBTASKS` | 15 | plan size (minimum 3, at most 30) |
| `LONGJOB_STEPS` | 20 | model steps per subtask turn |
| `LONGJOB_STEP_TIMEOUT_S` | 900 | wall time per subtask |
| `LONGJOB_BUDGET_S` | 3600 | wall time of the whole job (+ synthesis margin) |
| `LONGJOB_RESULT_CHARS` | 1500 | characters kept per subtask result |

Limits: the worker runs one background task at a time, so a long job delays other queued background tasks
(Deep Search included) until it ends; an approval asked inside a subtask follows §26.5 (its continuation runs
after the current turn). Skills: the hub's catalog skills `writing-plans` and `executing-plans`
(obra/superpowers, MIT) are available to ERI Chat (text) and ERI Code (bundle) for planning work by hand.

