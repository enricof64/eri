## 141. Context fit: every ERI Code / `eri` request fits the model's context (branch `fix/code-compaction-fit`)

**Problem (production, ERI Code on Pi).** Long sessions stopped making progress around 106–118k tokens. Three
causes, from the Pi session files, the runner's events and the llama-server log:

1. **The compaction could not succeed.** Pi's summary call has `max_tokens = 0.8 × reserveTokens` (13 107 with the
   default 16 384). It ran on the session's thinking model, and the server may reason up to its own budget (8 192)
   before writing; the iterative summary, re-emitted whole at every compaction and carrying Pi's cumulative
   `<read-files>` list, had grown to ~38k characters. The answer hit the cap (`stopReason: length`), Pi refused the
   partial summary («Summarization failed: generation hit the token cap and the summary is incomplete»), and tried
   again at every turn (~5 minutes each) while the context grew until the answers themselves stopped by length.
2. **The window Pi believed was not the backend's.** The registry default (122 880) was the backend's old
   `--ctx-size`; with `--parallel 2 --kv-unified` the KV cache of both slots is one pool of `--ctx-size` cells. A
   long session (≈108k) plus another slot (≈15k) fills it: llama.cpp fails the decode for **every** slot with
   «Context size has been exceeded.» (HTTP 200 stream, then an error event; LiteLLM relays a 500). Pi does not
   recognize that text as an overflow, so it retried it as a transient 500.
3. **Single requests larger than the context** («request (198 706 tokens) exceeds the available context size»),
   repeated in bursts, came from a batch job on `eri-nothink`, not from ERI Code (separate fix).

**Rule.** The registry's `context_window` is the backend's real `n_ctx` (`MODEL_CONTEXT_WINDOW` when the registry does
not say, default 122 880). Pi is given that minus a safety margin: `effectiveWindow(ctx) = floor(ctx × (1 − margin))`,
never above `ctx`, margin 15% (`CODE_CONTEXT_MARGIN` in the runner, `ERI_CONTEXT_MARGIN` in the CLI, fraction or
percentage, capped at 50%). The ring (`context_usage.window`/`threshold`) uses the same number. Pi's own accounting is
kept: it trusts the provider's `usage` up to the last answer and estimates only what came after (chars/4).

**What the shared layer adds (`eri-pi/core/src/context.ts`, installed by `index.ts` for the CLI and by
`runner/gate.ts` for ERI Code):**

- **Tool results** longer than `ERI_TOOL_RESULT_MAX_CHARS` (default 24 000) are cut at creation, head ⅔ + tail ⅓,
  with a marker telling the model to read the rest in smaller pieces (Pi's chars/4 under-counts dense output: a
  50 KB dump can be 25k+ real tokens).
- **ERI's compaction** (`session_before_compact`): the history to summarize (`messagesToSummarize` +
  `turnPrefixMessages`) is serialized per message and planned in chunks so that
  `answer + prompt overhead (2 048) + previous summary + chunk ≤ window`; the answer gets `max(model.maxTokens, 16 384)`
  capped at a quarter of the window. Chunks are summarized in order, each updating the previous summary. Token
  estimate for sizing: 2.5 chars/token, lowered (down to 1.5) by the session's own usage when there is enough of it.
  Thinking is turned off for that call where the route lets the client choose (`chat_template_kwargs.enable_thinking
  = false`; the egress proxy keeps its own kwargs for routed `~option` ids, the budget allows for reasoning anyway).
  The summary is bounded (1 200 words, 16 000 characters), the previous one goes in without its file lists (they are
  re-appended from the session's file operations, at most 60 each). A capped answer → a shorter one is asked for
  (600, then 300 words); «too big» from the server → re-planned with a denser estimate; a full shared KV cache → one
  retry after 5 s. If the model still cannot write it, a mechanical summary (earlier summary, the person's recent
  requests, a note that older context was dropped) is kept: the compaction never fails for size, the session always
  gets its room back. Pi's `firstKeptEntryId` and `tokensBefore` are unchanged.
- **No blind retry.** «Context size has been exceeded.» on an answer becomes an overflow (Pi: one compaction, then one
  retry) when this session holds at least half of its window; otherwise another slot holds the cache and Pi's
  ordinary backoff retry (2 s, 4 s, 8 s) is right. «exceeds the available context size» is already an overflow for Pi.
  A failed compaction says what to do («/compact o apri una nuova sessione»).

**Runner.** `engine.effective_window` (same rule) for `models.json` and the ring; a model error that says the context
is exceeded gets `error_code: context.exceeded` and a bilingual hint («compatta la sessione o aprine una nuova»), a
compaction that fails for it `compact.context`; the dashboard shows `tab.chat.code.err.context_exceeded` for both.

**Owner configuration (production).** `MODEL_CONTEXT_WINDOW` = the backend's `--ctx-size` in brain-assist; LiteLLM
`model_info.max_input_tokens`/`context_window` = the same number on every alias of that backend. With
`--parallel N --kv-unified` the margin is what leaves room for the other slots; raise it (or drop to `--parallel 1`)
if long Code sessions and chat run together often.

Tests: `eri-pi/core/test/context.test.ts` (window and margin, tool-result cap, KV-full → overflow only for the big
session and never a blind retry, the summary budget always inside the window, chunking, calibration, file lists,
shorter summary on the cap, re-plan on «too big», the mechanical fallback, the failure hint),
`eri-pi/core/test/provider.test.ts`, `code-runner/tests/test_context.py` (window, margin env, `models.json`, error
codes), `brain-assist/tests/test_model_context_window.py`.

