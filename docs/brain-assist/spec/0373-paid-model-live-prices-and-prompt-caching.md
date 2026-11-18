## 373. Paid models: live prices and prompt caching (2026-11-18, branch `feat/paid-live-pricing-and-caching`)

Two findings on the BYOK cloud models (§25.15, §73, §200): the price per token stored for a model was typed once and
never touched again (DeepSeek's output was 4.6x too low, MiniMax and GLM obsolete), and every cap and budget was
counted with it, so the spend was under-stated; and brain-assist sent no `cache_control`, so the fixed part of every
request (tool schemas, system prompt, summary) was billed in full each turn.

### 373.1 Live prices

`assist/paid_prices.py`, a supervised worker (`paid_prices`, beats every minute like `context.py` `_windows_loop`,
refreshes every `PAID_PRICES_REFRESH_S`, default 6 h, minimum 600 s; `PAID_PRICES_AUTO=off` leaves only typed prices).
It is idempotent: several processes may run it.

**Which source holds for which provider (honestly):**

| provider | source | nature |
|---|---|---|
| OpenRouter | `https://openrouter.ai/api/v1/models`, `pricing` (prompt, completion, `input_cache_read`, `input_cache_write`) | the provider's own public catalogue |
| Anthropic | LiteLLM's `model_prices_and_context_window.json` (GitHub raw, BerriAI/litellm) | community file, **not** Anthropic's; Anthropic publishes no price API |
| Google Gemini direct | the same file, key `gemini/<model>` | same: not Google's |
| OpenAI | the same file | same |

The LiteLLM file is the best public machine-readable source and is updated within days of a change; it can lag. The
file bundled in the LiteLLM container may be older than the one on GitHub (it lacked the `claude-*-5-5` entries on
2026-11-18), so the worker reads GitHub, not the container.

**Stored per model** (`paid_models`, additive columns): the price in `cost` (the same JSON as before, now with optional
`cache_read_per_mtok` / `cache_write_per_mtok`), `price_source` (`openrouter` | `litellm-file` | `manual` | NULL = typed
when added), `price_updated` (when a source last confirmed it), `price_manual`, `price_pending`, `price_seen`. Nothing
else changes for the readers: the registry, `record`, `work_budget` all read `cost` and so count the live price.

**Rules**
- A manual price (the owner edits the price: `PATCH /v1/models/paid/models/{id}` with `cost`) wins; the worker keeps the
  source's figure in `price_seen` to show beside it. `price_action: "auto"` is the way back (applied at once, no hold).
- Sanity: a change of more than `PAID_PRICES_SANITY_X` (10x) up or down, or a free price against a paid one, is NOT
  applied: it waits in `price_pending`, a WARNING is logged (`needs confirmation`) and the dashboard shows it with
  *Apply it* / *Keep mine* (`price_action: "confirm" | "reject"`).
- Only USD providers are refreshed (the sources quote USD, no exchange rate is applied): a EUR provider keeps its typed
  prices (outcome `skipped`).
- A model the source does not list keeps its stored price, never zero (outcome `not_listed`). A source down changes
  nothing (logged).
- Not applied: the long-prompt tiers some providers have (OpenRouter `overrides`, e.g. Haiku 5.5 above 100k tokens costs
  5x). The base price is used, so a very long prompt is under-counted; set a manual price if that matters.
- The new price goes to LiteLLM's deployment with `PATCH /model/{id}/update` carrying only the price keys of
  `litellm_params` (LiteLLM merges them; the key stays) — never delete + add, which would reset LiteLLM's budget window.
  Best effort: brain-assist's ledger is the authority for the caps either way. Not verified against a live LiteLLM here.
- `POST /v1/models/paid/prices/refresh` (web only) refreshes now.

### 373.2 Cost with the cache

`paid_usage` has `cache_read` and `cache_write`. `cost_of(cost, input, output, cache_read, cache_write)`: `input` is the
WHOLE prompt (LiteLLM's `prompt_tokens` includes the cached tokens: verified in 1.104 `anthropic/chat/transformation.py`
and in the real test below), so plain input = input − read − write. Cache prices: the provider's when the price has
them, else a deliberate upper bound (read = the input price, write = 1.25x it). `paid_models.split_usage` reads a usage
object (`prompt_tokens_details.cached_tokens` / `cache_creation_tokens` / `cache_write_tokens`, or the top-level
`cache_read_input_tokens` / `cache_creation_input_tokens`) and is used by chat turns, second opinions, agent runs,
routines and the CLI relay; ERI Code sessions pass the runner's `cache_read`. Caps and budgets use the same amount.
The hit rate is logged on every call (`prompt cache <model>: read=… write=… (hit …%)`) and per model in
`GET /v1/models/paid/health` (`cache`, since the process started). ERI Code project budgets (`work_budget.record_code_run`) still count cache reads at the input price: an upper bound.

### 373.3 Prompt caching

`assist/prompt_cache.py`, applied in `llm._payload` to paid models only, after every other step, on copies. Per request,
not LiteLLM's per-deployment `cache_control_injection_points` (that needs a re-registration of each deployment, which
resets its budget window, and has no per-key switch). Breakpoints, at most 4, in render order: the last tool schema
(Anthropic direct only), the end of the system prompt, the condensed-conversation summary message, and the last user /
tool message (rolling). An assistant message is never marked (signed thinking blocks go back byte for byte). The
prefix stays byte-identical turn over turn (§1.4); the markers are not part of what the provider hashes.

