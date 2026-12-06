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
