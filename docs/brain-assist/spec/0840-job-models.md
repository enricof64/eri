## 840. Background jobs: the model and the thinking of each one (2026-12-04, branch `feat/job-model-settings`)

The owner picks, per background job, the model (a local model or an API model of the registry) and the thinking
option, in Settings > Models > Background jobs. Until now every background job ran on the one BATCH role (§826.6:
`BATCH_MODEL` / `BATCH_THINKING`, one value per install) or on a per-job environment variable (`JOBS_MODEL`,
`MAIL_MODEL`, `MEMORY_END_SESSION_MODEL`, ...), both set in compose. Owner decision: the environment stops being a
source of truth for these jobs; the settings are. The web edits and the apps read: there is no app change.

### 840.1 Contract

- **The list.** `brain_core/job_models.py` `JOBS` is the one list: `briefing`, `birthdays`, `news_digest`,
  `proactive`, `self_review`, `memory_end`, `mail_autoreply` (brain-assist); `journal_analysis`, `graph_refresh`,
  `session_summary` (mem0-api); `distill`, `autotag` (mem0-ingest). Each has `data` (`private` = reads personal text,
  `public` = public feeds) and the environment variables that pin it today.
- **The store.** brain-assist `JOB_MODELS_STORE` (default `/data/job_models.json`):
  `{seeded, default: {model, reasoning}|null, jobs: {id: {model, reasoning}}}`. `model` is a registry id (`default` /
  absent = none); `reasoning` an option id of THAT model or `''` (= the model's default). Instance-wide (these are system
  jobs), owner only (`LOCAL_MODEL_OWNERS`, else `OPS_OWNERS`, else the primary user).
