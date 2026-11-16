## 44. ERI Task — «Piano di oggi» and «Spezza in passi» (2026-10-14, branch `feat/redesign-task-eri`)

Two helpers of the ERI Task redesign that ask the model, like `/v1/tasks/parse` (§36.5): one
non-streaming call to `MODEL_DEFAULT`, the answer parsed as JSON and validated, nothing executed.
Code: `assist/tasks/planner.py`, routes in `assist/tasks/routes.py`; tests
`tests/test_tasks_planner.py` (fake Nextcloud, mocked model and calendar). Bearer `sbmcp_*`, always
the token's own user (`service.for_principal`): another person's list or task id simply is not in
the caller's store (404).

| Method and path | |
|---|---|
| `POST /v1/tasks/plan` | `{now?, lang?}` → `{date, text, items: [{ref, id, list_id, title, list, due, priority, overdue_days, at, note}], overdue, today, events, source: llm\|rules, style: adhd\|default}` |
| `POST /v1/tasks/breakdown` | `{list_id, task_id}` or `{ref}` (a task of the store) or `{title, notes?}` (not synced yet); `create?: false`, `lang?` → `{steps: [str], parent, created: [task], style}` |

**Piano di oggi.** Candidates: the caller's open top-level tasks due today or overdue (not those
assigned to somebody else on a shared list, not read-only lists), at most 30, in a rule order
(overdue by priority then age, timed by time, the rest by priority). Agenda: today's events of the
person's own calendar (`mem0-api /v1/calendar/events`) plus the phone's work calendar sent for the
brief (§35, not consumed), and the free slots 08:00–20:00 after now. Tasks and events reach the
model inside `wrap_untrusted` (§39). The model only orders: unknown or repeated refs are dropped,
missing ones appended, `at` must be `HH:MM`, `note` ≤ 80 chars, `text` ≤ 700. Model down or
nonsense → the rule order and a templated sentence (`source: "rules"`), never an error; nothing to
plan → no model call.

**Spezza in passi.** 3–5 concrete steps (≤ 6 kept, numbering stripped, duplicates of each other and
of the existing sub-tasks dropped; the existing ones are given to the model). With `create` the
steps are written as sub-tasks of that task in its list (`parent_uid` = its UID → CalDAV
`RELATED-TO;RELTYPE=PARENT`, Vikunja's parent relation), positions in ERI's order; `create` without
a stored task → 422. Model failure → 502 `tasks.breakdown_failed`.

«Modalità ADHD / focus» (§42), when the person keeps it on (built-in default), adds to both prompts:
first a concrete action / a 2-minute first step, times in minutes, no guilt (`style: "adhd"`).

**App (ERI Task).** On Oggi, the «Piano di oggi» card (orb, «Pianifica la giornata» → the orb
thinks → the plan text and the tasks in ERI's order, tap = the task's sheet, «Rifai il piano»,
✕ = hidden until tomorrow); the plan is kept for the day (`meta` `plan.today`). In the task sheet,
«Spezza in passi»: the phone asks `/breakdown` without `create` (with `list_id`/`task_id` when the
task is on the server, else its text) and writes the steps itself as sub-tasks (offline-first queue,
same sync as any edit). Both need the network; offline they say so.


