## 374. OpenRouter: privacy and routing preferences of the paid models (2026-11-18, branch `feat/openrouter-privacy`)

brain-assist reaches OpenRouter through LiteLLM (§25.15, §73) and used to send no privacy parameter at all: whatever
OpenRouter's account default was applied. Measured by the owner on 8 OpenRouter models, passing `extra_body={"provider":
{...}}` through LiteLLM: `{"data_collection":"deny"}` works on all 8; adding `"zdr": true` works on 5 and answers
404 «No endpoints found matching your data policy (Zero data retention)» on 3 (`z-ai/glm-5.3-prime`,
`qwen/qwen3.8-omni-flash`, `qwen/qwen3.8-max-prime`, served only by Alibaba).

### 374.1 What is sent

For a paid model of an **OpenRouter** key only, `llm._payload` adds the top-level `provider` object to the chat request
(the same shape `extra_body` produces; LiteLLM forwards it as is). Per request, not per LiteLLM deployment: a
deployment parameter would mean re-registering the deployments, which resets LiteLLM's budget window (§373.3).

| switch | default | env (global) | per key (dashboard) | sent |
|---|---|---|---|---|
| Exclude providers that keep or train on data | on | `PAID_OPENROUTER_DATA_COLLECTION=deny\|allow` | yes | `data_collection: "deny"` (`allow` = OpenRouter's own default: nothing sent) |
| Only zero-retention providers (ZDR) | off | `PAID_OPENROUTER_ZDR=off\|on` | yes | `zdr: true` |

The key's stored choice overrides the env; the env overrides the built-in default. Anthropic, OpenAI, Gemini and local
models are never touched.

### 374.2 Extending it

`paid_providers.provider_prefs` (JSON) holds the key's preferences; `paid_models.PROVIDER_PREF_KEYS` is the whitelist
with one validator per key: `data_collection`, `zdr`, `only`, `ignore`, `order`, `allow_fallbacks`. Anything else, or a
value that fails its validator, is discarded (`clean_provider_prefs`), never forwarded. Only the first two have a
switch today; the others are read from the column when someone sets it (no UI yet), so a future screen choosing the
provider or the region (`only` / `order`) needs no change to the request path. Not implemented, on purpose: that UI,
and a base URL for OpenRouter's EU routing (`eu.openrouter.ai`).

### 374.3 The refusal

OpenRouter answers 404 «No endpoints found matching your data policy». `llm._http_error` maps it, in chat and in
stream, to the stable code `models.no_private_endpoint` with a message in it / en / fr («Nessun provider di questo
modello rispetta la politica di zero retention: scegli un altro modello o disattiva ZDR»); never the provider's text.
With ZDR on, the model is remembered as blocked in memory (`paid_models._policy_blocked`): the dashboard shows «not
available with ZDR» under it (`zdr_blocked` in the model row, only while the key's ZDR is on). It is cleared by the next
successful call of the model and when the key's switches change. No probe calls: they cost money, so the warning
appears after the first refusal.

### 374.4 Dashboard and log

Models > an OpenRouter key: the two checkboxes («Escludi provider che conservano o addestrano sui dati», «Solo provider
con zero retention (ZDR)»), `PATCH /v1/models/paid/providers/{id}/privacy` `{deny?, zdr?}` (owner / space manager, web
only). The provider that served a request is logged (`paid model … served by provider X`) when the response carries
OpenRouter's `provider` field and LiteLLM passes it through. Spend caps and who may use which model are untouched.

### 374.5 What this does NOT do

`data_collection=deny` and `zdr` are about what the provider does with the data, **not where the host is**. Alibaba and
Z.AI are Chinese providers and can still serve a request that passes both. Choosing the region needs OpenRouter's
in-region (EU) routing, which is a Business-plan feature to be verified: future work (§374.2).

### 374.6 Tests

`brain-assist/tests/test_paid_openrouter_privacy.py`: deny by default, ZDR on, env and per-key override, whitelist
and validators, other providers and local models unchanged, the 404 mapped in chat and stream (it/en), remembered only
with ZDR on, cleared by a success, the served-by log. Dashboard: `mem0-dashboard/tests/paid-models.test.mjs`.
