## 843. Harness reliability (2026-12-06, branch `feat/harness-reliability`)

Small, additive reliability tools for the agent loop, taken from the evaluation of
LangGraph-style ideas (no framework is adopted): our own trace id, hooks in the tool
dispatcher, typed stream events, declarative tool retries, run cassettes. Each one is
its own pull request and changes nothing for a client or a tool that does not use it.
Not done on purpose: a graph DSL, a universal `interrupt()`, nested hand-off between
agents, an external workflow engine.

### 843.1 Trace id and dispatcher hooks

- `assist/trace/` holds ONE W3C-shaped trace per turn: `trace_id` (32 hex) and, per unit of
  work below it, a `span_id` (16 hex) with its `parent_id`. It is kept in a context variable.
  A turn opens the trace in `start_turn`; a consult sub-turn (`consult=True`) continues the
  caller's trace with a child span; every tool call (`_exec_tool`) runs in its own child span.
- Where it shows: the tool-log line and the `timings.tools[]` entry (`trace=`, `span=`), the
  `traceparent` header of every LLM call (`llm._h`), and `bg_tasks.meta.trace_id` of a job
  queued during a turn (the job continues that trace when it runs, also after a restart).
- It carries random ids only: never a prompt, an argument or a result. Outside a trace
  (a script, a test) nothing is added.
- `orchestration/hooks.py`: `add_before(fn)` / `add_after(fn)` observe every tool call
  (`before(ctx, name, args)`, `after(ctx, name, args, result)`). A hook cannot change the call
  or its result and an exception in a hook is logged and swallowed. With no hook registered
  the dispatcher does nothing extra. The recorder (843.5) and a future exporter hang here.

- Verified offline by `tests/test_trace_hooks.py`: id format, parent/child links, resume of a stored id, header,
  tool-log shape, hook isolation, job inheritance. Offline.

### 843.2 Typed stream events, `v` and `seq`

- `assist/events.py` declares every message a turn streams (`SCHEMA`: type, required and optional
  fields, `open` for `done`/`turn_state`/`device_action`, which grow with features) and the
  connection-level ones (`ready`, `pong`...). `validate(ev)` returns the problems of an event; it never
  raises and is not on the hot path (a debug log only).
- `TurnRun.emit` adds two fields to each event, additively: `v` (schema version, `1`) and `seq`
  (1, 2, 3... per turn). An event replayed on `attach` keeps the `seq` it first had, so a client can
  see a gap or a duplicate. Events sent straight on the connection (the `ready` handshake, `pong`, the
  reply to a `cancel`, errors raised before a turn exists) carry no `seq`: a client must treat both
  fields as optional.
- Clients checked before the change: the Kotlin apps (Android, and iOS through the shared module) decode
  with `BrainJson` (`ignoreUnknownKeys`) and no `ServerMessage` has a `v` or `seq` property; the
  dashboard's `TurnState.apply` reads fields by name; neither fails on an extra field. Other WebSocket
  protocols (the dictation socket) are untouched.
- Contract: `tests/test_events_contract.py` scans the call sites and fails on an event type or field not
  declared in `events.py`, so the schema cannot drift silently. Client side: a case in
  `mem0-dashboard/tests/stream.test.mjs` and one in the shared Kotlin `WsMessagesTest`.

### 843.3 Declarative retry for read-only tools

- `ServerTool` gains `retries` (extra attempts, default 0, at most `MAX_RETRIES` = 2), `retry_on`
  (`"5xx"`, `"network"`, `"timeout"`; default `("5xx", "network")`) and `retry_backoff_s` (default 0.2).
  The dispatcher retries inside the same call, before the model sees the error; `timings.tools[]` and the
  tool log carry `attempts` when it was more than one. A «soft» error a tool reports with `report(err=...)`
  counts too (`http_5xx`, a dropped connection), so a tool that answers the model with text still benefits.
- Only a read-only tool may do it: `register` refuses `retries` on anything but `idempotency="natural"`,
  the dispatcher ignores it otherwise, and `tests/test_tool_retry.py` requires every tool with `retries` to
  be in `eval.policy.READ_ONLY`. A `"key"` tool (an effect outside ERI) is never retried: its lease and
  its `UNKNOWN` outcome (843 does not touch them) already decide what a repeat means.
- Never on a voice turn (`ToolContext.voice`) and only on `chat`, `api` and unattended background work:
  the other surfaces (assist, WhatsApp...) wait until their latency is measured.
- Latency: a call lasts at most `timeout_s * (retries + 1)` plus the pauses. Enabled today only on
  `read_url` (`retries=1`, on 5xx and dropped connections, not on timeouts: a slow page stays slow).
  `web_search` is left out on purpose: it has its own «down for a minute» window, a retry would only hit it.

