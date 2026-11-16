## 48. Follow-ups: «ricontrolla tra 10 minuti», for every agent (2026-10-14, branch `feat/agent-follow-ups`)

«Monitora e dimmi tra 5 minuti»: ERI Media answered «il timer non lo posso
impostare da questa conversazione: mettilo tu sul telefono». Two causes: the
`timer` tool was offered by client but refused for an agent that did not list
it, and a phone countdown is not a check anyway — nothing looked again when it
rang. Code: `assist/followups.py`; tests `tests/test_followups.py`.

### 48.1 The tool `follow_up` and `agents.ALWAYS`

`follow_up(action=create|list|cancel|stop, check?, minutes?, at?, every_minutes?,
until?, max_runs?, id?)`, offered to `FOLLOWUPS_CLIENTS` (default `chat,app`)
LAST, after `timer` (prompt cache: per client the tool block is the same for
every agent and for plain ERI). `create` needs a saved conversation and `check`
(what to look at and report, self-contained); `minutes` or `at` (`HH:MM`, today
or tomorrow, or ISO local time, `ASSIST_TZ`); `every_minutes` repeats it,
`until` is the stop condition, `max_runs` caps the checks. `list` = the
caller's active follow-ups of this chat; `cancel` stops one (the only one, or
by `id`).

`agents.ALWAYS` = `artifact`, `ask_user`, `load_skill`, **`timer`**,
**`follow_up`**: every agent may use them, whatever its tool list; they are
still offered by CLIENT only (never on voice/quick; `timer` keeps
`TIMER_CLIENTS`). The agent note in the user message lists them as «stay
available: … countdown timers, checking back later by yourself».

### 48.2 A run

At the due time the follow-up worker (one loop, `FOLLOWUPS_TICK_S`) claims it
(conditional update, persisted before the run) and runs ONE detached chat turn,
like the continuation after an approval (§45.2):

1. a user-side entry `kind: follow_up` («[Ricontrollo programmato] (n/N) Mi
   avevi chiesto di ricontrollare: … Condizione per smettere: …», `event:
   {type: follow_up, follow_up_id, run, max_runs}`) is added to the
   conversation, and the turn answers it (`regenerate_of`): same history, same
   agent (the creating turn's `agent_id`; a deleted agent fails the run);
2. principal: the person who asked (scope re-checked now, `auth.current_scope`),
   token name `followup:<id>`, never an approver token;
3. tools: `egress.AUTORESUME_TOOLS` (read-only built-ins, no egress) plus
   `follow_up` (to stop) plus the agent's own MCP/OpenAPI tools
   (`agent_servers`); `channel.auto_resume` makes every non-`read` call there ask
   the phone, `trusted` or not. No built-in write, no device action, no timer;
   a nested `create` is refused;
4. the answer is a normal assistant message (streamed to a client looking at
   the chat), then ONE push: title = the agent's name (ERI for plain ERI), body =
   the answer (300 chars; «(ultimo controllo)» on the last check of a repeat),
   category `message`, app `chat`, `deep_link brain://chat/<id>`, source
   `follow_up`. The «ERI ha risposto» push of detached turns is off for it
   (`TurnRun.notify_detached`). ERI Chat shows «Apri» on a notification that
   links a conversation;
5. a failure (timeout `FOLLOWUPS_RUN_TIMEOUT_S`, the conversation gone, the
   agent gone) is pushed too and, when nothing was recorded, noted in the chat
   (`kind: follow_up_failed`).

A turn streaming in the conversation at the due time postpones the check by
10 s. After a restart a run left `running` is released and runs again (it only
reads).

### 48.3 Repeat and end

A repeat runs every `every_minutes` (from the previous slot) until the first of:
the model calls `follow_up(action=stop)` in its run (`end_reason: condition`),
`max_runs` checks (`max_runs`, default and cap `FOLLOWUPS_MAX_RUNS`), the span
`FOLLOWUPS_MAX_SPAN_S` after the first check (`expired`), a cancel (`user`).
A one-shot ends `once`. States: `active | done | cancelled | failed`.

### 48.4 API (the caller's own follow-ups only; another person's id is a 404)

| Method and path | |
|---|---|
| `GET /v1/followups?conversation_id=&state=active\|all` | `{followups: [{id, conversation_id, agent_id, agent_name, check, until, every_s, max_runs, runs, next_run, expires_at, state, running, end_reason, last_run_at, last_status, last_result, created_at, deep_link}], limits, server_now}` |
| `GET /v1/followups/{id}` | the follow-up + `runs_log: [{n, started, finished, status, message_id, result, error, notified, tools}]` (audit) |
| `POST /v1/followups/{id}/cancel` | → the follow-up `cancelled`; a note `kind: follow_up_cancelled` in its chat; 409 `followup.ended` |

Deleting a conversation deletes its follow-ups.

### 48.5 Limits and configuration

Per person (refused in the tool's answer, which the model tells the person):
`FOLLOWUPS_MAX_ACTIVE` 5, `FOLLOWUPS_MIN_DELAY_S` 60, `FOLLOWUPS_MAX_DELAY_S`
604800, `FOLLOWUPS_MIN_INTERVAL_S` 300 (between checks of a repeat),
`FOLLOWUPS_MAX_RUNS` 24, `FOLLOWUPS_MAX_SPAN_S` 86400; one person's own values
in `FOLLOWUPS_USER_LIMITS` (JSON `{"<user>": {"max_active": 10, …}}`). Also
`FOLLOWUPS_ENABLED` (1), `FOLLOWUPS_CLIENTS` (`chat,app`), `FOLLOWUPS_STORE`
(`followups.sqlite` next to the history), `FOLLOWUPS_RUN_TIMEOUT_S` (300),
`FOLLOWUPS_TICK_S` (5), `FOLLOWUPS_WORKER` (1; tests drive `tick(now)`).

### 48.6 Not in this PR

A follow-up card in the chat apps (list/cancel buttons): the API is there; today
the person cancels by asking («lascia stare», the model calls `cancel`).

