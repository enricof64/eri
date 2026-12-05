## 841. LLM quality, tools and cost audit fixes (2026-12-04, branch `fix/audit-llm`)

The fixes of the audit `audit-eri-20261204/llm-quality.md` (items Q4-1..3, N1-N17, E-1). Qwen4 (a thinking-first MoE
whose template answers HTTP 500 to `medium` and to an effort next to `enable_thinking:false`) was the trigger: every place
where thinking was left to an alias, or where the thought was read as the answer, becomes explicit. Nothing here needs a
model, a GPU or a deploy to be correct; what does is a host step of the owner (model registration, sampling, GPU).

### 841.1 Contract

**Thinking is explicit, and the thought is never the answer (Q4-1).**

- `brain_core.llm_guard` (new, stdlib only; it is also in the brain-assist image) is the one reader of a reply:
  `answer_text(message)` is `content` and nothing else (an unclosed `<think>` is no answer, a bare `</think>` keeps what
  follows it). `completion_text()` of the code-quality work is the same idea (content only, unstripped); `answer_text` will wrap it and add the strip and the inline-thought removal.
- Every direct caller sends `chat_template_kwargs: {"enable_thinking": false}` itself and reads `content` only:
  mem0-api (conflicts, graph, journal, capture, store, ask synthesis), mem0-ingest (distill, media, autotag), brain-assist
  (titles, monica_sync, digest, proactive, memory_end, diagnose, learn, condensation, the summary step), the eval judge and
  the `scripts/backfill-*` helpers. `job_models.chat` sends «no thinking» when the owner chose nothing.
  Not changed: the Hermes plugin (a separate integration) and the `*/eval/*.py` harnesses.

- `llm_guard.RAW_MODEL = "local-nothink"` is the central default name of a raw-model call (`local-*`; `eri-*` is the ERI Brain
  endpoint), and `llm_guard.service_tag(name)` is LiteLLM `metadata.tags = ["service:<name>"]`, sent by the direct callers
  of mem0-api, mem0-ingest and brain-assist (local models only) for cost and log attribution without a new alias.

**Per-model thinking kwargs (Q4-2, Q4-3).**

- `model_roles.thinking_kwargs(level, offered=None)`: with `offered` (the levels a model's template accepts) the level is
  clamped (`clamp_level`: the nearest offered level not below, else the highest) and sent as `reasoning_effort` ALONE;
  `off` is `enable_thinking:false` alone. `BATCH_THINKING` accepts `xhigh`.
- `llm.batch_thinking_kwargs(model, level)` takes the levels from the model's registry record (Qwen4: `high`, `xhigh`).
  A batch model with no record uses the new `BATCH_THINKING_LEVELS` (CSV) in brain-assist and in mem0-api; unset keeps the
  Qwen3.x shape. `medium` is therefore never sent to a model that answers 500 to it.
- Token floors: `xhigh` 32768 (never below `high`), an unknown level gets the `high` floor; a paid model's unknown
  `reasoning_effort` is logged, no longer dropped silently.
- Left as designed: a level a model lacks resolves to its default level (§831), not to the nearest one (Q4-7).

**Answers are not cut in silence (N3).** `LLM_MAX_TOKENS` 350 -> 1024, `LLM_MAX_TOKENS_TOOLS` 1024 -> 2048. A step that ends
`finish_reason=length` with text and no call is CONTINUED (`LLM_CONTINUE_MAX`, default 2; the next step sees the partial text
and a note, the pieces are joined); when it cannot be continued the person reads a localized notice
(`user_texts.answer_cut`) and `timings.cut_notice`. The non-stream step carries the thinking budget (N11).

**Retrieval (N1, N9, N12).** `ask_brain` shows the whole chunk: `ASK_HIT_CHARS` (default 900) per hit, shrinking to keep the
result within `ASK_RESULT_CHARS` (6200). `RAG_CONTEXTUAL_EMBED=1` prefixes the EMBEDDED text of a new chunk with
`title | source | date` (the stored text, the FTS and the citations stay raw; off by default, applies to documents ingested
from then on). A short message («and the deposit?») is prefetched together with the person's previous message, and
`timings.prefetch_mem` records `{ok, ms, n, timeout}`.

**`remember` needs the person's words (N4).** The tool takes a required `evidence`: words the PERSON wrote (this turn or one
of their last messages), at least two, not a question (the test of `memory_end.user_evidence`). Without it the tool answers
«Not saved» and writes nothing. `RULES` says so.

**Languages (N2, N13).** The router rules, the pack triggers, the generous tier, the day words of the prefetch and the
«I have no tool» safety net understand English and French as well as Italian. The date in the user message is in the
server's language (`ASSIST_LANG`), `SUMMARY_ACK` is English, the end-of-turn texts (`stopped_before`, `no_answer`,
`no_answer_budget`) are `user_texts` entries in it/en/fr, and the truncation note of a tool result speaks to the model
(«call the tool again with a narrower request»).

**Cost (N8).** A paid model's usage is written after every step and again when the turn is cancelled or fails (the `finally`
of the loop). `PAID_TURN_MAX_COST` (default 3, in the provider's currency, 0 = off) stops the loop after the step that
crossed it: one last step without tools. `paid_models.ensure_budget` runs after every paid step, not only at the start.
`CONTEXT_MAX_TOKENS_CLOUD` defaults to 100000 (was 262144).

**Tools (N7, N14, N16, N17).** A native tool called without a required parameter answers «missing required parameter(s): x.
Parameters: ...» (`args.missing`), unknown keys and loose types stay tolerated. Search results (`ask_brain`, `web_search`, ...)
keep 800 characters in the history, up to 2400 per turn (`HISTORY_SEARCH_TOOL_CHARS`, `HISTORY_SEARCH_TURN_CHARS`).
Local models get `parallel_tool_calls: true` (llama.cpp and ik-llama default to ONE call per step; `LLM_PARALLEL_TOOL_CALLS=0`
undoes it). A hiccup of mem0-api does not drop the `home_*` tools or the «sources indexed» line for a turn
(`TOOLS_LAST_GOOD_TTL_S`, default 900).

**Eval (E-1, E-2).** `python -m assist.eval dump-prompt --out DIR [--surface chat|pill]` writes the real system prompt and
tool schemas (no personal data); `scripts/eval/run.py --system-file ... --extra-tools-file ...` scores a model under them.
`scripts/eval/nightly.sh` and `nightly.cron.example` are the schedule TEMPLATE (not installed). The set `audit-llm` (18 cases)
and two more in `safety`; `expect.min_chars` and `expect.ends_with_sentence`; the judge says «no thinking», has room for its
verdict and can use another model (`EVAL_JUDGE_MODEL`).

### 841.2 Tests and what is verified

Offline unit tests only: `brain-assist/tests/test_audit_llm_*.py`, `test_eval_dump_prompt.py`,
`mem0-api/tests/test_audit_llm_no_thought.py`, `mem0-ingest/test_audit_llm_no_thought.py`, `packages/brain_core/test_llm_guard.py`,
`eri-rag-api/test_embed_context.py`. NOT run: any model, GPU, deploy. The new eval cases are validated (format, fixtures) but
were not run against a live model.
