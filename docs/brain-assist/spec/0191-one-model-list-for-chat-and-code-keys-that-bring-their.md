## 191. One model list for Chat and Code, keys that bring their models, a person is never a work scope (2026-11-14, branch `fix/space-poison-and-model-picker`)

Three reports of one evening, one cause each; all three were found in production, not in tests.

### 191.1 ERI Brain «Accesso negato»: a person was learnt as a work scope

`spaces.for_person(who, sid, …)` (an approval's continuation in a work space) builds a Principal whose `user_id` is
the PERSON and runs it through `stub`. The placeholder `SpaceContext` carried that person as its `scope_id`, and `_learn`
stored «enrico → ws_Lavoro» in the process-wide `_scope_space` map. From then on `header_for(["enrico"])` answered
`X-Brain-Space: ws_Lavoro` for every service call naming `user_id=enrico` (Oggi, Agenda, the widget watch, phone-index,
memory search): mem0-api narrowed the service token to the work space and refused the person's own data with 403 —
for the app, the web and the background jobs, until brain-assist restarted. 592 refusals in 28 hours.

- `_learn` learns a scope only if it has the shape of a work scope (`w-…`, `-agents`): `spaces.is_work_scope`.
- `header_for` never attaches a header for an id that is not a work scope, whatever the map holds (two layers: a
  future store that builds a placeholder the same way cannot poison it again).
- Tests: `test_spaces_header_poison.py`.

### 191.2 One model list, named once

The registry listed the same local model three ways («Auto» = the chat's default, «ERI» = Code's executor alias
`locale-1-high`, «ERI (ragiona)» = `eri-high`) and Chat and Code listed different sets. Now:

- the chat's default model is THE local model; Code's executor / planner aliases are its thinking variants
  (`variant_of`, `model_registry.local_variant`: `locale-N-nothink|low|medium|high`) and fold into it in every picker
  (the clients already fold `variant_of` rows); the chat's picker hides them. The defaults the server uses for a new
  session do not change.
- `model_registry.display_name`: «<name> - locale» for a model on the server, «<name> - API» for a paid one
  (`MODEL_SUFFIX_LOCAL` / `MODEL_SUFFIX_API`, an empty value = no suffix). Idempotent. Chat's «Automatico» shows the
  default model's name. The web's and the apps' `pickerText` complete a name that came without it (an older server)
  and never print it twice; the on-device model reads «<name> - telefono».
- The registry is one: `GET /v1/models/registry?use=chat` and `GET /v1/code/models` show the same API models with the
  same names. Tests: `test_models_unified.py`, `models_unified.test.mjs`, `ModelLocationTest`.

### 191.3 A saved API key brings its models

Saving a key created a provider and no model: the pickers list models, so nothing of it showed. `paid_models.SEED_MODELS`
(Anthropic: Opus 5.5, Sonnet 5.5, Haiku 5.5 — only models whose price is known) are registered in LiteLLM when the key
is saved (`POST /v1/models/paid/providers` answers `seeded: [...]`), best effort: a failure never blocks the key.
`POST /v1/models/paid/providers/{id}/seed` does the same for a key saved before (idempotent, web only). Nothing paid is
ever used without an explicit pick and the per-conversation confirmation; the monthly budget still applies.

### 191.4 A config alias LiteLLM no longer serves

`ASSIST_REASONING_PARAMS` still named `qwen3.8-27b`, renamed `locale-1` on 2026-11-12: every chat turn with reasoning on
«Automatico» asked LiteLLM for a model that did not exist (HTTP 400). `alias_check` (read-only `GET /v1/models`) looks
at every alias the settings name — default, deep, `CODE_MODEL`, allowed, the reasoning levels and parameters, the
registry's local models — at startup and every 6 hours, and logs an ERROR naming each one LiteLLM does not serve. An
unreachable LiteLLM says nothing. Tests: `test_alias_check.py`.