| provider | what is sent |
|---|---|
| Anthropic direct | `cache_control: {type: ephemeral}` as above (5 minute TTL) |
| OpenRouter, `anthropic/…` models | the same, without the tool marker (LiteLLM passes content-block markers through) |
| OpenRouter, other models (DeepSeek, Google, xAI…) | nothing: their caching is automatic, no parameter needed |
| Gemini direct, OpenAI | nothing: implicit caching. **Never** `cache_control` to Gemini: LiteLLM turns it into a paid `cachedContents` resource |
| local models | nothing, ever |

Switch: on by default; `PAID_PROMPT_CACHE=off` for all, and per key the *Prompt cache* checkbox of the provider in the
Models page (`PATCH /v1/models/paid/providers/{id}/cache`, column `paid_providers.prompt_cache`). Providers with
nothing to send show no checkbox.

### 373.4 Dashboard

Models > paid models: under each model the price source, its date, the cache prices, the source's figure beside a
manual price, a held-back change with its two buttons, *Use the live price*; on the provider the cache checkbox. Italian
and English in the locales.

### 373.5 Tests and what is verified

`brain-assist/tests/test_paid_prices_cache.py` (simulated sources, no network): refresh from OpenRouter and from the
LiteLLM file, unchanged second pass, LiteLLM PATCH body, manual override and the way back, the sanity hold with confirm
and reject, EUR skipped, source down, the worker, `split_usage`, cost with and without cache prices, a budget that
counts the cache, a chat turn that records read/write, marker placement (max 4, no mutation, never an assistant message),
only the providers that need it, the per-key and global switches, local models untouched. `mem0-dashboard/tests/paid-models.test.mjs`
(`priceInfo`).

**Real call (2026-11-18), through LiteLLM, streaming, Haiku 5.5, a ~15.5k-token system block marked, called twice:**
first call `prompt_tokens` 15536, `cache_creation_input_tokens` 15520, `cache_read_input_tokens` 0; second call
`prompt_tokens` 15536, `cache_read_input_tokens` 15520, `cache_creation_input_tokens` 0 (LiteLLM's own cost: 0.0019436 then
0.0001588 USD, matching 1.25x and 0.1x of $0.10/Mtok). Not covered: OpenRouter's Anthropic models and the long-prompt
tier. The test spend is not in the ledger.
