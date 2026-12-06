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
