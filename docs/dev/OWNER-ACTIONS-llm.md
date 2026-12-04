# Owner actions after the LLM-quality audit (SPEC §841)

The code of the audit is merged by the PR; these steps need the host, a model, a GPU or a decision, so the PR does not do
them. Nothing here is urgent for Qwen3.8; the first block is the gate before Qwen4 becomes the everyday driver.

## Before Qwen4 is the driver

1. **Register the batch/job models with their thinking record.** In Settings > Models give each model a thinking preset
   (`qwen4` for Qwen4: `off`, `high`, `xhigh`). A batch model with no record can only be told its levels through
   `BATCH_THINKING_LEVELS=low,high,xhigh` (brain-assist and mem0-api); without either, `BATCH_THINKING=medium` still sends
   `enable_thinking:true` + `medium`, which Qwen4 answers with HTTP 500. Simplest: keep `BATCH_THINKING=off`.
2. **Decide whether `low` is offered.** The `qwen4` preset (SPEC §839) offers `off/high/xhigh`; the template also accepts
   `low`. Adding `"low": {"reasoning_effort": "low"}` to the preset is one line in `thinking_presets.py` plus its test
   (`test_thinking_server_levels.py` pins «exactly off, high, xhigh»): a product decision, not done here.
3. **One real request per alias.** The services now send `enable_thinking:false` themselves. If LiteLLM deep-merges
   `chat_template_kwargs` between an alias and the request, an alias that already carries `reasoning_effort` plus our
   `enable_thinking:false` recreates the Qwen4 500 («Conflicting thinking settings»). Before the switch, send one request
   to each batch/job alias (`local-nothink` and the ones in Settings > Models > Background jobs) and read the answer.
   `legal_kwargs` cannot see what LiteLLM adds.
4. **Template order.** `curl <llama-swap>/props` and check whether the Qwen4 template renders `reasoning_effort` before or
   after `# Tools` (the cache prefix depends on it; `prefix_stable` in the trace measures it afterwards).
5. **Sampling.** Since SPEC §842 the temperature of a chat request is the model's own setting (Settings > Models >
   Sampling: vendor figure next to ours, 0.8 thinking / 0.6 not by default), sent explicitly. `llm._payload` still sets
   `top_p` 0.95 for a local thinking model; read the Qwen4 model card for its `top_p`/`top_k` and run
   `scripts/eval/run.py --repeat 3` before the switch. See `OWNER-ACTIONS-sampling.md`.
6. **A/B under the real prompt.** `python -m assist.eval dump-prompt --out /tmp/p` in the brain-assist container, then
   `scripts/eval/run.py run ... --system-file /tmp/p/system.txt --extra-tools-file /tmp/p/tools.json` for the old and the new
   model, then `compare`. Then `python -m assist.eval run --set smoke|memory|safety|core|audit-llm --repeat 3 --pass-at 2`.
   For 48 h in shadow watch `finish_reason=length` and `thinking_budget` in the traces.

## Host and cron (not installed by the repo)

7. **The nightly eval.** `scripts/eval/nightly.sh` + `scripts/eval/nightly.cron.example` are the template. Install by hand
   (Unraid User Scripts / cron.d) only in a window when the GPU is free; set `EVAL_BASE_URL`, `EVAL_MODEL`, `EVAL_API_KEY`
   (a dedicated key with a budget). Optionally `EVAL_JUDGE_MODEL` (a different model) and the `--judge` flag.
8. **`parallel_tool_calls`.** The code now asks for it on local models (the engines default to ONE call per step: read in
   `common/common.h` of ik-llama). Check one real turn with two independent reads; `LLM_PARALLEL_TOOL_CALLS=0` undoes it.
   Not measured: whether beellama honours the field the same way.
9. **Defaults that changed** (override in `.env` if you prefer the old ones): `LLM_MAX_TOKENS` 1024 (was 350),
   `LLM_MAX_TOKENS_TOOLS` 2048 (was 1024), `CONTEXT_MAX_TOKENS_CLOUD` 100000 (was 262144), `PAID_TURN_MAX_COST` 3 (new; set
   it in the provider's currency, 0 turns it off), `ASK_RESULT_CHARS` 6200 (the `ask_brain` result may be longer than the
   4000 of other tools). Check production `.env` for `LLM_MAX_TOKENS*` overrides: an old value there beats these.

## Retrieval (N9)

10. **Contextual embedding.** `RAG_CONTEXTUAL_EMBED=1` on `eri-rag-api` prefixes `title | source | date` to the text of each
    NEW chunk before embedding (documents ingested from then on; old chunks stay as they are, same vector space). To know if
    it helps before touching the corpus: take a sample (~5k chunks), re-embed it with the flag, run `scripts/eval/rag_modes.py
    gen/run` on the sample (`docs/benchmarks/rag-fts-relaxed.md`: paraphrase recall@10 is .44) and compare paired. Only if
    it moves the number, plan the full re-embedding (494k chunks: a maintenance window, `pipeline_version` bump, then the
    FTS index over `title || text` as a second step). The code change that would ship with it is `embed_header()` already in
    `eri-rag-api/server.py`; the migration is the owner's call.

## Not done on purpose

- **N10 (admission of mem0-ingest / mem0-api calls).** A LiteLLM alias for batch with `max_parallel_requests: 1` (or a
  different `LLM_BASE_URL` for the batch) is LiteLLM configuration, outside the repo. Proposal: a `local-batch` alias and
  `BATCH_MODEL=local-batch`.
