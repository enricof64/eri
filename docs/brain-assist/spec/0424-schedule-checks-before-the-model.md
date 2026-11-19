## 424. Scheduled runs: checks before the model, catch-up, backoff (2026-11-19, branch `feat/agents-w4-checks-before-model`)

Work package W4 of `docs/design/2026-11-19-agents-proactive-contracts.md` (section 5). It extends the two-stage triage of §164 to agent
schedules (§20). Everything is behind flags that are **off by default**: with them off the scheduler is what §20 describes.

### 424.1 Flags

| Flag | Default | Effect |
|---|---|---|
| `AGENT_CHECKS_ENABLED` | off | `checks` / `model_override` on a schedule are honoured and shown; no overlap between runs of one schedule; unattended runs wait (bounded) for a person's turn; the daily-cap warning |
| `AGENT_SCHEDULE_CATCHUP` | off | a slot later than `SCHEDULES_MISFIRE_GRACE_S` but within `AGENT_SCHEDULE_CATCHUP_MAX_H` (24) still runs, once, instead of `missed`; N missed slots become ONE run (`checks_result.merged_slots`) |
| `AGENT_SCHEDULE_BACKOFF` | off | after a failure the retry waits 15 min, doubling to 4 h, ±20% jitter; one notice per failure streak; a success resets it |
| `AGENT_UNATTENDED_RUNS_PER_DAY` | 24 | per person; exceeding it produces ONE warning a day (needs `AGENT_CHECKS_ENABLED`), it never stops a run |

Also `AGENT_CHECKS_BUDGET_S` (2: time each check may take) and `AGENT_BG_WAIT_S` (120: how long an unattended run waits for the model to be free).

### 424.2 Checks

A schedule has `checks`: a list such as `[{"id":"calendar_36h"},{"id":"mail_since"},{"id":"failed_jobs"},{"id":"ticket_state","project":"..."}]`
(NULL = no checks, today's behaviour). `GET /v1/schedules/checks` lists them. Each is plain code that returns the new items with ids, never
the model: calendar (next 36 h), mail (envelopes only, nothing is opened or marked read; unread, since the cursor date), failed runs of the
person's other schedules, tickets of a project of the schedule's work space.

`tick()` looks at the checks **before `store.claim`** (`tick_gated` runs the async readers first):

- every read succeeded and nothing is new: **quiet**. No run row, no model call, `next_run` moves on once, `last_checked_at` is set and
  `quiet_streak` grows. The cursors move on.
- a read failed (error, timeout): the slot is claimed and the run **fails** with «could not check», without a model call. A failed read is
  never «nothing new».
- news: the slot is claimed as always; the items (ids and titles, batch cap 15 per check) are stored in `schedule_runs.checks_result` and
  given to the model wrapped as data (`untrusted`). The conversation shows only the result, not the prompt.

### 424.3 The answer

The model answers strict JSON: `{"quiet":true}` or `{"items":[{"id","action":"report|propose|ignore","text"}]}`. Anything else (prose, a wrong
shape, an unknown action) **fails the run and is never posted**. Ids that were not offered are dropped, so text inside a mail subject cannot add
items. `report` and `propose` lines are posted (a proposal is labelled; no change is made); an answer with nothing to say posts nothing.

The cursors (`schedule_cursors`: ids and times only) and the `seen_ids` (last 500) move **only after the answer was accepted and, when something is
posted, after it was stored**. A failed or unreadable run offers the same items next time.

### 424.4 Reliability and the local model

Overlap: a slot is skipped while a run of the same schedule is queued or running. Backoff and catch-up as in the flags table. Runs go through the
background lane, wait while a person's call is running, and use the plain read-only tool loop. `schedule_runs.tokens` records the run's tokens.
`model_override` (a model the person may use, checked as for agents) replaces the agent's model for this schedule only.

### 424.5 Data

Additive only: `schedules.checks, model_override, failures, backoff_until, last_checked_at, quiet_streak`; `schedule_runs.tokens, checks_result`;
table `schedule_cursors`. The schedule JSON gains the same fields only while `AGENT_CHECKS_ENABLED` is on. Code: `assist/schedules/checks.py`,
`reliability.py`, hooks in `runner.py` (`tick`, start and end of `execute_run`). Tests: `test_schedule_checks.py`, `test_schedule_reliability.py`.
