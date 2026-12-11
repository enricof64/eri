## 876. Automations list and delivery per schedule (2026-12-11, branch `auto-p1-p2`)

Phases 1 («See») and 2 («Route») of `docs/design/2026-12-11-unified-schedules-v2.md`. Two additive
features, each behind its own off-by-default switch; with both off nothing a person receives changes and no
response grows a field. Nothing here adds a send authority: the only senders are the ones that already exist
(`notify()` for push and for WhatsApp to the person's own chat).

### 876.1 The automations list (phase 1, `AUTOMATIONS_LIST_ENABLED`)

`GET /v1/automations` returns every recurring or proactive job that concerns the CALLER, in one shape. With the
switch off the route answers 404 `automations.off`. An `all` token is refused (403 `automations.forbidden`): the
list is for a person. There is no parameter that names another person.
`GET /v1/schedules/system` is the same list restricted to `kind: system` (declared before `/{sid}`).

Response: `{automations: [item], counts: {kind: n}, timezone, generated_at, sources}`. `sources` says whether
the host cron cadences are documented defaults (`host_cron: documented`: the crontab file is outside the
repository and outside the container) and whether ERI Code schedules are `on` or `off`.

Item fields (always present): `id` (`system:<job>`, `schedule:<id>`, `routine:<id>`, `code:<id>`), `kind`
(`system`, `schedule`, `routine`, `code_schedule`), `scope` (`person`, or `operator` for an install-wide job),
`name`, `description`, `defined_in` (where it is defined: layer, job or store, id), `executor` (`builtin`, `eri`,
`agent`, `crew`, `routine`, `code_session`), `enabled`, `read_only`, `cadence` (a cron expression for stored
rows, a sentence for host jobs), `cadence_source` (`stored` or `documented`), `next_run` / `next_run_local` and
`next_run_precision` (`exact` for a stored slot, `tick_15min` for a job that a 15-minute tick sends once the
person's time has passed, null when not computable), `last_run_at`, `last_status`, `delivery` (channel names the
result can reach, `chat` included), `state` (the person's own time, days, editions, mode), `edit` (where it is
edited: a settings section, a tab, a panel or an API; `where: operator` with an `env` name when only the
operator can change it) and `warnings`.

- **System jobs** (`kind: system`, `read_only: true`): the morning briefing (only for people who receive it),
  the ERI News edition and poll (only after the person turned News on), birthdays (only for the people in the
  operator's `BIRTHDAY_USERS`), the weekly self-review. They are shown, not editable here: `edit` points to the
  settings that already control them (`PUT /v1/agenda/prefs`, `PUT /v1/news/prefs`,
  `PUT /v1/self-review/settings`). Install-wide jobs (mail auto-reply, Matrix to contacts, retention, agents
  backup) appear only for an administrator, with `scope: operator` and the mode (`dry_run` by default). Warning
  `time_after_last_tick`: the person's briefing time is after the last documented tick (10:45), so it cannot fire
  until the exact-time phase (design G1b).
- **Own schedules** (`kind: schedule`): the rows of SPEC §20, plus the ones the person created in a work space.
- **Routines** (`kind: routine`): SPEC §106.2 routines that the person CREATED (`run_as`), never the ones another
  member created in the same space.
- **ERI Code schedules** (`kind: code_schedule`): SPEC §803, only while `CODE_SCHEDULES` is on.

A work-space principal sees only that space's rows (no personal jobs, no system jobs). A host job's last outcome
(`last_status`, `last_run_at`) is the job's, not a person's: the detail text of the job state names people and is
never returned. The list reads preferences and stores and runs nothing.

Not done on purpose: editing a system job (phase 4/5), the unified screen (phase 8), listing other kinds of
messages (follow-ups, timers, check-ins).

### 876.2 Delivery per schedule (phase 2, `AUTOMATIONS_DELIVERY_ENABLED`)

`ScheduleIn` and `SchedulePatch` accept `delivery`: a list of `push`, `chat`, `whatsapp`, `mail`, or null.

- **null / absent (default)**: exactly today. The result is posted in the schedule's chat and one `notify()` of
  category `job` is sent on the channel the person chose for that category. The `notify()` call is byte-for-byte
  the old one (no `channel`, no `fallback`).
- **An explicit list**: the chat post is always made (history and audit), whatever the list. The notification goes
  only to the listed channels: `push`, `whatsapp` or `both`, with `fallback=False` (a failed push never becomes a
  WhatsApp the person did not ask for). A list with neither `push` nor `whatsapp` (including `[]`) is chat only:
  no notification. `notify: never` still suppresses it, `notify: failure` still means «only on failure».
- **WhatsApp** goes through `notify(channel="whatsapp")`, i.e. only to the person's own chat from the identity
  map; a person without one gets `whatsapp: error` on the run and still has the chat post. A work-space task
  never goes to WhatsApp (422 `schedule.delivery_work`; `notify()` also forces push for a space).
- **`mail` is reserved** for phase 6 and refused with 422 `schedule.delivery_mail`. Unknown channels are 422.
- With the switch off, any non-null `delivery` is refused with 422 `schedule.delivery_off`, a stored value is
  ignored by the runner and no response carries the field.

Storage: column `schedules.delivery` (JSON list, NULL = default) and `schedule_runs.delivery` (JSON object of
the per-sink outcome, `{"chat": "ok", "push": "ok", "whatsapp": "error"}`), both added in place on open. The
outcome has channel names and `ok`/`error`/`skipped` only: no body, no address, no error text.

API: `public()` adds `delivery` (the stored list or null) and `delivery_effective` (the list or the default
`["chat", "push"]`); a run adds `delivery`. Only while the switch is on. The default's push channel still follows
the person's category preference, so `delivery_effective` for a null list is a statement of intent, not of the
channel.

Not done: the run-interruption notice (`recover()`) and the reliability notices keep using the category
preference; routines keep their own push. **The field is API-only for now**: the web, Android and iOS forms
are left to phase 8 (the unified Automations screen), because a selector in three clients is not a tiny change.

### 876.3 Tests and what is verified

`brain-assist/tests/test_automations.py` (flag off = 404, shape, system jobs read-only with their edit pointers,
isolation between two people including work-space routines, operator jobs only for an administrator, the host
job detail never returned, ERI Code rows only with the flag, nothing is run) and
`brain-assist/tests/test_schedule_delivery.py` (validation, storage and patch semantics, `mail` refused, the
default `notify()` call unchanged, flag off ignores a stored value, channel mapping without fallback, chat only,
`notify: never`, per-sink outcome with one failing sink, a raising `notify()` does not lose the chat post, an old
database migrates). Verified by tests only: all of it. Needs a live check: a real WhatsApp delivery of a run to
the owner's own chat, and the list against the real host crontab and per-person settings.
