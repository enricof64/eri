# Resilient session state in brain-assist: what a restart really loses

- Status: **proposal** (research only, no code changed); 2026-11-15
- Scope: `brain-assist` (one uvicorn process, `--workers 1`). Triggered by an outside review that said:
  «session state lives in RAM in a single worker, a restart loses suspended turns, packs, inbox, voice and
  WhatsApp sessions, and one worker caps the event loop; move it to Postgres (UNLOGGED) or SQLite WAL so
  the service becomes multi-worker and crash-resilient».
- Method: every statement below was checked against the code on `main` (`84e38790`) and, for the numbers,
  against the running container, the image tags and Prometheus (read-only). A uvicorn behaviour was
  reproduced in a throw-away process outside production.

## Riepilogo in italiano

Il claim è vero solo in parte. `SESSIONS` e le sospensioni in attesa del telefono (`sess.pending`) stanno
in RAM e si perdono, ma approvazioni, schede `ask_user`, lavori in background, timer, chiamate e la
cronologia (da cui si ricostruiscono sessione, pack e riassunto) sono già su SQLite e hanno il
ripristino all'avvio. Postgres non serve: brain-assist non ha nemmeno un driver di database. Il
multi-worker è sconsigliato: `--workers 1` protegge una ventina di lavoratori in-process e i lock dei file
JSON, non solo `SESSIONS`. Il fatto più utile: con uno stream SSE aperto, uvicorn (verificato anche sulla 0.54)
non esegue il drain dei turni allo SIGTERM e il container viene ucciso a 45 s; si corregge con una riga di
configurazione. Restart: circa 6-7 al giorno, tutti da deploy, nessuno per crash.

## 1. Verdict on the claim

| Statement | Verdict | Evidence |
|---|---|---|
| `SESSIONS: Dict[str, Session]` lives in one process, `--workers 1` | **True** | `orchestrator.py:262`; Dockerfile `CMD ... --workers 1` with a comment saying exactly why |
| A restart loses turns suspended on the phone (`sess.pending`) | **True, narrow** | `Session.pending: Optional[TurnState]`; the live `TurnRun.pending` also holds the socket's speaker and callbacks |
| ...and approvals | **False** | `ops_approvals.sqlite`; `approvals.recover()` at startup (an `approved` row cut by a restart is never re-run, the owner is told); `replay_pending` on reconnect |
| ...and `ask_user` cards | **False** | The questions live on the stored assistant message (`meta.ask`); a card is answerable after the app was closed |
| ...and background jobs / long jobs | **False** | `bg_tasks.sqlite`, `bgtasks.recover()`; `longjob` saves after every subtask and resumes at the first unfinished one |
| ...and packs, summary, inbox | **Mostly false** | `conversation_context` table; `prepare_turn` reloads `sess.history`, packs and summary from the history store when the session binds to a conversation. `inbox` is lost only if the update was not also appended as a conversation note (autoresume does append) |
| ...and voice / WhatsApp sessions | **Mostly false (WhatsApp not checked end to end)** | The conversation is persisted and the in-RAM session is rebuilt from it for the web/app channels. What is lost is the live stream and the TTL clock |
| One worker caps the event loop under heavy payloads / many SSE | **Unproven** | Container: ~0.1 % CPU, 9 threads, RSS ~160 MiB. No loop-lag metric exists. Synchronous sqlite called from async handlers is a likelier limit than the worker count |
| Postgres UNLOGGED is the natural store | **False for this service** | brain-assist has no database driver at all (no psycopg/asyncpg); all ~16 stores are SQLite files on the data volume, and DBs are deliberately kept off shared networks |
| Multi-worker is the way to resilience | **False** (see 2.1) | `--workers 1` protects far more than `SESSIONS` |

The outside review is right about one real thing, and misses two bigger ones (sections 3.1 and 3.2).

## 2. Inventory of process-local state

Legend: **P** = persisted and recovered, **R** = rebuilt from a store, **L** = lost on restart.