- **Resolver order: the job's own override > the default of all jobs (set in the UI) > the built-in default** (the
  install's batch role, `settings().batch_model`: what the install runs today). A job inherits the default's model AND
  thinking as a pair. The per-job environment variables are **not read** by the 12 jobs (`JOBS_MODEL`, `MAIL_MODEL`,
  `MEMORY_END_SESSION_MODEL`, `NEWS_MODEL`, `NEWS_DIGEST_MODEL`, `PROACTIVE_MODEL`, `SELF_REVIEW_MODEL`,
  `DISTILL_MODEL`, `AUTOTAG_MODEL`; mem0-api's `CAPTURE_MODEL`). `BATCH_MODEL` / `BATCH_THINKING` remain only as the
  built-in default and as the seed.
- **Seed (migration without behaviour change).** On the first start, when the store file does not exist, brain-assist
  writes it once: the default = the batch role (model + `BATCH_THINKING` clamped to the model's options) if the registry
  knows the model, and an override for each brain-assist job whose legacy pin names another registry model. What was
  seeded is logged (`job models seeded once from the environment`). The file is written even when nothing is copied, so
  it never runs again; nothing is deleted from the environment and removing the file seeds again (rollback). Pins of
  mem0-ingest (`DISTILL_MODEL`, `AUTOTAG_MODEL`) are not visible to brain-assist and are not seeded: choose those jobs
  in the page. The default also reaches mem0-api and mem0-ingest jobs through the internal endpoint, replacing their
  own batch model (normally the same one).
- **Thinking = the server's options (§839).** The page renders `reasoning_options_detail` of the chosen model and
  sends the option id. One resolver, `job_models.thinking_plan(model, option)`: the option is clamped to the model's
  record (`clamp_option`: a level the model lacks, a stale one, junk -> the model's default, never an error, never
  forwarded), then `resolve_thinking_kwargs`, or `resolve_thinking` for a model whose thinking is alias variants (the
  resolved model id can then differ from the chosen one). A model with no thinking record gets an explicit `{}`.
- **Batch jobs and thinking.** The thought counts against `max_tokens`, so the resolver returns a floor
  (low 4096, medium 8192, high 16384, `on` 8192; an API model at least `llm.think_room`) and callers use
  `max(own, floor)`; with thinking on the timeout is at least 300 s. **Callers read `message.content` only**, never
  `reasoning_content`: while a model deliberates it quotes the answer vocabulary (the alias gate's SAME/DIFFERENT), so
  when a thinking choice is active the fallback to `reasoning_content` is off. An explicit «no thinking» is `{}` or
  `{enable_thinking:false}`, never `None`: `None` lets `llm._payload` inject the batch role's own level.
- **Privacy (§826.7).** A `private` job refuses an API model unless `private_data_models=allow_cloud`: the PUT answers
  422, the page does not offer them, and the resolver falls back to the built-in default if the policy changes later.
  The default of all jobs counts as private (every job may inherit it), so it is local-only under `local_only`.
- **Which models.** The install's local and API models, plus the API models of the owner's own key (BYOK) because
  the owner is choosing explicitly; never another person's key. The off/on/level alias variants of a model are not
  listed (they are the model's thinking, not models).
- **Wire.** `GET /v1/models/jobs` (owner) -> `{default: {model, reasoning, builtin_model, effective}, jobs: [{id, service,
  data, model, reasoning, inherits, effective: {model, option, source: default|inherited|stored, blocked}}], models:
  [registry rows with local/paid, available, reasoning_options_detail], cloud_for_private}`. `PUT /v1/models/jobs/{id}`
  `{model, reasoning?}` returns the same document; the reserved id `default` sets the default of all jobs, and
  `model: default` removes an override (the job inherits again) or the default (back to the built-in). 403 not an owner,
  422 unknown job/model, policy. The page shows the default row first; a job that inherits reads «Use default (current:
  model / level)». `GET /v1/internal/job-models/{id}` (service token, for mem0-api and mem0-ingest) -> `{source, model
  ('' = keep your own), extras, max_tokens_floor, local}` where `extras` go straight into the request body:
  `chat_template_kwargs` for a local model, a top-level `reasoning_effort` for an API model (LiteLLM maps it).
  `brain_core.job_models.fetch(job)` reads it (cached 60 s); any failure is «nothing chosen». A choice applies from the
  next run, within a minute, without a restart.
- **Not done, on purpose.** Interactive helpers (chat titles, research brief, verify, onboarding, planner, mail card
  rewrite, tasks parsing) are not background jobs and keep the batch role. Host-cron scripts (`scripts/*.py`: weekly
  digest, insights, consolidation) are not wired yet. The `llm` connector's `distill_model` / `autotag_model`
  (§ Models) still win for mem0-api's own LLM purposes; a job choice wins over them for the jobs listed here. Cost
  of API-model background calls is not attributed to a person's monthly budget.

### 840.2 Adding a job

1. Add `Job(id, service, data, seed_env)` (`seed_env` only if a legacy variable existed) to `JOBS` in `packages/brain_core/job_models.py`.
2. Add `tab.sistema.models.job.<id>` and `.<id>_desc` to `mem0-dashboard/locales/en.json` and `it.json`, then
   `node scripts/i18n-import.mjs`.
3. At the call site: in brain-assist `await job_models.chat("<id>", <today's model>, messages, max_tokens, ...)`
   (it wraps `llm.chat`, keeps `response_format`); in mem0-api / mem0-ingest `choice = job_choice("<id>")` /
   `job_models.fetch("<id>")` and `json=choice.body({...your body...})`, a timeout of 300 s when
   `choice.max_tokens_floor`, and `content` only when it is set.
4. A job in a new service needs `ASSIST_URL` and `ASSIST_INTERNAL_TOKEN` in its compose environment.

### 840.3 Tests and what is verified

`brain-assist/tests/test_job_models.py` (store, seed, inheritance, override, owner gate, option clamp, privacy, token floor, env pins ignored, internal endpoint),
`packages/brain_core/test_job_models.py` (list, `Choice.body`, client fallbacks), `mem0-api/tests/test_job_models.py`,
`mem0-ingest/test_job_models.py`, `mem0-dashboard/tests/job-models-model.test.mjs`. Not run against a live model.
