## 194. After a key is saved, pick which of its models to use — the whole catalog, with suggestions (2026-11-15, branch `feat/models-pick-list`)

Owner request: when an API key is added, fetch ALL the provider's models and show a list to tick the ones wanted, so later
updates are easy; from OpenRouter, GLM, DeepSeek, Google and whatever else is useful.

- **The catalog is whole.** `GET /v1/models/paid/providers/{id}/catalog` used to cut the list at 300 in alphabetical
  order: on OpenRouter that hid `z-ai` (GLM) and `x-ai`. It now returns up to 2000 rows, each with `vendor`, `created`,
  `tools` (tool calling, from `supported_parameters`), `free`, and `recommended`.
- **Suggestions.** `recommended_upstreams`: the seeded models of a direct provider (§191.3); for OpenRouter the newest few
  of each favoured vendor (`RECOMMEND_VENDORS`: z-ai 3, deepseek, google, moonshotai, qwen, mistralai 2, x-ai, minimax 1,
  anthropic, openai 2) that are text, priced, not free, tool-capable (ERI Code needs tools), not a variant
  (`:free`, `:batch`, `-preview`, `-image`, `-lite`…). A suggestion only.
- **Selection.** `POST /v1/models/paid/providers/{id}/selection {upstreams}` (dashboard only, the key's owner): the provider's
  models become EXACTLY the ticked ones — missing ones are registered in LiteLLM with the catalog's price, unticked ones are
  removed — idempotent. A model the catalog does not list or does not price is skipped with its reason (`not_in_catalog`,
  `no_price`: never registered at zero); a model without tool support serves chat only. `409 models.too_many` over 80, before
  anything changes. Replies `{added, removed, skipped, models}`.
- **Web (Impostazioni → I miei modelli).** «Scegli modelli» opens a list grouped by vendor with search, filters
  (Tutti / Consigliati / Selezionati), «Spunta i consigliati», badges (consigliato, gratis, solo chat, senza prezzo),
  price and context; Save shows what it will add and remove. It opens by itself right after a key is saved. The one-by-one
  form stays as «Aggiungi modello» for a model the catalog cannot price.
- Tests: `test_models_picklist.py`, `paid-models-pick.test.mjs`.