### 2.1 Singletons that assume exactly one process (the real reason for `--workers 1`)

`main._lifespan` starts about twenty in-process workers: bgtasks, approvals sweeper, timers, notes_push,
followups, checkins, proactive engine, shared-task worker, ticket notifier / files sweep / tracker sync /
webhook listener (binds a port), trash purge, calls, memory_end, schedules, context-window refresher, MCP
refresh, work-folder reconcile, ERI Code watchers. Each one polls its own sqlite and sends pushes or runs
jobs. A second process would **double-fire** reminders, timers, schedules and pushes, and the webhook
listener could not bind twice. On top of that, the JSON stores (`app_settings`, `chat_prefs`, `location`,
`jobs_state`, `earcons`, `mail_autoreply`...) serialise read-modify-write with module-level
`asyncio.Lock`s, which protect nothing across processes; the sqlite stores that are
connection-per-call are safe but their in-process read caches (`spaces._cache`, `auth._cache`,
`brain._PERSONA`, `integrations._PROBES`...) would go stale per worker.
Making the service multi-process means electing one «leader» for all these loops (an advisory lock per
worker name) and replacing every file lock: a project of its own, far larger than session state.

### 2.2 Conversation and turn state

| State | Where | After a restart | Persisted? | Hurt | Lives |
|---|---|---|---|---|---|
| `SESSIONS` (history, summary, packs, device tools, attachments, `condense_ready`, `deep_pending`) | `orchestrator.py:262` | gone; recreated at next `hello`/request | **R**: history, packs, summary come back from `history.sqlite` via `prepare_turn` when the conversation is bound. **L**: carried-over attachments (TTL `ATTACH_TTL_S`), a ready background condensation, `deep_pending` (a Deep Search clarification), `device_tools` (re-sent in every `hello`) | low | `SESSION_TTL_S`; WhatsApp 6 h |
| `Session.pending` (`TurnState`: messages, tool-call ids, `awaiting`, `results`, `ctx`) | session + `TurnRun.pending` | **L**. The phone's `action_result` gets `action.unexpected`, the turn is not resumed. A history note is recorded for non-background clients only | no | **medium**: user-visible, but only when a restart lands inside the phone round-trip (seconds) | seconds; up to the device-action timeout |
| `turns._RUNS` (live `TurnRun`: text so far, step events, attached socket) | `turns.py:49` | **L** | `turn_runs` row (`streaming`) is reported as `interrupted` by `turns.state`; the answer text streamed so far is not stored until the turn ends | medium for long chat turns | the turn |
| `turns._AFTER`, `_PENDING_NOTIFY`, `_USER_AT` | `turns.py` | **L** | no | low (a queued «continue after the turn» callback and a pending push are dropped; `drain` waits for the push grace) | seconds |
| `autoresume._PENDING/_CHAIN/_FLUSH_TASKS/_JOBS` | `autoresume.py` | **L** | the approval row and the history note are persisted; only the debounced continuation is lost | low (the chat shows the outcome, it just does not auto-continue) | debounce 3 s |
| WebSocket connections `ws.Conn` | `turns.add_conn` | closed by uvicorn | the client reconnects: `hello` with `session_id`/`conversation_id`, then `attach`; approvals are replayed (`_replay_approvals`) | low (Android client retries for a 20 s window) | the socket |
| `busy_offer._ISSUED` («API model?» card ids) | `busy_offer.py:95` | **L**, by design | no; documented safe fallback: an old card answers as plain text on the local model | negligible | 1 h |
| `ask_user` | message `meta.ask` | n/a | **P** | none | forever |

### 2.3 Approvals, background and scheduled work

