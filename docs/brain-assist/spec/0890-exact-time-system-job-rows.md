## 890. Exact-time rows for the system jobs: the engine, off by default (2026-12-11, branch `auto-p4`)

Phase 4 of `docs/design/2026-12-11-unified-schedules-v2.md` (decision D3, section 6 step M1). The scheduler gets per-person
**exact-time rows** for `briefing` and `news-digest`, so that a daily or weekly system job can fire at the minute the person chose
instead of on the host cron's 15-minute tick. **Engine only.** Nothing calls the job handlers from it, the host cron lines and
`jobs_state.json` stay the source of truth, and the whole thing does nothing unless `SYSTEM_JOBS_MODE` is `tick` or `exact`.
Phase 5 (shadow run, comparator, cutover) installs the dispatcher that calls the handlers.

### 890.1 The 10:46-11:00 hole, confirmed (design G1b)

The host cron runs `briefing` at `*/15 6-10`: the last tick of a day is 10:45, the next is 06:00 the day after. The Agenda page
(`agenda/prefs.py`, `WINDOW = 06:00-11:00`) accepts any time up to 11:00, and `job_briefing` sends only when `now >= due`
(`"%H:%M"` compare). A briefing time of 10:46 to 11:00 is therefore **never reached**: at 10:45 the handler answers
`not yet (10:50)`, and at 06:00 the next day it answers the same. `tests/test_system_rows.py::test_tick_hole_between_10_46_and_11_00`
proves it against the real cron expression and handler. The hole is wider than the design says: `PUT /v1/notify/prefs`
(`notify.set_user_prefs`) validates only `HH:MM`, so a time outside 06:00-11:00 saved from Settings > Notifications (for example 23:30)
is equally unreachable. The exact-time engine fires both (`test_exact_row_fires_at_10_50`); the window check itself is left alone
until phase 5 (it is a live-path change).

### 890.2 Rows

Own tables `system_rows` and `system_runs` in the schedules SQLite file (`SCHEDULES_STORE`). Not `kind='system'` rows of `schedules`:
`store.due()` does not filter by kind, so the live user scheduler would claim them and run them as agent prompts.

- A row is `(owner, job, slot)`: `briefing/briefing`, `news-digest/news:morning`, `news-digest/news:evening`. Created from the
  handlers' own candidate functions (`jobs.briefing_candidates`, `news.prefs.candidates`), not reimplemented. Owner-scoped everywhere.
- **Time, days, on/off are read from the person's existing settings** (Notifications/Agenda for the briefing, News for the editions),
  which stay the source of truth. Days are 0 = Monday (Agenda convention; `cron.py` counts 0 = Sunday, the conversion goes through
  day names). News editions are daily.
- `next_run` is computed with `schedules/cron.py` (`to_cron` + `Cron.next_after`): in the row's timezone, a time in the spring-forward
  gap is shifted once, a time that exists twice fires once. A **hash** of (on/off, time, days, timezone, mode) is stored; the row is
  recomputed only when it changes (or when an enabled row has no next run), so a reconcile never pushes away a slot that is due and
  not yet claimed. A preference changed between planning and firing is caught by the same hash: the slot is not fired, the row is
  re-planned.
- **Timezone**: there is no per-person zone in the product; rows default to the server's (`settings().timezone`, what the handlers
  compare in) and may carry another (`timezone` on create). Both handlers' due tests still use the server zone, so a row in another
  zone and its handler would disagree: phase 5's shadow comparator is where that shows.
- **Claim-before-run** as `store.claim`: one transaction moves `next_run` from the value read to the next slot (conditional update) and
  writes the run row; a UNIQUE index on `(row, slot)` backs it up. A slot late by more than `SYSTEM_JOBS_GRACE_S` (default
  `SCHEDULES_MISFIRE_GRACE_S`, 3600) is recorded `missed` and not run; within it, it runs once. After a restart a run left `running`
  becomes `interrupted` and is not run again (the cron tick, kept as the fallback, covers the day).
- **Mode** `SYSTEM_JOBS_MODE`: `off` (default: no worker, no rows, the API answers 503), `tick` (rows follow the host cron's 15-minute
  grid, `*/15 6-10` and `*/15`, and the handler's own due test decides: the migration shortcut and the fallback) or `exact`.
  Switching mode re-plans every row (the hash includes it).

### 890.3 The interface for a handler

`system_rows.BUILTINS` registers, per job: its tick cron, its slots, a `resolve` (preferences to time/days/on-off) and a `call`. A
`Dispatcher` is `async (Due) -> {status, detail}`; **the shipped one only records** the due slot (`recorded`). `builtin_dispatcher(dry_run)`
is what phase 5 installs with `set_dispatcher`: it calls the existing handler for the row's person only, in its normal
`mode=scheduled` with `users=[uid]` (so `briefing_sent`, `news_sent`, the days filter and the pending retry keep working), **never
`mode=now`** (that skips the sent state and would double-send beside the cron), and not through `jobs.run()` (which would overwrite
the cron's last-result and alert dedup). Recipient membership is re-checked at fire time.

Known divergence for the phase 5 comparator: when a person sets a time that has already passed today, the cron sends at the next tick
(`now >= due`); an exact row waits for tomorrow's slot.

### 890.4 API (`/v1/exact-schedules`, not under `/v1/schedules/`: that router's `GET /{sid}` would capture it)

- `GET /v1/exact-schedules`: the caller's rows (job, slot, timezone, `enabled`, `next_run`, `next_run_local`, last status) and the known jobs.
- `POST /v1/exact-schedules` `{job, slot?, timezone?}`: creates (idempotently) the caller's rows of one job from their preferences.
- `GET /v1/exact-schedules/{id}`: one row with its recent runs; another person's id is a 404.
- No DELETE and no time editing here: a person switches a system job off, or changes its time, in their own settings.
- Personal tokens only (an `all` token and work-space principals are refused); 503 `system_jobs.disabled` while the mode is `off`.

### 890.5 Configuration

`SYSTEM_JOBS_MODE` (`off`|`tick`|`exact`, default `off`), `SYSTEM_JOBS_GRACE_S` (default `SCHEDULES_MISFIRE_GRACE_S`). Wiring in
`main.py`: one `include_router`; `schedules.start()/stop()` also start/stop the worker (`workers` name `system-jobs`).

### 890.6 Tests and what is verified

`brain-assist/tests/test_system_rows.py`: the hole against the real cron and handler; 10:50 fires at 10:50; DST gap and fold; each
weekday (0 = Monday); tick grid; concurrent claim won once; two passes at once dispatch once; restart between claim and run; grace
(runs once, then `missed`); one failing dispatch does not stop the others; preference changed earlier and later; unchanged
preferences do not move a due slot; disabled person; alice/carol isolation; with mode `exact` and the default dispatcher the real
handlers (patched to raise) are never called; the wrappers use `mode=scheduled` and one person; switch off means no worker and a 503.
**Not done on purpose**: shadow, comparator, cutover, crontab changes, the inline editor (phase 5); editing times from this API.
