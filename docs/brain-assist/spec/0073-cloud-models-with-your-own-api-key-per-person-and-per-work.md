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
  models there adds a key to the space (web, Settings → Modelli, scope selector). A per-project override («use my key
  here») is deliberately not implemented: it needs a decision on whose budget pays and on who can see the data sent.
