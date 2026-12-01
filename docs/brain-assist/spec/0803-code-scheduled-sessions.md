## 803. Scheduled ERI Code sessions (2026-11-30, branch `track-code-scheduled`)

A person schedules an ERI Code task («in 30 minutes», every day at 08:00, every
Monday at 09:00) and the server starts an ordinary ERI Code session for it at
that time, then notifies the outcome. This is the server side of roadmap voice
I2; the client-side `/loop` and `/schedule` of the CLI (eri-pi) are a separate
thing and are not touched. Off by default: `CODE_SCHEDULES=1` turns it on.

### 803.1 Contract

Module `brain-assist/assist/code/scheduled.py`; own SQLite file
`CODE_SCHEDULES_STORE` (default `/data/code_schedules.sqlite`, tables
`code_schedules`, `code_schedule_runs`), so no existing table or migration
changes. The scheduling maths is `schedules.cron` (§20); the session is the
normal `service.create`, so the runner's policy, budgets and audit apply.

API, same access as ERI Code (`require_code`, personal space only), `503
code_schedule.disabled` while the flag is off:

- `POST /v1/code/schedules` `{name, task, path, schedule, model?, notify?, max_runtime_s?}`
  where `schedule` is `{kind: once, in_minutes | at}`, `{kind: daily, time}` or
  `{kind: weekly, days, time}`. `201` with the schedule and its `next_run`.
- `GET /v1/code/schedules`, `GET /v1/code/schedules/{id}`,
  `GET /v1/code/schedules/{id}/runs` (the audit trail: one row per slot, with
  `status`, `session_id`, `error`, `notified`).
- `DELETE /v1/code/schedules/{id}` cancels: no further run, a running session is
  aborted, the rows stay.

Guard rails, enforced by the server:

1. **Permission mode.** Every run starts in `plan` (read-only, the most
   restrictive code mode). There is no field to choose another; Classic,
   Semi-auto, Full-auto and Bypass are unreachable from a schedule.
2. **Local models only.** A scheduled run has nobody to approve a cloud call and
   may read private data, so a paid (cloud) executor or planner is refused at
   creation (`422 code_schedule.cloud_model`) and again at run time. The
   session budget caps of §25 apply as for any session.
3. **Caps.** At most `CODE_SCHEDULES_MAX` (default 5) *active* schedules per
   person (`409 code_schedule.too_many`); recurring runs at least 15 minutes
   apart (the floor of `CODE_SCHEDULES_MIN_INTERVAL_S`, which cannot lower it);
   one run per schedule at a time (an overlapping slot is recorded `skipped`);
   `CODE_SCHEDULES_CONCURRENCY` (default 2) runs at once, extra due schedules
   wait for the next pass; a wall-clock limit per run (`max_runtime_s`, at most
   `CODE_SCHEDULES_MAX_RUNTIME_S`, default 30 min) after which the session is
   aborted and the run is `timeout`.
4. **Freeze window.** `CODE_SCHEDULES_FREEZE=HH:MM-HH:MM` (timezone
   `CODE_SCHEDULES_TZ`, may cross midnight; empty = none, which is the default
   because no nightly freeze is defined in code today). Nothing starts inside
   it; what was due waits for its end. A slot older than
   `CODE_SCHEDULES_GRACE_S` (6 h) is recorded `missed` instead of firing late.
5. **Claim before run.** A due slot is claimed with a conditional update of
   `next_run` before anything starts, so a slot never runs twice.

Notification: when a run ends (`ok`, `failed`, `timeout`, or a start error) one
push goes through `notify.notify(..., category="job", source="code_task")`;
`code_task` is already a Chat-owned source in `notify_owner` (§769/§775), the
deep link opens the session. `notify` is `always` (default), `failure` or
`never`. The session's own end-of-run push (§25) is separate and unchanged.
`skipped` and `missed` slots are audit rows only.

Not done, on purpose: work spaces (personal space only), cron expressions and
hourly schedules, choosing a mode above Plan, per-schedule budget overrides,
UI in the apps (the API is the contract they will call), a freeze window read
from the backup cron.

### 803.2 Tests and what is verified

`tests/test_code_scheduled.py` (offline, fake clock, fake session hooks, no
runner or model): flag off, access, one-shot timing and notification,
daily/weekly recurrence, spec validation and the 15-minute floor, per-person
cap, overlap skip, concurrency cap, timeout abort, start failure, freeze window
(also across midnight), missed slot, cancel with abort, other person's
schedule, cloud model refused, and the real `_start` path against the fake
runner (session row in `plan`). Not verified: a real session on the code
runner, the push on a phone, the worker loop over days.
