## 200. Shared API keys: one key for several people, a monthly budget per person (2026-11-15, branch `feat/shared-keys`)

Extends §73 (bring your own key) and §25.15 (paid models, budgets). Before: a key and its models belonged to the
scope that added them and only that scope saw them, so a second person needed a key of their own.

- **Sharing** is a property of the **provider** (the key), never of a single model, and an **explicit opt-in**: a key is
  private until an administrator shares it. Columns `paid_providers.shared_with` (NULL = private; JSON `"all"` or a list of
  user ids) and `per_user_budget` (NULL = no per-person cap), in the provider's currency.
- **Who sets it**: an **administrator** (`authz.is_admin`), from the dashboard identity (web-only, like adding a key), on a
  **Personal** key. A work space's key cannot be shared (422 `models.share_personal_only`), and a shared key is never
  usable inside a work space (the §73 rule «a space never runs on a personal key» holds both ways: `may_use` needs
  `scope == person`). Non-administrator: 403 `models.share_admin_only`. People are validated against the user registry
  (active, human, not the owner): else 422 `models.share_unknown_person`.
- **API**: `PUT /v1/models/paid/providers/{pid}/sharing` `{shared_with: null | "all" | [user ids],
  per_user_monthly_budget?: number > 0}` (`null`/`[]` makes it private again and clears the budget; sharing applies at once,
  an unshared model disappears from the registry and `chat_model_ok`). `GET /v1/models/paid` gains `can_share`, `people`
  (the pickable users, administrators only), per provider `shared_with` (`"all"` or the list), `per_user_monthly_budget`,
  `spent_by_person` (this month), and, for any person, `shared_with_me`: `[{id, kind, label, owner, currency,
  per_user_monthly_budget, spent_month (the caller's own), models[{id, label, uses, enabled}]}]` — **no key, no `key_hint`**.
  A person who may not add keys (`MODEL_BYOK=owners`) still gets `shared_with_me` (the grant is the permission; only
  `MODEL_BYOK=off` switches sharing off). `GET /v1/models/paid/usage` gains `shared_with_me` (the caller's month per shared
  key) and `by_person` (for the key owner: each shared key with every person's month). A member only ever sees their own spend.
- **Use**: a shared model is a normal paid BYOK model for the people it is shared with: `visible()` lists it with
  `key: "shared"`, `may_use`, `chat_model_ok`, `resolve_code`, the advisor and the second opinion accept it. The key stays
  encrypted exactly as before (Fernet + LiteLLM deployment); a member's request never carries it.
- **Budgets**: `paid_models.ensure_budget(model_id, person)` checks, in order, the provider's monthly budget (unchanged, the
  overall cap for everybody including the owner) and then, for a Personal key shared with `person`, that person's month on that
  key against `per_user_budget` (`paid_usage` summed by `user_id` and `provider_id`, from the 1st of the month). Both raise
  402 `models.budget_exceeded` (`code.budget_exceeded` in ERI Code); the message names whose budget: «monthly budget of
  <key> used up» (the key) or «your monthly budget on <key> used up» (the person). The key's owner has no per-person cap.
  `person` is the id `record()` writes for the same call (the speaker, never the shared group: chat `speaker or user_id`, Code
  `payer(r)` / `caller(p)`); every call site passes it and `tests/test_shared_keys.py` fails on a one-argument call.
  The per-deployment budget in LiteLLM is the provider's only (LiteLLM does not know people).
- **Busy offer (§198)**: `busy_offer.permitted` asks `chat_model_ok` first, so a `BUSY_FALLBACK_MODEL` shared with the person
  needs no `BUSY_FALLBACK_USERS`; the list stays as a legacy bypass. The per-person budget applies to both.
- **Limits**: unsharing hides the model at the next model selection, but an ERI Code session already running on it keeps its
  model until it ends or is changed (only budgets are re-checked per message). A shared key is budgeted in EUR or USD as its
  provider is; amounts are the estimated cost from the registry price (§25.15), not the provider's invoice.
- **Dashboard** (Impostazioni → I miei modelli): on each personal key, administrators get «Condividi questa chiave» (only me /
  everybody / chosen people, budget per person, this month's spend per person); every person gets «Condivisi con te» with their own
  month against their own budget. nginx allowlist: `paid/providers/{id}/sharing`.
- Tests: `brain-assist/tests/test_shared_keys.py`; dashboard `paid-models.test.mjs`, `assist-allowlist.test.mjs`.

