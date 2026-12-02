## 73. Cloud models with your own API key, per person and per work space (2026-10-15, branch `feat/byok-cloud-providers`)

Owner decision: optional cloud providers — **Anthropic Claude, Google Gemini, OpenAI** (and
OpenRouter, already there) — with the person's **own API keys**. API keys only: subscription or
OAuth credentials (Claude Pro/Max, ChatGPT Plus, Gemini Advanced) are never accepted and there
is no field for them. Extends §25.15 (`assist/paid_models.py`, `assist/model_registry.py`);
nothing is hard-wired: no key, no model and no price ships with the install.

### 73.1 Who may add keys (`MODEL_BYOK`)

| `MODEL_BYOK` | Who adds and uses their own keys |
|---|---|
| `all` (default) | every person (a dashboard login for adding; any client for using) |
| `owners` | only `MODEL_PAID_USERS` — the behaviour of §25.15 |
| `off` (or any unknown value) | nobody; `/v1/models/paid` answers 403 `models.forbidden` and no BYOK model is listed or accepted |

A service token, a shared account's principal and an unrestricted token never own keys.
Nothing works until the operator configures LiteLLM for it (`LITELLM_ADMIN_KEY`, §25.15);
`GET /v1/models/paid` reports it in `litellm.problem` and the page says so.

### 73.2 Ownership: a person, or a work space

- A provider (one key) and its models belong to **the scope that created them**: the person in
  Personal, the **work scope** in a work space (`X-Brain-Space`, §53). Stored as `owner`; the
  provider also stores `space_id` and `added_by` (additive columns, migrated on open).
- **Only that scope sees and uses them.** In Personal: the person's own models. In a work space:
  the space's models, for every member — and never a member's personal key, so work data never
  goes out on a personal account, nor personal data on the company's.
- In a work space only an **owner or admin** of the space adds or removes its keys and models
  (403 `models.space_manager`); members see the list (without keys) and use the models.
- Another scope's provider or model is `404 models.not_found` (never "forbidden": its existence
  is not disclosed).
- Model ids are `<provider id>/<upstream>` (e.g. `p3f…/claude-sonnet-5-5`), so two people may add
  the same upstream model, each on their own key. Rows created before §73 keep
  `<kind>/<upstream>` and stay their creator's.
- Limits per scope: 8 keys (`409 models.too_many`), 40 models per key.

### 73.3 Providers

| `kind` | Key check / catalog | LiteLLM model | Key page |
|---|---|---|---|
| `anthropic` | `GET /v1/models` (`x-api-key`) | `anthropic/<id>` | console.anthropic.com |
| `openai` | `GET /v1/models` (Bearer) | `openai/<id>` | platform.openai.com |
| `gemini` | `GET /v1beta/models` (**`x-goog-api-key` header**, never `?key=`) | `gemini/<id>` | aistudio.google.com |
| `openrouter` | `GET /api/v1/key`, `/api/v1/models` | `openrouter/<id>` | openrouter.ai |

- The Gemini catalog lists only models with `generateContent` (no embedding/AQA models), with
  `inputTokenLimit` as the context window. Anthropic's catalog gives `max_input_tokens`.
- **Price hints**: Anthropic's catalog carries no price, so `catalog` prefills a known one
  (`cost.hint: true`) for `claude-fable-5-1`, `claude-opus-5-5`, `claude-sonnet-5-5`,
  `claude-haiku-5-5`. A prefill of the form only: the person checks and saves it (the cost is
  still required, §25.15). OpenRouter keeps its own prices; others are typed by the person.
- Base URLs: `PAID_ANTHROPIC_API`, `PAID_OPENAI_API`, `PAID_OPENROUTER_API`, `PAID_GEMINI_API`, `PAID_MISTRAL_API`
  (tests and proxies only).

### 73.4 Routing: still LiteLLM deployments, not per-request keys