| State | After a restart |
|---|---|
| `approvals` (sqlite, `recover()`, sweeper, `replay_pending`) | **P**; `approved` rows cut mid-execution are marked, never re-run |
| `bgtasks` (`bg_tasks.sqlite`) / `longjob` | **P**, `recover()` re-queues; the running subtask restarts, finished ones are kept |
| `schedules`, `timers`, `followups`, `checkins`, `calls`, `memory_end`, `notes_push` reminders, ERI Code sessions (`code.service.recover`) | **P** with startup recovery. In-memory watcher tasks (`code.service.WATCHERS`, `PR_WATCH`, `_RUN_EVENTS`) are re-created by `recover`; SSE viewers (`VIEWERS`, `ATTACHED`) are not |
| `research` / Deep Research live run | follows `turns` (L for the stream); the report job rows are P |

### 2.4 Caches, limiters, locks (all **L**, all harmless unless noted)

Read caches with TTL (`auth._cache`, `spaces._cache`, `brain._PERSONA/_INTEG`, `messaging._CACHE`,
`services_app` caches, `forge_view`, `project_folders` lists/texts, `model_registry`, MCP tool previews):
cold start costs a few extra upstream calls. Rate limiters (`auth_exchange`, `pairing`, `desktop_login`,
`internal._HITS`, `notes_push._last`, `location._LAST_NOTIFY`, `agenda.routes._LAST_SEND`, `news.routes._LAST`):
a restart resets the window; a repeated push is the worst case. `llm._WAITERS` (priority queue for the
local lane): in-flight waiters die with their turns. `workers._REG` heartbeats: rebuilt.
`ContextVar`s are per task and carry no durable state.

**Small follow-up:** `auth_providers._used` (the single-use cache of login tokens) and
`desktop_login._tickets` (one-time tickets) are in RAM; persisting the first with its expiry is a
separate hardening item, not a session-state problem. Lost tickets just make a sign-in restart.

## 3. Failure frequency and impact (measured)

Numbers from Prometheus (cAdvisor series per container incarnation), the local image list and `git log`.

- **Restarts are deploys, not crashes.** brain-assist incarnations: **8 in the last 24 h, 37 in 7 days,
  199 in 30 days** (about 6.6 per day). In the same 30 days, 203 commits touched `brain-assist/` or `packages/`.
  The seven image tags on 15 Nov alone
  are consistent with that. Caveat: series count is an upper bound of recreations (a relabel would also
  split a series) and `docker events` history was empty, so there is no per-restart reason log.
- **Memory is not (yet) a crash source.** Limit 768 MiB for the whole window; steady RSS ~160 MiB; the
  30-day maximum **RSS is ~296 MiB**, the maximum cAdvisor working set ~721 MiB (it includes page cache, so
  it overstates), and `container_oom_events_total` is **0** over 30 days. Keep an eye on it, no action.
  A restart-policy restart would show as a change inside one series: `changes(container_start_time_seconds)`
  summed over 30 days is **0**, so there were no crash restarts in that period.
- **Downtime per restart.** compose stops the old container before it starts the new one, so the outage is
  the stop time (up to the 45 s grace when something holds the process) plus startup (healthcheck
  `start-period` 10 s). The client's 20 s reconnect window (`reconnectWindowMs`) therefore covers a fast stop
  but **not** a stop that waits out the grace; this is untested.
- **Impact per restart today, in order of cost:** (1) a chat turn running during the stop either finishes
  inside the drain window or is cut: a turn left `streaming` is shown as `interrupted` and the client's
  re-send runs it again from scratch (`turns.seen()` returns `None` for a failed or restart-interrupted
  turn); (2) a phone-suspended turn dies (3.2); (3) ERI Code SSE streams and API clients (`openai_compat`)
  see a dropped connection; (4) voice sessions: the client retries for 20 s.
- **How often a phone-suspended turn is hit: unknown, not measurable today.** Device-tool timings are not
  stored on the message and the container log is per incarnation. A round-trip lasts seconds; at ~7
  restarts a day, the product with the number of device actions per day is small, but nobody has counted.
  A counter is the first deliverable (Phase 0).

### 3.1 Finding 1: the deploy drain probably does not run when a stream is open

