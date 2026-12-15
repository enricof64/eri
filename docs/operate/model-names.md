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

### Model roles: what the code asks for

The code never names a model; it asks for a **role** (chat, fast, deep, batch, stt, tts, embedding, vision, ocr) and
the name is your setting. Background work (distillation, triage, tags, the graph, summaries, titles, news ranking)
uses the **batch** role as its built-in default (empty `BATCH_MODEL` = `FAST_MODEL`, then `LLM_MODEL`, then the chat
model). **The model and the thinking of each background job are chosen in Settings > Models > Background jobs**
(SPEC 840): one default for all jobs, and an override per job, with the thinking options each model offers. The old
per-job variables (`JOBS_MODEL`, `MAIL_MODEL`, `MEMORY_END_SESSION_MODEL`, `NEWS_MODEL`, `NEWS_DIGEST_MODEL`,
`PROACTIVE_MODEL`, `SELF_REVIEW_MODEL`, `DISTILL_MODEL`, `AUTOTAG_MODEL`) are not read any more. **Bootstrap, once:**
on the first start with no `job_models.json`, brain-assist copies `BATCH_MODEL` / `BATCH_THINKING` (and the pins of
its own jobs, if set) into that file as the default and overrides, and logs what it copied; nothing is deleted, and
removing the file seeds again. eri-brain-ingest's pins (`DISTILL_MODEL`, `AUTOTAG_MODEL`) are not visible to brain-assist:
choose those two jobs in the page before dropping the variables. A thinking model on a fast job works but is slower
(the job gets at least 300 s); raise `BATCH_TIMEOUT_S` for the jobs without a choice. A gateway that does not serve the batch model is named in the
brain-assist log at start. The role table is in SPEC 826.1.

### Privacy: private data goes to local models unless you allow cloud

`PRIVATE_DATA_MODELS=local_only` (default) makes every job that reads private content (mail, call transcripts,
chats, documents, coding sessions) refuse a role whose model is not local, with a message that names the fix. Wired today:
the coding-session summary, the document jobs of eri-brain-ingest and the graph extraction; the other jobs are being classified (SPEC 826.7).
See also [privacy.md](privacy.md).
`allow_cloud` lets them use the model you chose (your choice and responsibility; the first use is logged). A role is
local when `BATCH_MODEL_LOCAL` is true (default), the model is listed in `LOCAL_MODELS`, and the model registry does not
mark it paid. Public jobs are never blocked. See SPEC 826.7.

Pointing an alias at another model is done in your LLM server (LiteLLM, llama-swap config, ...), not in ERI Brain.

## Older names still around

`eri-nothink`, `eri-high`, `eri-medium`, `eri-low`, `eri-neutro`, `eri-veloce`, `eri-tastiera`, `locale-1*` and the
`jarvis*` aliases keep working. Moving consumers to role names is a separate, gradual migration.
