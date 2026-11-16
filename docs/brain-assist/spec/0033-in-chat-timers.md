## 33. In-chat timers (2026-10-12, branch `feat/chat-timer`)

A `timer` server tool shows a **timer card with a live countdown** in the
assistant's message ("Pasta 9:00", "Riposo carne 5:00"), several at once.
Code: `brain-assist/assist/timers.py`; web: `mem0-dashboard/js/chat/timers.js`
+ `js/tabs/chat.js`; Android: ERI Chat (`app-chat`).

**One alarm only (owner decision).** The phone's Clock app is THE alarm when
a phone is in the loop:

| Where the timer is started | What rings at the end | The card |
|---|---|---|
| A client that declared the device tool `set_timer` (Android apps) | the phone's Clock timer (the server sends a `set_timer` device action with the same label and length) | a view: countdown + «Annulla» (closes the card; the Clock timer is stopped in the Clock app) |
| Web chat, or a phone that refused `set_timer` | ONE `notify()` from the server (UnifiedPush to ERI Chat, category `reminder`, deep link to the conversation) + the open browser tab (Notification + three beeps) | the timer itself: countdown, Pausa/Riprendi, +1 min, Annulla |
| WhatsApp | `notify(..., channel="whatsapp")` (push as fallback) | — (text answer) |
| Voice Assist / Android Auto (`client: assist`) | unchanged: `timer` is NOT offered, the model calls `set_timer` | — |

### 33.1 Tool

`timer(action=start|list|cancel|add, label?, seconds?, note?, id?)`, offered to
`TIMER_CLIENTS` (default `chat,app,whatsapp`) LAST, after `ask_user` (prompt
cache). Where it is offered (and the turn's agent may use it), the device tool
`set_timer` is removed from the model's tools: the card sets it. An agent
whose allowlist has `device:set_timer` may also use `timer`. `start` limits:
1 s – 24 h, at most 20 active timers per conversation. `add` and pause/resume
are refused for phone-backed timers.

Phone action: the tool queues `{name: "set_timer", args: {seconds, label,
timer_id, ends_at, server_now}, timer_id, tool_call_id}` (the extra args let an
app in the background start the Clock later for the time left, §33.4) in `ToolContext.device_requests`; the orchestrator
sends it with the step's other device actions (id `srv_…`). The answer is NOT a
tool message of its own (the model never called set_timer): it is recorded on
the timer (`phone_state` `set|failed|deferred`, an answer with
`result: {"deferred": true}` = deferred) and appended to the `timer` call's result.

### 33.2 Data and API

Store `TIMERS_STORE` (default `timers.sqlite` next to the history). Timer:
`{id, label, note, duration_s, started_at, ends_at, remaining_s, state
(running|paused|done|cancelled), phone (true only when the Clock app rings |
false | null = not asked / no answer), phone_state (set|failed|deferred|null),
conversation_id,
message_id, server_now}` — `ends_at` is the server's (UTC epoch); clients
correct their clock with `server_now`. A running timer past `ends_at` is shown
`done` even before the loop marks it.

- turn result / WS `done`: `timers: [...]`; WS event `{type: "timer", timer}`
  as soon as one starts;
- history messages: `timers` (live state from the store; the message metadata
  keeps only `{id, label, duration_s, started_at}`);
- `GET /v1/timers?conversation_id=&state=active|all`, `GET /v1/timers/{id}`,
  `POST /v1/timers/{id}/cancel|pause|resume|add` (`{"seconds": 60}`).
  Visibility = the conversation's (owner or shared-account member), else 404;
  read-only conversations 403; ended timers 409.
- `POST /v1/timers/{id}/phone` `{"state": "set"|"failed"|"deferred"}`: the
  phone's Clock timer AFTER the turn (§33.4). Only the timer's person/owner
  (else 404); `set` only while `running` with more than `PHONE_MIN_LEFT_S`
  (10 s) left, else 409 `timer.too_late`; a confirmed timer only goes back to
  `failed`.

The end loop (`TIMERS_WORKER`, tick `TIMERS_TICK_S` = 1 s) marks due timers
`done` once and notifies only those whose phone state is not `set` (no
answer, failed, deferred and never started). Timers are
deleted with their conversation.

### 33.3 ERI Chat (Android)

- `hello.device_tools` = `[set_timer]` only (`PhoneTimer.SPEC`, same contract as
  ERI Brain's `SetTimerTool`): the server then sends `set_timer` for every
  in-chat timer and the app sets it with `AlarmClock.ACTION_SET_TIMER`
  (`EXTRA_SKIP_UI`, label as message; permission `SET_ALARM`). Any other device
  action is still answered `ok: false`. No AlarmManager, no foreground service,
  no ringtone of its own: the Clock app rings, once.
- Timer cards (`ui/TimerCard.kt`): label, state, big countdown (1 s tick only
  while running), progress bar, note, hint («Suona l'orologio del telefono» /
  «Alla fine arriva una notifica»), «Annulla» → `POST /v1/timers/{id}/cancel`;
  a cancelled phone-backed card says «Fermalo anche dall'app Orologio». From
  the archive (`timers` on messages), `done.timers` and the live `timer` event.
- The countdown uses the phone's clock against the server's `ends_at` (phones
  are NTP-synced; the web chat corrects with `server_now`).

### 33.4 ERI Chat in the background (exactly one alert)

Android blocks activity starts from the background WITHOUT an error, so a
`set_timer` that arrives after the user switched away (ERI was still answering)
would never reach the Clock while the app reported success. Now:

- **Honest answer.** `ok` only when the intent was started with the process in
  the foreground (`ActivityManager.getMyMemoryState` importance FOREGROUND and
  the chat screen started); ActivityNotFound/SecurityException → `ok: false`.
- **Deferred.** In the background (and with `timer_id`/`ends_at`/`server_now`
  in the args) the app keeps `{timer_id, label, end on the phone's clock}`
  (preferences per profile, survives the process), posts a heads-up «Timer
  «Pasta» pronto: tocca per avviarlo nell'orologio» (expires with the window)
  and answers `ok: false, result: {"deferred": true}` → `phone_state:
  deferred`; the card says «Tornando nell'app parte anche nell'orologio;
  altrimenti arriva una notifica».
- **Back in the app** (or the notification tap, which opens the chat), within
  10 min and with > 10 s left: `POST /v1/timers/{id}/phone {"state":"set"}`
  FIRST; only on 200 the app starts the Clock for the server's time left
  (`ends_at − server_now`). 409 → dropped (the server pushes); network error →
  kept for the next return. If the Clock then refuses → `{"state":"failed"}`
  (3 tries) and the push is back.
- **Never started** (window elapsed, ignored, process gone): nothing to report —
  `deferred` already means "push at the end".

| Phone answer | Later | At the end |
|---|---|---|
| `ok` (foreground) | — | Clock rings, no push |
| `deferred` | confirmed `set` in time | Clock rings, no push |
| `deferred` | none / refused (409) | one push |
| `deferred` → `set` | `failed` | one push |
| `ok: false` | — | one push |
| no answer | — | one push |

Race-free: the server accepts `set` only with `ends_at > now + 10 s`, the sweep
only claims timers with `ends_at <= now`, and the app starts the Clock only
after the yes. A late in-turn answer after the end changes nothing.