`main._lifespan` runs `turns.drain(TURN_DRAIN_S=30)` in the `finally` after `yield`, i.e. in the ASGI
lifespan shutdown. compose gives `stop_grace_period: 45s`. uvicorn runs the lifespan shutdown **only after
all connections have closed**, and nothing configures `--timeout-graceful-shutdown`.
Reproduction (a 15-line FastAPI app with one SSE route on uvicorn 0.51, a client holding the stream,
SIGTERM): the log shows `Shutting down` / `Waiting for connections to close`, and the process is still
alive 10 s later with the lifespan `finally` not reached. WebSockets are closed by uvicorn at SIGTERM, but
**HTTP streaming responses are waited for**. The routes that stream are ERI Code (long-lived, by design),
`openai_compat` and `work_hub`. So whenever one such stream is open at deploy time the sequence is:
SIGTERM, wait 45 s, SIGKILL, and **none of the shutdown code runs**: no turn drain, no push flush, no
WhatsApp stop. The container's uvicorn is 0.54, so confirm on that version with the same 15 lines before
changing anything. **Confirmed on 0.54.0** (same reproduction): plain `uvicorn` stays at `Waiting for
connections to close` and never reaches the lifespan; with `--timeout-graceful-shutdown 3` uvicorn logs
`Cancel 1 running task(s), timeout graceful shutdown exceeded`, then runs the lifespan shutdown.
Important detail: the `openai_compat` stream (the LiteLLM `eri` alias) runs its turn in a task owned by the
response generator, **not** a detached `TurnRun`, so the flag **cancels** such a turn when the timeout
expires. Today it is cancelled anyway by the SIGKILL at 45 s, but the flag must be chosen with that in
mind (see (a)).

### 3.2 Finding 2: a suspended turn is bound to its socket, restart or not

`TurnRun.pending = (speaker, on_delta, on_status)` holds the closures of the connection that started the
turn, and `Conn.start` deliberately clears it on a new turn; for the voice clients (`assist`, `car`) a
disconnect is a **barge-in** by contract (`BACKGROUND_CLIENTS` is only `chat` and `api`). Resuming a
voice turn on a new container would therefore be wrong even with perfect state: the user has already
moved on. The realistic scope of a persisted suspension is: **chat/api clients, device actions that are
read-only or idempotent**, resumed after reconnect.

### 3.3 Finding 3: double execution already exists

Because a restart-interrupted chat turn re-runs on the client's re-send with `TurnState.executed`
lost, a side-effecting **server** tool that ran before the cut can run twice. Whether that matters
depends on which tools write outside ERI without a confirm or an approval (`camera_privacy`, uploads and mail send use a confirm card;
`home_control` is restricted by design (SPEC 1.5) but not shown to be confirm-gated here: verify the full list). This hazard is independent of the proposal and gets
worse with any «resume» feature unless tool calls carry an idempotency key.

## 4. Options

Effort is engineering days including tests, for one person. One caveat on (b) and (e): the household has
several users and work-space members, so every record carries the principal and is re-authorised on use.

### (a) Graceful drain and resume hints (no new state)

- `--timeout-graceful-shutdown N` so the lifespan `finally` actually runs. Budget: `N + TURN_DRAIN_S +
  cleanup < stop_grace_period`. Chat turns detach as soon as their sockets close and keep running during
  the N seconds, so a sensible split is N=20, `TURN_DRAIN_S`=15, grace 45 s (or grace 60 s to keep 30 for
  the drain). Streams of `openai_compat` and ERI Code are cut at N: a longer N is a longer outage, a shorter
  one cuts API answers. Decide with the Phase 0 counters. ERI Code sessions survive (`recover()`).
- On shutdown, first mark `ready=false` on `/health` and refuse new `text`/`audio_end` with a retryable
  close code (1012; check that the Kotlin client treats it as «retry», it retries on any close today) so clients reconnect to the new container instead of starting a turn that dies.
- For every suspended turn at shutdown, write its **note** into the history (what was requested and which
  device actions were pending) for chat clients too (today `note_interrupted` skips background clients):
  the user and the model both see «interrupted at the phone step, not executed».
