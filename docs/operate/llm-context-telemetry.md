[Index](README.md)

# LLM context telemetry

Answers one question with numbers: what does a model call actually carry, and how much of it does the prompt cache save? It is **off by default** (`LLM_CONTEXT_TELEMETRY=1` turns it on; see [assist-tuning](env/assist-tuning.md#llm-context-telemetry)).

## What is recorded

One row per model call, in `llm_context_calls` of the SQLite file `LLM_CONTEXT_TELEMETRY_DB`, kept 30 days:

| Column | Meaning |
|---|---|
| `lane` | `chat`, `consult` (a specialist agent called by the main assistant) or `crew` |
| `model`, `agent`, `project` | model alias and lowercase slugs (only `a-z 0-9 . _ -`, 40 characters at most) |
| `step` | step of the turn |
| `system_chars` | characters of the system message |
| `tools_chars`, `tools_n` | characters and count of the tool schemas |
| `messages_chars`, `messages_n` | characters and count of the conversation after the system message |
| `tool_result_chars`, `tool_result_n` | the part of the conversation that is tool results |
| `tokens_in`, `tokens_out`, `tokens_cached`, `cache_ratio` | from the provider's usage; ratio is cached over prompt tokens |
| `ms` | duration of the call |

Never recorded: prompt or answer text, tool arguments or outputs, message ids. Tests check that a marker string placed in every part of a call appears nowhere in the row, the metrics or the database. The static/dynamic split of the system message is not measured: only its total.

## Cost and failure

Counting walks the messages once; the row is queued to a background thread that writes batches of up to 50 every 5 seconds. A failure at any point is dropped silently and never reaches the model call.

## Metrics and dashboard

`GET /metrics` gains `assist_llm_ctx_*_total` counters (calls, system/tools/messages/tool-result characters, tokens in/out/cached, milliseconds) labelled by `lane`, `model`, `agent`, `project`. Agent and project keep their first 20 distinct values per process; the rest is `other`.

`deploy/grafana/llm-context-dashboard.json` is a ready dashboard (import it by hand or via file provisioning; it uses a `DS_PROMETHEUS` input). Nothing provisions it automatically.
