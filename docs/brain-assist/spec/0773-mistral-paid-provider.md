## 773. Mistral as a fifth paid provider (2026-11-30, branch `feat/mistral-paid-provider`)

Mistral (La Plateforme, `https://api.mistral.ai`) is the fifth bring-your-own-key provider of ERI Chat and ERI
Code, next to Anthropic, OpenAI, Google Gemini and OpenRouter (§73). Same rules as the others: API keys only, per
person or per work space, monthly budget per key, one LiteLLM deployment per model. Nothing else changes.

### 773.1 Contract

- Provider kind `mistral`; env override `PAID_MISTRAL_API` (tests and proxies only); keys from
  `https://console.mistral.ai/api-keys`. The key goes as `Authorization: Bearer`, never in a URL.
- LiteLLM deployment: `model = mistral/<upstream>` and `api_key`. No `api_base`: LiteLLM's `mistral/` provider
  already talks to `https://api.mistral.ai` (docs.litellm.ai/docs/providers/mistral, read 2026-11-30).
- Key check and catalog: `GET /v1/models`. The list (`{"object":"list","data":[...]}`) is filtered to base chat
  models (`capabilities.completion_chat`, `type: base`, not archived): no embeddings, OCR, moderation, audio,
  fine-tunes. `capabilities.function_calling` becomes `tools` (ERI Code needs it), `capabilities.reasoning`
  becomes the model's `reasoning` flag (a definite catalogue answer), `max_context_length` the context window.
- Prices: the catalogue has none. `MISTRAL_PRICE_HINTS` prefills the form (`cost.hint`) from
  docs.mistral.ai/inference/pricing read 2026-11-30 (USD per million tokens, standard tier): Large 0.70/2.10,
  Small 0.15/0.60, Codestral 0.30/0.90, Ministral 14B/8B/3B 0.20/0.15/0.10 (in = out). The page names models, not API
  ids, so the `-latest` mapping is a best guess: the person checks before saving. Magistral has no hint (not
  on the page when read). The periodic refresh (`paid_prices`) also looks `mistral/<model>` up in the LiteLLM price
  file, which carries cache prices when it has them.
- Prompt cache: the pricing page lists a lower "cached input" rate for some models (Large 0.07), so caching exists
  and is automatic: there is no marker to send. Like OpenAI and Gemini, `mistral` is NOT in `CACHE_KINDS`
  (no per-key switch, `prompt_cache_supported: false`). Cached tokens would be billed at the full input price by
  `paid_usage` unless the price file gives a cache price: the estimate is then slightly high, never low.
- Reasoning: the level selector sends `reasoning_effort`. LiteLLM honours it only for `magistral-small-2506` and
  `magistral-medium-2506` (it prepends Mistral's recommended thinking system prompt); other models ignore it and
  work normally. Not verified for newer Magistral ids. Tool calling: `function_calling` per model from the
  catalogue (LiteLLM's own table is inconsistent on this point, so the catalogue wins).
- Surfaces: web Settings (kind list and labels, EN/IT), Android `vendorName`. No other static provider list exists
  (iOS and desktop read the server's list).

### 773.2 Tests and what is verified

`brain-assist/tests/test_paid_mistral.py` (fake key, MockTransport), `mem0-dashboard/tests/paid-models.test.mjs`,
`ChatModelsTest`. NOT verified: any real call to Mistral with a real key (catalogue shape, tool calling through
LiteLLM, the exact API ids behind the price hints, which models accept `reasoning_effort`).
