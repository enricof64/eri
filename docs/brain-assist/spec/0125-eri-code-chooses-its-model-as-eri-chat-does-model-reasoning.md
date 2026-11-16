## 125. ERI Code chooses its model as ERI Chat does: model + reasoning, by name, also mid-session (2026-10-29, branch `feat/code-model-parity`)

**Report.** A new ERI Code session showed the raw LiteLLM alias in the header and the composer
(«modello eri-nothink»), the model could not be changed once the session had started, and Code did not
follow ERI Chat's picker (§115) and reasoning selector (§123). The aliases `eri-nothink`, `eri-high`, the
level aliases and the parameter variants are all the same base model with different thinking parameters.

### 125.1 One choice: a base model and a reasoning option

ERI Code picks, like ERI Chat, a **base model** (a row of the Code registry, shown by its name and the §115
location tag) and one of its **`reasoning_options`** (§123: `off`, a level, `on`). The server turns the pair
into what the runner needs (`assist/code/model_choice.py`, `entry()`); the clients never see an alias:

| How the model's reasoning is switched | Runner model entry |
|---|---|
| LiteLLM aliases (alias form, §37.3.1) | the alias itself (`resolve_thinking`) |
| request parameters (params form, §37.3.2), «Automatico» with its aliases still configured | the alias: `ASSIST_MODEL` for `off`, `ASSIST_REASONING_LEVELS` for a level, `ASSIST_MODEL_DEEP` for `on` |
| request parameters, no alias for that option | a session-local id `<base>@<option>` with `upstream` (the parameter model) and `chat_template_kwargs` (`resolve_thinking_kwargs`) |
| no reasoning | the model as before |

Aliases first for «Automatico»: the LiteLLM key of code-runner's egress may list only the aliases (a
deployment with `eri-nothink` and `eri-high` on the key and not the parameter model), and an alias applies
the same parameters on the LiteLLM side. An option whose alias the key does not list fails at the first
model call with LiteLLM's error: the key must list every alias (or the parameter model) Code may use.

A reasoning option other than `off` raises the entry's `max_tokens` to at least 32768 (the deep alias's own
budget: the thinking counts against it). The session row stores the entry's id (`eri-high`,
`eri-nothink@high`, or the registry id), so the clients can always name it.

**Default.** A new session without `reasoning` on a base model starts from the person's ERI Chat default
(`/v1/app/chat/prefs`, §37.3: `reasoning_default` on → `reasoning_level`, else the model's default level;
off → the model's `default_reasoning`). An alias sent as `model` (an older client, `defaults.code_planner =
eri-high`) keeps its own thinking. The planner/executor split is unchanged: the planner has its own model and
`planner_reasoning`, with the same default.

### 125.2 API

- `GET /v1/code/models` (and `/v1/models/registry?use=code`): every row adds the chat caps (§123:
  `supports_thinking`, `reasoning_levels`, `default_reasoning_level`, `thinking_toggle`, `reasoning_options`,
  `default_reasoning`) and `start_reasoning` (the option a new choice of it starts from, the person's
  default). The base model carries the chat's name (`ASSIST_MODEL_LABEL`, as `default_model` in chat). A row
  that is only a thinking alias of another listed row adds `variant_of` + `variant_reasoning` and the base's
  name: new clients fold it into the base (a stored or default id naming it selects the base with that
  option), older clients still list it. Nothing is removed.
- Session objects add `model_info` / `planner_model_info` (`null` without a planner):
  `{id, model (base id), label, reasoning, paid, cloud}` (`model_choice.describe`, which also resolves the
  aliases older sessions stored: `eri-high` → the base + `high`, `eri-nothink` → the base + `off`).
- `POST /v1/code/sessions` accepts `reasoning` and `planner_reasoning` (422 `code.model` for an option the
  model does not have).
- **`POST /v1/code/sessions/{id}/model`** `{model?, reasoning?, planner_model?, planner_reasoning?,
  no_planner?}`: the model of the next prompts. `model` absent = the current base (only the reasoning
  changes); `reasoning` absent = the current option when the base stays, else the person's default. Paid
  models: the budget is checked (402 `code.budget_exceeded`), the client asks the usual confirmation first.
  409 while the session works or is closed.

### 125.3 Changing the model between prompts

The runner starts the engine once per run with `--model`; Pi resumes the conversation from its session file
and the command-line model wins over the one the file restores. So a change is only state:
`POST /sessions/{id}/model` of code-runner (`Manager.set_model`) replaces `model` and the session's
`models` (the planner entry is kept), refuses while a run, a compaction or a check is in flight
(`session.busy`), emits `{"type": "model", from, model, planner_model}` and a timeline step
`{"kind": "model", "name": <id>, "text": <name>, "mode": <option>}` (kept by `steps.sanitize`). The next
prompt's engine uses the new model; nothing runs mid-turn, no restart, no lost context.

### 125.4 The egress applies the reasoning parameters

`<base>@<option>` ids exist only inside the session. The runner signs them into the egress token as
`routes` (`{id: {model: upstream, kw: chat_template_kwargs}}`, only for ids of the token's `models`); the
egress proxy sends the upstream model with those parameters and drops any `chat_template_kwargs` the
sandbox sent for that id. Activity and `usage_by_model` keep the session id; paid spend and project budgets
fold `<base>@<option>` under the base (`model_choice.by_base`, `model_registry.is_paid`).

### 125.5 Clients (web reference, Android the same API)

Everywhere ERI Code shows a model (session header, welcome banner «modello …» / «pianifica …», settings
rows, chips) it shows `model_info.label` and the reasoning text of the chat selector («No ragionamento»,
«Ragiona · Alto», …); the raw id only when an older server sends no `model_info`. The new-session form uses
the compact picker (folded rows, «name · tag») plus the reasoning selector for the executor and, when chosen,
the planner. In a session, the composer has a model chip and a reasoning chip, enabled only while the session
is idle; a change posts `/model`, refreshes the session and the timeline shows «Modello: Qwen 3.8 27B ·
Ragiona · Alto» (step kind `model`). A paid model goes through the existing paid confirmation.

Code: `brain-assist/assist/code/model_choice.py`, `assist/code/service.py` (`create`, `set_model`, `public`),
`assist/code/routes.py`, `assist/model_registry.py` (`is_paid`), `assist/steps.py`; code-runner
`sessions.py` (`set_model`, `model_routes`), `api.py`, `tokens.py`, `egress.py`; web
`mem0-dashboard/js/chat/code.js`, `code-ui.js`, `steps.js`; Android `Code.kt`, `CodeApi.kt`,
`CodeViewModel.kt`, `CodeScreens.kt`, `StepTimeline.kt`. Tests: `brain-assist/tests/test_code_model_choice.py`,
`code-runner/tests/test_model_switch.py`, the goldens `golden_personal_code.json` /
`golden_personal_stores.json` (additive: the new fields), web and Android unit tests.

