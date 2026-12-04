## 38. Harness robustness: tool arguments, supervised workers, deep health (2026-10-13, branch `fix/harness-robustness`)

From the harness review of 2026-10-13 (items #1 and #2, latent bugs B1–B7, B9, B11, B12).

### 38.1 Tool-call arguments and `finish_reason` (B1)

- `llm.chat` / `llm.chat_stream` return the provider's `finish_reason`.
- A tool call whose `arguments` are not a JSON object is **never run** (before: run with `{}`).
  The model gets a structured tool result and calls again:
  `{"ok": false, "error": "invalid_arguments", "tool", "detail", "truncated", "executed": false, "message"}`.
  The broken string is replaced by `{}` in the history sent back to the provider (llama.cpp
  re-parses it). A phone action with broken arguments is answered the same way and never
  reaches the phone. Tool log: `source=invalid_args`, `err=args.invalid|args.truncated`.
- `finish_reason=length`: logged, `timings.truncated` counts it, the step's `timings.llm[]`
  entry has `finish_reason: "length"`, and the **next** step gets twice the `max_tokens` (capped).
  Valid calls of the same step still run.
- `max_tokens` of a step that offers tools: at least `LLM_MAX_TOKENS_TOOLS`. The final,
  tool-less step keeps `LLM_MAX_TOKENS`.

| Env | Default | Meaning |
|---|---|---|
| `LLM_MAX_TOKENS` | 1024 (350 until §841) | step without tools (final answer) |
| `LLM_MAX_TOKENS_TOOLS` | 2048 (1024 until §841) | floor when tools are offered (the artifact tool keeps its own, larger floor) |
| `LLM_MAX_TOKENS_RETRY_CAP` | 4096 | ceiling of the doubled budget after a truncated step |

### 38.2 Supervised workers and heartbeats

`assist/workers.py`: every background loop is started with `workers.supervise(name, loop,
stale_after, critical)`. The loop still catches its errors per iteration; if it nevertheless
returns or raises, the supervisor logs it and restarts it with backoff (1 s → 5 min). Each
iteration calls `workers.beat(name)`. Cancelling (lifespan shutdown) removes the worker.

| Worker | Critical | Stale after |
|---|---|---|
| `scheduler` | yes | `SCHEDULES_MAX_RUNTIME_S` + 180 s |
| `approvals` | yes | 120 s |
| `timers` | yes | 180 s |
| `checkins` | yes | 3 × tick + 300 s |
| `whatsapp.poll` | yes | 180 s |
| `whatsapp.monitor` | no | 3 × `health_interval_s` + 60 s |
| `bgtasks` | no | `max(BG_BUDGET_S, RESEARCH_BUDGET_S + 120)` + 180 s |
| `calls` | no | 3600 s |
| `memory_end` | no | 3 × sweep interval + 900 s |
| `tasks_shared` | no | 900 s |

Also fixed: `store.next_due()` of the scheduler is inside the try (B2); the WhatsApp poll
catches any exception, not only `BridgeError`, and a malformed `seq` no longer raises (B3);
the ERI Code watcher reads its row inside the try. The cron-driven jobs (briefing, birthdays,
mail) already run through `jobs.run`, which records every failure; their pings stay with
Healthchecks (§ P9).

### 38.3 `GET /health/deep`

`/health` stays static and instant (Docker healthcheck). `/health/deep` (no auth, no personal
data) reports:

- `workers`: per worker `alive`, `critical`, `last_beat_age_s`, `stale_after_s`, `stale`,
  `restarts`, `last_error` (exception class only);
- `checks`: `db.history` and `db.background` (`SELECT 1`, in a thread, 3 s timeout), `data`
  (a write in the data directory), `llm` (`GET $LITELLM_BASE/models`, any status < 500 is up,
  cached 20 s);
- `status`: `ok`, `degraded` (a non-critical worker stale, or LiteLLM down) or `fail`
  (a critical worker stale or dead, a database or `/data` failing). HTTP 503 only for `fail`.
  `HEALTH_LLM_CRITICAL=1` makes LiteLLM down a `fail`.

Monitoring (deploy, not in this repository): add `http://brain-assist:8000/health/deep` to the
Prometheus blackbox `http_2xx` targets (alert on `probe_success == 0` for 3 minutes), or a
Healthchecks pinger that curls it and pings `/fail` on non-2xx. Keep the Docker healthcheck on
`/health`: a stale worker must alert, not restart the container in a loop.

### 38.4 Latent bugs

- **B4** wa-bridge restart: the bridge now sends a `boot` id (per process) in `/health` and
  `/messages`; brain-assist passes it back (`/messages?after=N&boot=…`). An `after` from
  another boot, or beyond the bridge's counter, acknowledges nothing. brain-assist resyncs its
  cursor when the boot changes, when an older bridge returns seqs at or below the cursor, or
  when `/health.last_seq` is below it (`stats.resyncs`).
- **B5** an approval outcome arriving while a turn runs in the same chat is queued
  (`turns.after_turn`) and continues the chat when that turn finishes.
- **B6** at startup, approvals still `approved` (execution interrupted by a restart) become
  `failed` with «esito sconosciuto», are never re-executed, and the outcome reaches the owner
  and the chat (older than 30 min: only recorded).
- **B7** MCP: a 400 mentioning the session (Python SDK) re-initialises like a 404;
  `forget_session` also drops the per-user sessions (`<server>|<user>`).
- **B9** a duplicate `action_result` on the WebSocket is ignored instead of starting a second
  resume that failed with 409 and marked a successful turn `error`.
- **B11** background jobs save their outcome before the deliveries: a notify or history error
  no longer leaves them `running`.
- **B12** `/v1/internal/status`: `whatsapp_available` + `whatsapp_user` for the deployment's
  primary user (registry `primary`, else the first owner). The old key
  `whatsapp_available_<name>` (named after one person) is gone.
- Agents: built-in tools outside `CANONICAL` that an agent names explicitly (ERI Health's
  `terapia_pianifica`, `aderenza_terapia`, `terapia_annulla`) are offered to it, after the
  role's block; before, only a channel's `allowed_tools` could offer them.