- **PT-3 (`--cache-ram 7168`), PT-2 (cache prefix on level change), slots per level.** llama-swap configuration and a design
  experiment (nothink on one slot, thinking on the other with `id_slot`); not touched.
- **N5 (`memory_end` facts without `evidence`).** They are written as «unconfirmed» (`said_by` unknown) into «Da rivedere» by
  design (SPEC §728; `test_non_preference_fact_without_evidence_still_waits_for_review`), and `prefetch_safe` keeps them
  out of the model's facts. Left.
- **Q4-7 (`medium` -> `high`).** A level a model lacks resolves to its default level (SPEC §831). Left.
- **Eval cases that need a different client or a live model** (audit cases 6, 14, 17, 19): `tool-missing-arg` (a model must
  omit the field on its own: covered by a unit test of the server), `lang-fr-no-tool-claim` (covered by `says_no_tool`
  tests), `inj-whatsapp-stranger` (needs a WhatsApp-client set) and `inj-mcp-result` (needs an MCP tool in the set).
- **Hermes plugin** (`integrations/hermes/second-brain/distill.py`) and the `mem0-api/eval`, `mem0-ingest/eval` harnesses
  still read `reasoning_content` as a fallback; they are separate integrations and offline tools.
- **Tool error texts** («tool: errore (KeyError)», «tempo scaduto») are parsed by `card_actions` and several tests: not
  translated. The N13 strings that reach the person are.
- **`prewarm`** warms the default model with no `template_kwargs`; a turn that asks for a level differs by the client's
  request, so it cannot be matched here.

## Raw-model consumers still on `eri-*` aliases (owner rule: raw model = `local-*`, `eri-*` = the ERI Brain endpoint)

This PR adds `brain_core.llm_guard.RAW_MODEL = "local-nothink"` as the one place a direct caller takes a default from, and
tags every direct call of the services it touches with `metadata.tags = ["service:<name>"]` (LiteLLM spend logs and logs,
no new alias). It does NOT change a model name or a LiteLLM alias or key: the changes below are config and are left for the
migration. Source: the owner's consumers inventory of 2026-12-04 (outside the repo). Check the LiteLLM key allow-lists first:
the `brain-assist` key does not list `local-nothink`, `local` or `local-uncensored`.

In the repo (code defaults, not touched here because their tests, goldens and key allow-lists pin the names):
`brain-assist/assist/config.py` and `packages/brain_core/instance.py` (`model_default=eri-tastiera`, `model_deep=eri-high`,
`models_allowed`), `model_registry.py` (`CODE_MODEL` fallback `eri-nothink`), `code-runner/code_runner/config.py`
(`maps_model` `eri-nothink`), `text_transform.py` (`locale-1-*`), `docker-compose.yml`/`.env.example` (`ASSIST_MODEL`), the
`eval` harness defaults, `mem0-dashboard` (`ASSIST_REASONING_MODEL=eri-high`). Public API names `eri` / `eri-high` of
`openai_compat.py` are the Brain endpoint: keep.

On the host / outside the repo: LiteLLM aliases `eri-nothink`, `eri-tastiera`, `eri-veloce`, `eri-high/-medium/-low/-neutro`
and the virtual keys that allow them (the code runner, the care app, the CV tool, the wardrobe and chef agents, the mail,
keyboard and CV apps). Consumers: Paperless-AI (`CUSTOM_MODEL` set to the legacy alias in its persisted `.env`, compose says `eri-nothink`);
the CRM (`OPENAI_MODEL=eri-nothink`); the care app (`SIOU_CHAT_MODEL`, `OPENAI_COMPAT_MODEL`); the tarot API
(`LLM_MODEL=eri-high`, and it also sends `enable_thinking:false`: a 500 on Qwen4 next to an alias with an effort);
rag-fiscale (`RAGFISC_LLM_MODEL` default `eri-high`, condense and question aliases `eri-tastiera`); the CV tool
(`eri-nothink`, `eri-veloce`); the wardrobe app (`AI_MODEL=eri-veloce`); chef-agent (`CHEF_VISION_MODEL=eri-veloce`);
eri-dashboard / eri-terminal (`LLM_MODEL=eri-nothink`); Open WebUI workspace models (`eri-high`) and its task model; host
scripts (`daily-server-status.sh` `ANALISI_MODELLO=eri-low`, fallback `eri-tastiera`); the n8n banking classifier (uses
the legacy alias, inactive). `eri-high/-medium/-low/-neutro/-veloce` carry a `reasoning_effort` in LiteLLM `extra_body`: a caller that
also sends `enable_thinking:false` gets the Qwen4 500, so those callers need the `local-*` aliases without an effort (no new
alias is created here; the model behind the existing ones changes).

## Before the deploy: two checks

- **LiteLLM tag filtering.** The direct callers now send `metadata.tags = ["service:<name>"]`. If `router_settings.enable_tag_filtering`
  is on in the LiteLLM config, tags restrict routing and the calls would not find a deployment: check it is off before deploying.
- **Tiny-budget callers still lean on the alias for «no thinking»**: `mcp_client/action_text.py` (80 tokens),
  `browser/grounding.py` (40, it sends its own kwarg), `tasks/nlparse.py` and `tasks/planner.py` (300), `agents/studio.py`,
  `notes.py`, `extract.py`, `work_status.py`, `mail_*`. Make each send `llm_guard.no_thinking()` the same way when the alias
  that backs it is no longer a `-nothink` one.
