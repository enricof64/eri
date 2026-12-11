## 20. Scheduled tasks (2026-10-07, branch `feat/p10-mcp-schedules`)

«Every Monday at 8 review the expenses»: a prompt run by an agent (default ERI) on a schedule;
the result goes to a chat and arrives as a notification. Code: `assist/schedules/`
(`cron.py`, `store.py`, `runner.py`, `routes.py`); tests `tests/test_schedules.py`.

### 20.1 API (`/v1/schedules`, only the token's own schedules; nginx forwards `schedules|schedules/.*`)
| Method and path | |
|---|---|
| `GET /v1/schedules` | `{schedules[], timezone, presets[], limits{max_per_user, min_interval_s, max_runtime_s, default_runtime_s}, agents_available}` |
| `POST /v1/schedules` | `{name, prompt, schedule, agent_id? ("eri"), conversation_id?, notify? (always\|failure\|never), max_runtime_s?, enabled?}` → 201 |
| `GET` · `PATCH` · `DELETE /v1/schedules/{id}` | a change of `schedule`/`enabled` recomputes `next_run` from **now** (re-enabling never fires past slots); delete keeps the chat |
| `POST /v1/schedules/{id}/run` | «run now» → 202 `{run, schedule}`; 409 `schedule.running` while a run is queued/running |
| `GET /v1/schedules/{id}/runs?limit=` | `{runs: [{id, trigger: cron\|manual, status: queued\|running\|ok\|failed\|interrupted\|missed, scheduled_for, started, finished, conversation_id, message_id, result (600 chars), error, notified, steps, tools, model, deep_link}]}` (last 50 kept) |
| `POST /v1/schedules/preview` | `{schedule, count?}` → `{cron, timezone, next_runs[], next_runs_local[]}` |

`schedule`: `{kind: daily, time: "HH:MM"}` · `{kind: weekly, days: [mon…sun], time}` ·
`{kind: hourly, every_hours: 1-24, minute?}` (every N hours from midnight) ·
`{kind: cron, cron: "m h dom mon dow"}` (5 fields, names, ranges, steps; dom/dow OR-ed as in
cron). Timezone: `SCHEDULES_TZ` (default `ASSIST_TZ`); a time in the spring-forward gap is
shifted by the gap, a repeated time (fall-back) runs once. Schedule items carry `cron`,
`timezone`, `next_run` (epoch) and `next_run_local` (ISO), `last_status`, `last_error`,
`running`, `deep_link`. Errors: 422 `schedule.invalid` / `schedule.never` /
`schedule.too_frequent` (`SCHEDULES_MIN_INTERVAL_S`) / `schedule.agent_unknown` /
`schedule.agent_invalid`, 409 `schedule.too_many` / `schedule.conversation`,
404 `schedule.not_found`, 403 with an `all` token, 503 when disabled.

### 20.2 Scheduler (why in-process)
A schedule is user data (any cron, edited from the apps), so a host crontab would need
rewriting at every change; the host-cron jobs of §7.4 are a fixed set. brain-assist runs ONE
uvicorn worker, so the scheduler is one asyncio loop in the process, with state in SQLite
(`SCHEDULES_STORE`):
- **claim before run**: a due slot is claimed with `UPDATE … SET next_run=<next> WHERE
  next_run=<read value>` and the run row is inserted in the same transaction, before anything
  executes; the run then starts with `queued → running` (conditional). Two loops (or two
  workers) cannot both claim a slot.
- **restart**: a run left `running` is marked `interrupted` and the owner is notified — it is
  **not** re-run (it may have had side effects); `next_run` already points to the future.
  Queued runs older than the grace become `missed`.
- **downtime**: a slot found late by less than `SCHEDULES_MISFIRE_GRACE_S` (3600) runs once
  (coalesced); later → recorded `missed`, the schedule moves on.
- one run at a time (one GPU), wake-up on create/patch/run-now, otherwise at the next due time
  (≤ 30 s). `SCHEDULES_WORKER=0` disables the loop (tests drive `tick(now)` /
  `run_pending()`).

### 20.3 A run
1. The task runs as its creator (scope snapshot taken at create/patch) under the token name
   `schedule:<id>` — never an approver token.
2. Conversation: the schedule's chat (or the `conversation_id` given, one of the owner's own
   chats), auto-created in the **system project** «Attività pianificate» (kind `schedules`,
   name from `ASSIST_LANG`/`CHAT_HISTORY_LANG`, not deletable), category `chat`, channel
   `schedule`, title = schedule name. The prompt is added as a user message
   (`meta.kind = scheduled_prompt`), the result as the assistant reply
   (`scheduled_result`, with `status`, `tools`). No end-of-conversation memory.
3. Agentic loop: model `agent.model` or `SCHEDULES_MODEL` (default `BG_MODEL` →
   `ASSIST_MODEL_DEEP`), `SCHEDULES_MAX_STEPS` (10), `max_runtime_s` (default 300, cap
   `SCHEDULES_MAX_RUNTIME_S` 1800). Tools: the **read-only** built-ins of background tasks
   (§7.5) filtered by the agent's allowlist, plus the owner's MCP tools (ERI: `offer_to_eri`
   servers; an agent: its allowlist). MCP write tools go through the phone approval (§19.3)
   unless trusted; no built-in write tool, no device tool, no `delegate_task`. The previous
   successful result (≤ 1500 chars) is given for comparison.
4. Notification (`notify`: always / failure / never): category `job`, title = schedule name
   (failure: «Non riuscito: …»), body = the result, deep link `brain://chat/<id>`, source
   `schedule` (archived in «Notifiche» like every notification).

### 20.4 Agents
`agent_id` is a string: `eri` (default) or a custom agent id (§17), validated on
create/patch (422 `schedule.agent_unknown`: the agent must be usable by the owner). A run
takes the agent's `instructions` (in the task message), `model` and `tools` allowlist
(names or fnmatch patterns over the read-only built-ins and the MCP tools); its reference
documents are not used. An agent deleted after the schedule was created fails the run
(«agent not available», notified). `schedules.register_agent_resolver(fn)` overrides the
lookup (`fn(principal, id)` → `AgentSpec | dict | None`, sync or async; used by tests).

### 20.5 UI
Dashboard Chat tab and the Android chat app: «Attività pianificate» (list with next run, last
status and enable switch; create/edit with the presets and a preview of the next runs; prompt,
agent, notify policy, max runtime; run now; run history; open the result chat).

### 20.6 Configuration
| Variable | Default | |
|---|---|---|
| `SCHEDULES_ENABLED` · `SCHEDULES_WORKER` | `1` · `1` | |
| `SCHEDULES_STORE` | `/data/schedules.sqlite` | |
| `SCHEDULES_TZ` | `ASSIST_TZ` | |
| `SCHEDULES_MODEL` | `BG_MODEL` → `ASSIST_MODEL_DEEP` | |
| `SCHEDULES_MAX_STEPS` · `SCHEDULES_DEFAULT_RUNTIME_S` · `SCHEDULES_MAX_RUNTIME_S` | 10 · 300 · 1800 | |
| `SCHEDULES_MISFIRE_GRACE_S` · `SCHEDULES_MIN_INTERVAL_S` · `SCHEDULES_MAX_PER_USER` | 3600 · 900 · 20 | |
| `ASSIST_LANG` | `CHAT_HISTORY_LANG` | `it\|en\|fr` for notification and project names |

SPEC §880: the per-job capability class (`read` | `inbox` | `propose`), off unless `SCHEDULES_INBOX=1`.