- Persist the streamed text of a turn incrementally (every N seconds) so `interrupted` shows partial text.
- Add `turn_state.error="interrupted"` handling in the apps: offer «retry» instead of silent re-send.
- Complexity low; risk very low (no new persistence). Effort **1.5-2 days**. Fixes finding 1 and most of the
  user-visible damage. Does nothing for a hard kill (OOM, SIGKILL, host reboot).

### (b) Persist only the suspended-turn record (SQLite, narrow)

A table `suspended_turns` in the existing data volume (WAL, 0600, same pattern as `ops_approvals.sqlite`),
one row per suspension: `turn_id`, `conversation_id`, `user_id`/`person`, `space`, `agent_id`, `model`,
`step`, `awaiting` (call id to `{name,args}`), `messages`, `expires_at`. On `action_result` with no
in-RAM `pending`, look the row up, **claim it atomically** (`DELETE ... RETURNING` or a status flip in one
transaction, replacing the in-RAM `run.acted` dedupe: exactly-once), rebuild the context and call
`resume_turn`.

What is serialisable (checked field by field on `TurnState` and `ToolContext`; pickling is the wrong tool
because they hold closures, tasks, images and the principal):

- **JSON-safe, store:** `messages` (OpenAI-format; cap and strip image bytes to references),
  `awaiting`/`results`/`executed`, `step`, `turn_id`, `model`, `client`, `user_compact`, `input_kind`,
  `mode`, `sampling`, `template_kwargs`, `steps` (the timeline, re-built from its dicts), `timings`.
- **Rebuild, never store:** `ctx` (re-created from principal + space + conversation + agent id the same
  way `start_turn` builds it: `extra_tools`, `project`, `sources`, `emit`, folders), `route`, `tools`,
  `binding` (from the conversation), `agent` (from `agent_id`).
- **Drop on purpose:** `user_image` bytes, `ctx.here` (SPEC §40 keeps coordinates out of session and
  history; a `current_location` suspension is simply not resumable), `ctx.images`, anything wrapped as
  untrusted tool output beyond its stored form.

Risks. **Double execution:** a device action may already have run on the phone when the container died,
with the result sent to a dead socket; the phone resends the result (it retries), and the claim makes the
resume happen once (the phone's retry in `ws.py` today is on the **same** socket; whether the app resends
the result after reconnecting to a new container is untested and part of the chaos test), but the model may also re-request the action: give each device call an idempotency key
(`turn_id:call_id`) and have the phone dedupe. **Privacy:** `messages` contain the user's text and tool
results (mail, notes, location-adjacent data); the row is as sensitive as the history it summarises, so:
same volume permissions, TTL minutes, not days (no server-side device-action timeout exists today: (b) must define one), purged at start and by the
sweeper, never copied into backups' long-term set, no secrets (tokens come from the principal, never the
row), and listed in the privacy guard. **Consistency:** the principal may have lost access (space left,
token revoked) between suspension and resume: re-authorise on resume, as `get_session` does.
Changes in `orchestrator.py`: split `TurnState` into `to_record()`/`from_record()`, write in the branch
at `sess.pending = st` (line ~1926), read in `resume_turn` when `sess.pending is None`; in `ws.py` allow
`action_result` with no `run.pending` for background clients; the stream attaches via `turns.attach`.
Effort **4-5 days**, plus a chaos test. Benefit limited by 3.2: it only helps chat/api clients in the
seconds of a phone round-trip. **Do it only if the Phase 0 counter shows it is hit.**

### (c) Full multi-worker with a shared store and sticky WebSockets

Needs (b) generalised to the whole `Session`, plus a leader election for the ~20 background workers,
cross-process locks for every JSON store, shared invalidation of the TTL caches, sticky routing for the
WebSocket and SSE (a `turn` is bound to its connection) and a coherent `turns._RUNS` registry. Effort
**3-5 weeks**, high risk of subtle double-firing (reminders, pushes, schedules) with no user gain on a
single-household install at 0.1 % CPU. **Not worth doing.**