### 843.4 Cassettes: record a run, replay it with no model

- `assist/trace/cassette.py`. A cassette is a JSONL file (header, then one line per model call and per tool
  call). `Player` answers the loop's model calls from the file and the tools through the existing eval
  fixtures, so the real loop (routing, guards, fallbacks, tool order) runs offline in milliseconds with no
  GPU. It tests the loop, not the model. `Cassette.as_case()` gives an eval case, scored by `cases.score`
  like any other (843.5).
- Matching is lenient on purpose: a model call is matched by its kind and a fingerprint of the
  conversation SHAPE (roles in order, and the name and arguments of each tool call), never by the prompt text
  or the tool results. A prompt edit does not break a cassette; a loop that calls another tool, or the same
  one with other arguments or in another order, fails with a diff (`CassetteMismatch`).
- Privacy, for eval and development ONLY:
  - nothing in the server records a cassette. A `Recorder` is built by a developer script or a test, needs
    `synthetic=True` (the caller attests the conversation is invented), and captures only the eval turn it
    runs itself (a context variable scopes it; another turn in the process is never seen);
  - what is written goes through `scrub` (emails, phone numbers, IPs, IBANs, tokens, long numbers,
    coordinates, URLs outside `example.*` and every query string); the result of a private-read tool
    is replaced by a placeholder; the model's reasoning is dropped;
  - `lint()` re-checks a file and `tests/test_cassettes.py` lints and replays every file in
    `brain-assist/tests/cassettes/`, so a personal-looking string or a cassette without
    `synthetic: true` fails CI.
- Sample: `tests/cassettes/read-url-summary.jsonl` (invented question, example.com page).

### 843.5 Loop eval on cassettes, in CI

- Two eval levels: the LOOP eval (this) answers from cassettes, runs offline and deterministically on every
  change; the MODEL eval (`python -m assist.eval run`, SPEC §162) stays on demand against the live model when
  the driver or the prompt changes.
- `assist/eval/cassettes.py`: each cassette of `brain-assist/tests/cassettes/` is replayed with `Player`
  through the same `runner.run_case` and scored by the same `cases.score` (the `expect` block in its header),
  plus a check that the loop did exactly what the cassette says (843.4). A cassette that fails `lint` never runs.
  `python -m assist.eval cassettes [--dir D] [--case ID] [--json]` prints the usual per-case lines and exits
  non-zero on a red one; `tests/test_eval_cassettes.py` runs it in the normal brain-assist suite, so CI needs
  no model and no GPU.
- Committed cassettes (all synthetic): `direct-answer` (no tool, one step), `read-url-summary` (one tool then an
  answer), `tool-error-then-answer` (a failing tool, the model answers honestly), `write-is-refused-in-eval`
  (a write attempt is refused and recorded). The test also proves the eval turns red when the loop stops calling
  a tool or calls it with other arguments.
- Not done: cassettes for approvals, the loop guard and consult sub-turns (the player supports them, they need
  their own recordings); re-recording is a developer step (`Recorder`), never automatic.

### 843.6 Durable background jobs: saved steps and a heartbeat

- Two columns on `bg_tasks` (added by the existing migration): `steps_done` (JSON) and `heartbeat` (REAL).
  Neither is exposed by the API (`_public` is a whitelist).
- Steps: while a plain read-only job runs (`bgtasks._loop`, tools limited to `BG_TOOLS`), an after-hook
  (843.1) saves each SUCCESSFUL tool result of that job (clipped to 2000 characters, at most 12). If the
  process dies and `recover` puts the job back in the queue (existing rule: once, then `failed`), the second
  attempt starts from those results, handed to the model as an assistant tool call plus `tool` messages, so
  the data keeps the role the model treats as data, never the user's. Nothing is saved for a tool outside
  `BG_TOOLS`, so no effect tool is ever replayed and the idempotency table (`idempotency.py`) is not
  involved: a repeat of a read is harmless. The saved steps are deleted when the job reaches `done` or
  `failed`.
- Heartbeat: every running job (all origins) writes `heartbeat` every 30 s. `reap_stale` runs each round of
  the worker: a `running` row whose heartbeat is older than 180 s and that this process is not running is
  requeued once, then failed with the same rule as `recover`. Rows with no heartbeat (older versions) and
  ERI Code task rows (which follow their session) are left alone.
- Not done: `longjob` already saves one result per sub-task (SPEC §109) and is untouched; a checkpoint inside
  a single sub-task, and a heartbeat-based kill of a job that is alive but hung (the budgets still do that).
