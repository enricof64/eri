## 285. Paid models: the chat key reaches every paid model (access group), health and short errors (2026-11-16, branch `fix/paid-models-key-access`)

A paid model added from the dashboard was registered in LiteLLM (`POST /model/new`, §25.15) but brain-assist's
own virtual key (`LITELLM_KEY`) carries an explicit `models` allowlist, so LiteLLM answered `403 … not
available for this API key` and the raw JSON reached the chat. Nothing touched the key when a model was added.

### 285.1 Contract

- **Access group, not a list per model.** Every paid deployment is registered with
  `model_info.access_groups = ["eri-paid"]` (`PAID_ACCESS_GROUP` to rename) and the chat key is granted that GROUP
  once (`/key/info` then `/key/update`, serialized by a lock; only ever appends; never writes an empty list, which
  on LiteLLM means every model; a key with no list is left alone, it already reaches everything). New models need no
  key edit; the tag lives in LiteLLM's database and survives restarts. (LiteLLM docs, model access groups; the
  PATCH `/model/{id}/update` used for old deployments is unverified on this LiteLLM version: if it refuses, the
  deployment is re-registered from our store, which holds price and key, NEW first and the old one deleted
  after, at most once per deployment per process: a new deployment id may reset LiteLLM's per-deployment budget
  window, so a LiteLLM that does not keep `access_groups` is reported in the health view, never looped on.)
  The chat key reads itself (`/key/info` without `key`, the secret never in a URL) and is updated by the admin
  key. **Not covered:** ERI Code's egress proxy uses its own key (`CODE_LLM_KEY`); if that key has a `models`
  allowlist, add the group `eri-paid` to it once (LiteLLM UI or `/key/update`).
- **Who may ask is unchanged.** The group widens what the KEY may call, not who may ask: every path (chat
  `_explicit_model_ok`/`chat_model_ok`, Code relay `/v1/code/llm/v1`, advisor `chat_model_ok`, maps: the space's
  own provider rows) still checks `may_use` (owner
  scope, sharing) and `ensure_budget` before forwarding.
- **Self-heal.** `paid_models.reconcile()` (group on old deployments, group on the key) runs at startup (+20 s),
  hourly, when the Models page loads (throttled to once a minute) and on `POST /v1/models/paid/reconcile`. It logs
  counts only.
- **Health.** `GET /v1/models/paid/health` (web identity, manager of the scope): per model `registered`
  (admin `/model/info`), `key_allowed` (`GET /v1/models` asked WITH THE CHAT KEY: the admin key sees everything and
  cannot tell a 403), `last_error`, `last_call_error` (status and time of the last refusal). No keys, no URLs.
  Settings → Models shows a line per model and a «Check access and repair» button when something is denied.
- **Errors.** A LiteLLM 401/403/404, or a 400 that says «not available for this API key / invalid model name», is
  `llm.model_unavailable` with a short localized text (`user_texts`: it/en/fr) that points to Settings → Models;
  any other LiteLLM refusal is `llm.error` with «error NNN». The provider's text is logged (200 chars), never sent.
  A context overflow keeps its body (the budget calibrates from it, §142). A failing admin key on add is
  `models.litellm_admin`.

### 285.2 Tests and what is verified

`tests/test_paid_key_access.py` against a stateful in-process LiteLLM stub (deployments with groups, a key with a
list, `/v1/models` that expands groups): add tags and grants once, empty list untouched, reconcile after a key
reset and for old deployments, PATCH refused falls back to re-registering, concurrent grants, failing admin key,
key update refused is visible, health is web/manager only, B cannot use A's model, 403/400/429 mapping (it/en,
stream and non-stream). NOT verified on a real LiteLLM: that `/v1/models` expands group names for a key, and the
PATCH partial update; the first reconcile in production tells (`paid models access:` log line, health view).
