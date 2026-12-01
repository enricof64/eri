# Connect an LLM endpoint and choose the models

ERI Brain does **not** manage the LLM layer. llama-swap, LiteLLM, vLLM, Ollama or anything else stays yours,
with your own tools. ERI Brain only needs:

1. **One OpenAI-compatible endpoint.** Set `LLM_BASE_URL` (for example `http://litellm:4000/v1`) and
   `LLM_API_KEY` (`LITELLM_BASE` / `LITELLM_KEY` still work). Any server answering `GET /v1/models` and
   `POST /v1/chat/completions` will do. Use an ordinary client key: ERI Brain holds no administration secret of the
   LLM server and never creates, updates or deletes a model there.
2. **The list.** Settings > Models > Local models (web, owner only) shows every chat model the endpoint lists on
   `/v1/models`. Only `id` is required. When the server also sends `name`, `max_model_len` / `context_length`,
   `capabilities` or `modalities`, they are shown; when it does not, nothing is lost. Embedding, speech and rerank
   models are left out. If the endpoint is down the page says so and still lists what is already chosen.
3. **Your choice.** Per model: a readable name, switches for ERI Chat / ERI Code / QuERI, an optional limit to some
   people (empty = everybody), a default model per platform, and the sampling parameters per platform for
   non-thinking and thinking turns. Saved in `LOCAL_MODELS_STORE`; live with no restart.
   `ASSIST_CHAT_MODELS` / `ASSIST_CODE_MODELS` rows remain the starting values.

## Recommended naming on the LLM side (your aliases)

This is a recommendation for the operator, not something ERI Brain checks. Name the aliases you expose by **role**,
not by weights, so swapping the model behind one never renames anything:

| Alias | Role |
|---|---|
| `local` | the everyday model |
| `local-nothink` | the same with thinking off |
| `local-<role>` | `local-keyboard`, `local-uncensored`, `local-image`, ... |
| `eri-*` | keep for API models that point at the Brain (the harness, with the Brain's knowledge) |

Pointing an alias at another model is done in your LLM server (LiteLLM, llama-swap config, ...), not in ERI Brain.

## Older names still around

`eri-nothink`, `eri-high`, `eri-medium`, `eri-low`, `eri-neutro`, `eri-veloce`, `eri-tastiera`, `locale-1*` and the
`jarvis*` aliases keep working. Moving consumers to role names is a separate, gradual migration.