LiteLLM can take a client-side `api_key` per request, but only for models configured to accept
it; the key would then travel in every chat request and through the ERI Code egress proxy into
the sandbox's request path. A **deployment per model** (`POST /model/new`, §25.15) keeps the key
in two encrypted stores (Fernet with `MCP_SECRET_KEY` here, LiteLLM's salt key there) and out
of every request. Each deployment carries the provider's `max_budget` (30 days). The egress
proxy already allows a Code session only the models of its token (`code-runner/egress.py`), and
brain-assist checks the owner scope before any turn or session uses a model.

### 73.5 API changes (additive)

- `GET /v1/models/paid` — now open to every person allowed by `MODEL_BYOK`; lists the
  **caller's scope** only; adds `space {id, name} | null`, `limits {providers,
  models_per_provider}`; `can_manage` = dashboard identity and, in a work space, owner/admin.
- `POST /v1/models/paid/providers` — `kind` adds `gemini`; the row adds `space_id`.
- `POST /v1/models/paid/models` — the id is `<provider id>/<upstream>`.
- `GET /v1/models/paid/usage` — the **person's** spend (also in a work space).
- `GET /v1/models/registry?use=chat|code` (and `/v1/code/models`) — BYOK rows add `cloud: true`,
  `vendor` (`anthropic|openai|gemini|openrouter`), `key` (`own` | `space`).
- Errors: `models.space_manager` (403), `models.too_many` (409).
- Keys are never returned: `key_hint` (`…` + last 4) only, as in §25.15.

### 73.6 Spend

Unchanged mechanism (§25.15): every turn and Code run records the person's tokens and the
estimated cost; the provider's `spent_month` adds up every user of the key (all the members, for
a space's key) and is checked against its `monthly_budget` before each paid turn (402).

### 73.7 Privacy

Choosing a cloud model sends **the conversation, the retrieved memories and documents, and the
tool results of that turn** to the provider, under the provider's terms. The clients say it
where the choice is made: the dashboard page «I miei modelli» (and the key form), the model
picker's confirmation before the first cloud turn of a conversation (web and Android), and the
Android picker's footer. Local models stay the default everywhere; nothing is sent to a cloud
provider unless a person picks one of their (or their space's) models explicitly.

### 73.8 Clients

- **Dashboard**: Impostazioni → **I miei modelli** (personal group, every person; moved out of
  «I miei collegamenti»). A scope selector shows Personal and the work spaces the person
  manages (calls carry `X-Brain-Space` for a space). Keys: add (password field, sent once),
  hint, budget bar, remove. Models: from the provider's catalog, price prefilled when known.
- **Android chat** (model picker): cloud rows show the vendor and «chiave dello spazio» when the
  key is the space's; the paid confirmation adds the privacy note; the menu ends with a hint on
  where keys are added (the web page). Keys are not entered on the phone.


- **Why a project shows only local models (2026-12-02)**: a chat inside a work-space project is a work-space request
  (`X-Brain-Space`), so `GET /v1/models/registry` lists the space's own keys' models and never a member's personal
  key, even the owner's (`may_use`: `scope == person`, §73.2/§200). This is the rule, not a filter bug. The response
  carries `space_scoped: true` and the picker (Android/iOS shared KMP and web) adds one note: «In questo progetto di
  lavoro i modelli cloud usano solo le chiavi API dello spazio di lavoro, non quelle personali.» A space owner who wants cloud
  models there adds a key to the space (web, Settings → Modelli, scope selector). The per-project override
  stays out; the owner's answer for his own keys is §73.9 (the note then appears only while it is true).

### 73.9 «Usa in tutti i progetti»: extend a Personal key to every project (2026-12-02, branch `keys-all-projects`)

Owner decision: a work project is a work-space request (§73.2), so a person's own Claude/GLM/DeepSeek/Gemini/Kimi keys were
never offered in ~17 of 20 projects. The administrator of the instance can now **extend a Personal key to all projects**.

- **Storage**: column `paid_providers.all_projects` (INTEGER, NULL/0 = off, additive). Personal keys only: a work space's key
  is already the space's (422 `models.all_projects_personal_only`). `Model.all_projects` is read from it in the registry.
- **Rule** (`model_registry.may_use`): in a work space (`scope != person`) a BYOK model is usable when `m.all_projects`, the
  person **is the key's owner** (`person == m.owner`, the speaker, never the space scope) and `byok_allowed(person)`. Flag off =
  the §73.2 rule unchanged. Nothing else moves: `chat_model_ok`, Code (`resolve_code`), the advisor and the second opinion all
  go through `may_use`.
- **Who gets it**: the owner's own turns only. Another member of the same project is not given the key (`person != owner`);
  §200 sharing is unchanged and still Personal-scope only, so a member who was shared the key does not get it in a work
  space either (the flag is the owner's, not a grant). Personal/sensitive-data rules (finance/health stay local) are
  upstream of model choice and unchanged. Spending, the monthly budget, the per-person cap (§200), the paid-model confirmation
  (§73.7) and every limit are the key's, exactly as in Personal: the same `ensure_budget` / `record` calls.
- **API** (web dashboard identity, administrator, Personal scope; else 403 `models.all_projects_admin_only`, and inside a work
  space 403 `models.space_manager`/`...admin_only`): `PUT /v1/models/paid/providers/{pid}/all-projects` `{enabled}` and the
  bulk `PUT /v1/models/paid/all-projects` `{enabled}` (every Personal key of the caller; answers `{providers}`).
  `GET /v1/models/paid` providers carry `all_projects`. Each change writes one log line (`paid provider all-projects ON|off by
  <person>: <provider ids>`), never a key or hint. nginx allowlist: `paid/all-projects`, `paid/providers/{id}/all-projects`.
- **Registry**: an extended key's rows appear in a work space with `key: "own"`; `space_scoped` (§73.2 note) is now
  `true` only while it still applies: in a work space and the person has no personal cloud key, or at least one that is not
  extended. All keys extended = `false`, so the picker's note disappears (Android, iOS, web read the same flag, no client change).
- **Web** (Impostazioni → Modelli, administrator): per Personal key a switch «Usa in tutti i progetti» (with the note on budget
  and data), and a bulk row «Usa tutte le mie chiavi in tutti i progetti» / «Togli da tutti i progetti» with the state (none /
  some / all). **App**: keys are managed on the web only (§73.8), so there is no app page to change; the Android and iOS pickers
  only read `space_scoped`. iOS has no models settings page at all.
- Tests: `brain-assist/tests/test_keys_all_projects.py` (flag off = old behaviour, owner yes, member not given the key, §200
  grantee not given it, non-admin and space-side cannot set it, bulk, note flag); dashboard `paid-models.test.mjs`.

### 73.10 Design (not built): a key of the project, with its own models and limits

Why: §73.9 reuses the owner's personal key everywhere, billed to him. A team needs the opposite: a key that belongs to **one
project**, paid by that project, with models and limits chosen there. Today the nearest thing is the work space's key (§73.2),
which is the whole space's, not a project's.

- **Data model**: `paid_providers.project_id` (TEXT, NULL = as today) next to `space_id`; `owner` stays the scope that holds it
  (person or work scope) and `added_by` the human. Ownership is therefore a triple (scope, project, adder). Models inherit it
  through the provider. A project key's ids stay `<provider id>/<upstream>`. Optional per-project `models_allowed` (the subset
  of the key's models offered in this project's picker) so a key with 40 models does not list them all. Limits keep §73.2
  (8 keys per scope, 40 models per key); add 3 project keys per project.
- **Who can add**: a person who may manage that project (project owner, or space owner/admin for a work project; the person
  himself for a Personal project), from the web dashboard identity (as every key, §73.8) and only while `MODEL_BYOK` allows it.
  Members of the project use it, never see it (`key_hint` only, as §73.5). A removed member loses it at once (membership is
  checked per request, not cached). An administrator can disable any project key (kill switch, 404-free for its owner).
- **Limits / budget**: the project key has its own `monthly_budget`, optional `per_user_budget` (as §200) and an optional
  `per_conversation_cap`. `ensure_budget` checks, in order: the key's month, the person's cap on it; a turn on a project key
  never falls back to another key when the budget is spent (it answers 402 `models.budget_exceeded`, naming the project key), so
  spend can never silently move onto a personal key. Usage rows carry `project_id` so the project page shows «questo mese, per
  persona» without a join through conversations.
- **Interplay with §73.9**: precedence in a project is explicit and visible. The picker lists, per model, which key serves it
  (`key: "project" | "space" | "own"`); when the same upstream model exists on several keys the project key wins, then the
  space's, then the owner's extended personal key (§73.9). Never an automatic cross-key retry. §73.9 stays a per-person
  convenience; the project key is the shared, auditable answer for teams.
- **Interplay with §200**: a project key is **not shareable** by §200 (sharing is Personal-scope only) and is not widened to other
  projects: it serves its project (and its sub-folders) only. A Personal key shared with a member stays usable in Personal only.
- **Privacy**: choosing a project key sends the conversation to the provider like any cloud model (§73.7); the confirmation shows
  the key's name and «chiave del progetto». Finance/health stay local as everywhere. Work data never goes out on a personal key
  unless the owner switched §73.9 on, and that is the owner's own turns only.
- **UI placement**: project page (web and shared KMP `ProjectPage`) gets a «Modelli e chiavi» section for project managers:
  list of the project's keys (name, hint, month vs budget, per-person spend), «Aggiungi chiave» (the §73.8 form, scoped to
  the project), model subset, limits, remove. Settings → Modelli keeps showing every key a person manages, grouped by scope
  and project, with a link to the project page. Adding keys stays web-only; the app shows the section read-only.
- **Open points for the build**: migration of the 8-key quota (per scope vs per project), whether `models_allowed` is per
  project or per key, and the exact precedence label in the picker (to review with the owner before coding).
