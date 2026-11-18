## 371. The `eri` CLI relay meters paid models (2026-11-16, branch `fix/cli-relay-spend`)

Closes the finding of the CLI design (`docs/design/2026-11-16-eri-cli-sync-remote-and-integration.md`): `/v1/code/llm/v1/chat/completions`
checked the budget of a paid (API) model and recorded nothing, so CLI use escaped the §200 monthly budgets. This is the first of the phase-2 CLI changes.

**What is metered.** Every call of a paid model through the relay, with the same ledger (`paid_usage`) and the same person as the other paths
(`model_registry.caller(p)[0]`, so a member of a shared key (§200) is charged on their own share):

- **Before the call**: `paid_models.ensure_budget` (the key's monthly cap and the person's per-person cap) → `402 code.budget_exceeded`,
  nothing reaches the provider. On top of it, calls **in flight** are reserved (estimated input + the output cap, at the registry price): a burst
  of parallel calls cannot all pass a check none of them has been charged for. A reservation nobody released (a leak) is forgotten after 30 min; the holder of the call is the only one that records it, so a long stream is never charged twice. The reservations live in one process: they are not shared across workers.
- **Bounded by the registry, not by the client**: `n` is dropped (one choice), `max_tokens`/`max_completion_tokens` are capped at the model's `max_tokens`
  (set when absent), and streaming calls get `stream_options.include_usage=true` whatever the client sent.
- **After the call**: `usage` from the provider's JSON answer, or from the last SSE chunk of a stream (read while it passes through; the bytes are
  forwarded unchanged), recorded with `source=cli` and `ref` = the CLI's egress session id. The budget is checked again after recording; the call
  that crosses the cap is charged in full and the next one is refused.
- **No usage came back** (stream cut, no `usage` chunk, client gone, JSON without usage; also a `usage` that arrived before the answer was complete: the provider's input figure and the larger output figure are kept): recorded as an **estimate**, `source=cli_estimated`,
  deliberately high (3 chars per token; an inline image counts 1600 tokens; output from the streamed characters), never as zero.
- **Failures**: a timeout or a read error after the request left is estimated (input only if nothing was read); a refused or failed connection, and a
  provider answer 400/401/403/404/422/429/500/502/503 (refused before generating), cost nothing. **408 and 504** (the gateway gave up while the provider may have kept going) are estimated, input only. A client that disconnects mid-stream is recorded by the stream's `finally`.

**Ledger.** Same person and same checks as ERI Code's own start (`model_registry.caller`), so a member of a shared key is charged on their own share. The CLI has no project: a work space's project budget (§106) is not applied to relay calls.

Local models are untouched (no metering, no `stream_options`). Nothing of a prompt or an answer is stored or logged. Tests: `tests/test_code_cli_spend.py`
(fake provider; streamed, JSON, no-usage, cut stream, timeout, refusal, budget before/after, in-flight reservation, shared-key share, isolation, canary
for keys and tokens in the answers and logs). Not verified: a real provider (usage field of Anthropic/OpenRouter through LiteLLM with
`include_usage`). Known limit: the estimate ignores provider-side cache discounts, as the other paths do.
