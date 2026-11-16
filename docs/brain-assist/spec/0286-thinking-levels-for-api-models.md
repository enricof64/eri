## 286. Thinking levels for API models (2026-11-16, branch `feat/paid-models-reasoning`)

Local models get reasoning levels from the thinking config (§37.3, §123); API models had none, so the chat never
offered a level for a model that can think (Claude, o-series/gpt-5, Gemini 2.5+, DeepSeek, Qwen3, Kimi…).

### 286.1 Contract

- **Capability per model.** `paid_models.reasoning` (nullable, additive column): `NULL` = not decided, the answer
  is the catalogue's `supported_parameters` (OpenRouter: `reasoning`/`include_reasoning`, stored as definite when
  the model is added from the catalogue) else a name guess (`guess_reasoning`, UNVERIFIED against each provider's
  current list). The owner decides per model: `PATCH /v1/models/paid/models/{id} {reasoning: bool}`, a
  «Thinking» checkbox in Settings → Models; `public_model` returns `reasoning` and `reasoning_decided`.
- **The selector is the existing one.** A reasoning model gets a `thinking` params config (off sends nothing;
  levels low/medium/high send `reasoning_effort`), so `reasoning_options`/`default_reasoning` (§123) reach the
  web composer and the apps unchanged; an old client that sends no `thinking` is unaffected, and the default is
  `off` (nothing is billed for thinking by surprise).
- **The request.** For an API model `llm._payload` sends the level as the top-level `reasoning_effort` (never in
  `chat_template_kwargs`), omits `temperature`/`top_p` for any model that can think (Anthropic wants 1 with
  thinking, OpenAI o-series/gpt-5 accept the default only) and raises `max_tokens` to 4096/8192/16384 for
  low/medium/high (thinking counts against it), capped by the model's own limit. A model that cannot think never
  gets the parameter even if a client asks.
- **Mapping (LiteLLM docs, read 2026-11-16):** Anthropic Claude 4.6/4.7: adaptive thinking plus
  `output_config.effort` (any value but `none` turns it on); older Claude and Gemini: budget 1024/2048/4096
  tokens (Gemini `disable` = 0); OpenAI o-series/gpt-5: effort low/medium/high; DeepSeek: any value but `none`
  enables thinking (no budget); xAI: low/medium/high. OpenRouter: the same parameter, passed through by LiteLLM
  (UNVERIFIED on the pinned version). «Off» sends nothing, so a model that thinks by default (Gemini 2.5, gpt-5)
  keeps its default: switching those off is NOT verified.
- **Per kind.** The selector is the existing one fed with the model's own values: Claude/Gemini/OpenAI low-medium-high;
  DeepSeek on/off (no budget); always-thinking models (o-series, gpt-oss, R1, `-thinking`) levels only, no «off»
  (they would think and bill anyway). Temperature/top_p are dropped only when a level is sent or the model always
  thinks. ERI Code gets no `@level` variants for API models (the relay speaks `chat_template_kwargs`).
- **Tool turns.** Claude's signed `thinking_blocks` (DeepSeek's `reasoning_content`) are echoed on the in-turn
  assistant message with a tool call, as LiteLLM requires (a 400 otherwise); never stored in the history, never logged.
- **Accounting.** Thinking tokens are output tokens and are already inside `usage.completion_tokens`
  (`completion_tokens_details.reasoning_tokens` is a subset): `paid_usage` and the budget count them once.
- **The thought** arrives as `reasoning_content` and is shown in the collapsed reasoning block (§37); it is never
  logged.

### 286.2 Tests and what is verified

`tests/test_paid_reasoning.py` (capability by name/catalogue/owner, level to parameter, no temperature, room for the
thought, old clients and non-thinking models untouched, local models untouched, billing once, no log of the
thought) and `mem0-dashboard/tests/reasoning.test.mjs`. NOT verified against real providers: which models
accept which level, the OpenRouter pass-through, switching off a default-on thinker.
