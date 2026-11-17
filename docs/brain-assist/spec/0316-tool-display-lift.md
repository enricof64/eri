## 316. Tool display lift (2026-11-17, branch `feat/tool-display-lift`)

An MCP/OpenAPI tool server can put a top-level `display` (SPEC §312 `progress_list`) in its JSON
result; the orchestrator lifts it onto the tool step like a native tool's. Approval-executed writes: the card keeps the raw result (`display_of`); only the history note is stubbed. Not done on purpose:
other display types, and lifting from approval-executed writes (the approval card already reads
the raw result with `display_of`).

### 316.1 Contract

- `mcp_client/display.py::lift(res)` runs in `registry._call(lift=True)` (the model-facing read
  path only), BEFORE the result is truncated, on `structuredContent` or a single JSON text part of
  at most 256 KB.
- Validation reuses `approval_batch.clean_progress` (closed status vocabulary, unknown -> `queued`,
  `progress` clamped 0..1, unique ids) plus: markup and control/bidi characters removed, at most 100
  items, zero usable items = invalid. An invalid `display` is ignored: the call never fails, nothing
  is shown raw, and the model's text is left untouched.
- A valid one is reported with `tools.report(display=...)`: it reaches the step (`tool_end`) and the
  history (`StepLog.stored()`).
- The model sees the result with `display` replaced by `{"type":"progress_list","shown_to_person":true,"summary":...}`:
  the list adds no context. Operator note: `docs/operate/tool-display.md`.

### 316.2 Tests and what is verified

`tests/test_openapi.py` (valid, stub, history, invalid, HTML, 150 items, result over the model cap,
size of the stub). Not verified against a real server; the `media-agent` emitter is a separate repo.
