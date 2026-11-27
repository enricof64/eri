## 709. Code-only local models without thinking (2026-11-27, branch `feat/local-nothink-pi`)

A local model can be offered to ERI Code and QuERI alone, and a model that does not think (an adapter trained with thinking off) shows no reasoning selector. Code: `brain-assist/assist/model_registry.py` (`env_code_models`).

### 709.1 Contract

- **Setting.** `ASSIST_CODE_MODELS` = JSON list `[{id, label, code_roles?, context_window?, max_tokens?}]`, LiteLLM models, merged into the registry like `ASSIST_CHAT_MODELS` (§25.4.1; a registry file's own entries win, and the merge happens only when the file declares the `litellm` provider). `code_roles` defaults to `["executor"]`. Invalid JSON: none, logged.
- **Use.** The rows have `uses: ["code"]`: they are listed by `GET /v1/models/registry?use=code` and `GET /v1/code/llm/v1/models` (so QuERI's `/model` and `eri profile set-role execute ID` see them) and never by chat.
- **No thinking.** The rows carry no `thinking`: `supports_thinking: false`, empty `reasoning_options`, so the apps and the dashboard show no reasoning selector, and a Code session starts without a reasoning option. Whatever the model needs (`enable_thinking: false`, sampling) is the LiteLLM alias's job, not the client's.
- **Not done, on purpose.** No model is named in the code; no default; no fallback when LiteLLM lacks the alias (`alias_check` already logs it, being a registry model).

### 709.2 Tests and what is verified

`brain-assist/tests/test_code_models_env.py`: the row is code-only, has no reasoning options, takes the executor role by default, reaches the Code relay's model list, is merged with a registry file, and invalid JSON is ignored. Not verified: a live ERI Code session on a model served through LiteLLM.
