## 142. Context fit for ERI Chat (branch `fix/chat-context-fit`)

The rules of §141, applied to the chat orchestrator. Most were already there (§34: the budget is calibrated on the
provider's `usage.prompt_tokens`, condensation runs before the threshold with an input capped at
`CONTEXT_CONDENSE_INPUT_CHARS`, every tool result is capped centrally by `TOOL_OUTPUT_MAX_CHARS`, one image in the
prompt, a failed condensation backs off). Before this, nothing in the production history store showed a chat overflow
(no condensation failure, highest share of the window used about a quarter). What was missing:

- **Safety margin.** `window_for` gives the configured window (the backend's real n_ctx, from `CONTEXT_WINDOWS`,
  LiteLLM `max_input_tokens`, the registry or the default, capped by `CONTEXT_MAX_TOKENS`) minus `CONTEXT_MARGIN`
  (default 15%, fraction or percentage, at most 50%); the source says `+margin`. Paid / cloud models (registry `paid`) use
  `CONTEXT_MAX_TOKENS_CLOUD` (262 144) as cap and `CONTEXT_MARGIN_CLOUD` (default 0: a provider's window is real, no
  shared slots) instead; with the 80 % trigger a cloud model condenses at ~210k tokens, a local one at 80 % of its
  usable window. ERI Code does not use `window_for`: it takes `context_window` from the provider/registry row. The owner sets those figures to the
  backend's `--ctx-size` and lets the margin do the rest (other slots of `--parallel N --kv-unified` share the cache).
- **A context-exceeded answer is recognized.** `llm.chat`/`chat_stream` give `llm.context` (instead of `llm.error`)
  when LiteLLM answers that the request does not fit, and an error event in the middle of a stream (llama.cpp's
  «Context size has been exceeded.» arrives that way) raises instead of ending as an empty answer.
- **Shrink, then retry once.** On `llm.context` at a step, once per turn (`_context_retry`): the real size in the
  error («request (N tokens)») calibrates the estimate for the next turns; this turn's tool results are cut to 2 000
  characters and images in the prompt replaced by a placeholder (`context.shrink_turn`); with nothing to cut, the
  earlier turns are condensed now (`fit(force=True)`) and the prompt rebuilt; a full shared KV cache with nothing to
  cut gets one retry after 3 s. The step is not counted twice. A second refusal, nothing to make smaller, or text
  already streamed to the person: the turn ends with `llm.context` and «Il contesto della conversazione è pieno …:
  scrivi /compatta … oppure apri una nuova conversazione». The same request is never sent again.

Tests: `brain-assist/tests/test_context_exceeded.py` (margin, recognition, mid-stream error, `shrink_turn`, retry
after cutting, after condensing, KV-full pause, no loop on a second refusal, the message). `tests/conftest.py` sets
`CONTEXT_MARGIN=0` so the existing window arithmetic stays as written.