### (d) Two containers behind the reverse proxy with rolling restart

Same obstacles as (c), plus the leader problem on the sqlite files and the webhook port. A rolling restart
only helps if a session can move between containers, which is (c). **Not worth doing.**

### (e) Better: make a restart cheap instead of invisible

1. **Idle-aware deploys.** Deploys are ~6-7 a day (merges that touch only the apps already build no
   brain-assist image). The deploy script asks `/health` for `active_turns == 0` (a new field, from `turns._RUNS` and
   `Session.pending`) and waits up to N seconds before recreating. Effort 0.5 day, removes most hits by
   construction, for the common case of a quiet moment, a timeout then forces the deploy.
2. **Make resend idempotent.** Put a per-call idempotency key on server tools that write outside ERI and
   record `executed` calls in the history note; a re-run turn then skips them. Effort 2 days. Fixes 3.3.
3. **Cap memory.** Find the 721 MiB peak; raise the limit or bound attachments/images in `TurnState`.
   A hard OOM bypasses every graceful path.
4. **Measure the loop.** Add a loop-lag gauge and move the synchronous sqlite calls on hot paths
   (`history`, `approvals`) to `asyncio.to_thread` only if lag shows it. The same data answers the
   «one worker caps the loop» claim.

## 5. Recommendation

**Phase 0 (about 3 days, ship first):** (e1) idle-aware deploy; (a) `--timeout-graceful-shutdown`
(reproduced on 0.54, see 3.1), 1012 close and a retryable refusal while draining, history note for
suspended chat turns; counters: `suspended_turns_total`, `suspended_turns_lost_at_shutdown`,
`action_result_without_pending_total`, loop lag, working-set peak; one log line at shutdown listing the
in-flight turns and open streams.
**Phase 1 (about 2 days):** idempotency keys on side-effecting server tools and device calls; stop
the `seen()` resend from re-running executed work.
**Phase 2 (4-5 days, only if the Phase 0 counters show `action_result_without_pending_total` above, say,
one per week):** option (b), chat/api clients only, SQLite, TTL minutes.
**Phase 3 (small):** persist the single-use login-token cache (separate hardening ticket).

**Acceptance tests.**
1. Unit: `to_record()`/`from_record()` round-trip; a record with `user_image` or `here` set drops them;
   an expired record is not resumable; a second `action_result` for the same call is ignored (exactly once).
2. Integration: with an SSE stream open, SIGTERM stops the process in under the grace period and the
   shutdown log line appears (the test that fails today).
3. **Chaos test:** start a chat turn that suspends on a device action (fake phone), `kill -9` the
   container, start it, reconnect with the same session and conversation, send the `action_result`:
   expected, one resumed turn, the device action recorded once, an `interrupted` note if the record was
   expired, and no second execution of any server tool (counted by a fake tool with a side-effect counter).
   Variant with `SIGTERM` during a long streaming turn: the answer is recorded, the push is sent once.
4. Soak: 50 restarts in a loop during synthetic turns; zero duplicate pushes, zero stuck `streaming` rows.

**What is NOT worth doing.** Multi-worker or two containers (2.1: the cost is the background workers and
file locks, the gain is nothing the person can feel); Postgres or UNLOGGED tables (no driver, wrong
network boundary, and the data volume's sqlite pattern already fits); persisting the whole `Session`
(it is rebuilt from the history, which is the source of truth); resuming voice (`assist`/`car`) turns
(a disconnect is a barge-in by design); pickling `TurnState`; persisting the caches, rate limiters and
`busy_offer._ISSUED` (their loss is documented-safe).

## 6. What to measure first

Restarts per day and their reason (a one-line shutdown log with `active_turns`, `open_streams`,
`suspended`); count of device actions and `action_result.unexpected` per week; working-set peak versus
the 768 MiB limit; event-loop lag p99 and the longest synchronous sqlite call; number of turns re-run
after `interrupted` and which server tools they re-executed.
