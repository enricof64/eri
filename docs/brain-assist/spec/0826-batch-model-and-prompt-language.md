## 826. Batch model and prompt language (2026-12-02, branch `prompts-p1`)

Every prompt in the project was inventoried on 2026-12-02 (55 generative call sites). Three systemic defects had
no owner: batch jobs ran on `eri*` aliases (reserved for the ERI endpoint) or on the legacy alias of the former project name; the
coding-session summary was OFF without a sound; and forced-Italian output instructions sat inside English prompts.

### 826.1 Model ROLES, never model names

Code asks for a **role**; the model name, its thinking level, its timeout and whether it is local are **settings**
(`brain_core/instance.py`: environment > saved value > default; resolver `brain_core/model_roles.py`). Another install
names its models differently (`local-chat`, a cloud id, anything), so no alias is written in code.

| Role | Env | Falls back to | Thinking | Local | Timeout |
|---|---|---|---|---|---|
| chat | `ASSIST_MODEL` | built-in default of the setting | per request | registry | `LLM_TIMEOUT_S` |
| fast | `FAST_MODEL` / `LLM_MODEL_FAST` | chat | off | registry | - |
| deep | `ASSIST_MODEL_DEEP` | chat | high | registry | - |
| **batch** (background jobs) | `BATCH_MODEL` | fast, then the generic `LLM_MODEL`, then chat | `BATCH_THINKING` off/low/medium/high | `BATCH_MODEL_LOCAL` (default true; the registry's «paid» wins) | `BATCH_TIMEOUT_S` (default 120) |
| stt / tts | `STT_MODEL` / `TTS_MODEL` | defaults of the settings | - | registry | - |
| embedding | `EMBED_MODEL` | none: a missing one fails with the variable to set | - | registry | - |
| vision / ocr | `VISION_MODEL` / `OCR_MODEL` | chat / vision | off | registry | - |

A role with no model raises `RoleNotConfigured` naming the variables to set (loud, never a request to a model called
`''`). `thinking` is a parameter (`chat_template_kwargs`: `enable_thinking`, `reasoning_effort`), never part of the name.
A thinking model on a fast job is allowed (it is slower: raise the timeout). The **batch** role is used by every
background job: brain-assist `settings().batch_model` (calls summary, memory-end, message summaries/digests, news rank,
mail triage/card/auto-reply, proactive, self-review, skills review, task parse/plan, titles, condensation, work status,
verification, quality ledger/review, research brief/limits, field extraction, onboarding, Monica sync, Studio writer),
mem0-api `llm_conf()` (graph, journal, capture, conflicts, transformations, the mem0 `infer` path), mem0-ingest
(`LLM_MODEL` is now the batch role: distill, classify, autotag), the host scripts (`_secrets.llm_model()`), Mealie vision.
Each site keeps its own override env (`CALLS_MODEL`, `JOBS_MODEL`...). Not changed on purpose: the agentic wrappers
(`bgtasks`, `schedules`: full ERI turns on the deep model), `CODE_MODEL`/`CODE_MAPS_MODEL` of ERI Code (tied to its
registry), the chat-feedback diagnosis and the quality REVISE step (`model_deep`). If no role setting exists the batch
role falls back to the configured chat model, so nothing breaks on deploy; production should set `BATCH_MODEL`.

**UI-ready**: the fields carry `section` (`models`, `privacy`) and `ui` (`registry-model` = pick from the model registry,
`thinking`); the later Settings > Models panel (SPEC 837 S2) is a thin layer over them. CI (`prompt-language-check`) fails
on a NEW literal model name in code (`model-name:allow` for a built-in default value; 100 old ones are in the baseline).

### 826.7 Privacy policy for private data: `private_data_models`

Local is a DEFAULT POLICY, not a block: ERI ships defaults that point at local models, and an operator may choose an API
model for any role (their choice and responsibility). `private_data_models` (instance-wide, admin only) =
`local_only` (default) | `allow_cloud`. A job that processes private content (mail, call transcripts, chat text,
documents, coding sessions) calls `assert_model_allowed(role, "private", ...)`: with `local_only` a role resolved to a
non-local model is refused with «Role X uses a model that is not local ... change the role to a local model or set
Privacy > Allow cloud models for private data»; with `allow_cloud` it runs and the first use of each (role, model)
writes one audit line. Public jobs (news ranking over public feeds) are never blocked. Cloud models keep their own
budget and confirmation rules (SPEC 73/200): the policy only decides whether private data may reach a non-local model at
all. «Local» is the role's `*_LOCAL` flag, a model listed in `LOCAL_MODELS`, and never a registry model marked paid:
there is no name or prefix test anywhere. `CAPTURE_LLM_ALLOW_CLOUD` still works as the older spelling of `allow_cloud`.
Per-job overrides and the admin notice of the first cloud use come with the Privacy panel.

**Where the check is wired today (be exact):** the coding-session summary (mem0-api `capture.py`, this PR) and, in the stacked
old PR 1014, the document jobs of mem0-ingest (distill, classify, auto-tag) and the graph extraction of mem0-api. NOT yet wired:
the brain-assist batch sites (calls, memory-end, messaging, mail, proactive, Monica sync, ...: each has to be classified
private or public first; news ranking over public feeds is public), the mem0-api journal. Until then those jobs follow the
role's model without the policy check; a cloud model in `BATCH_MODEL` also needs `BATCH_MODEL_LOCAL=0` for the policy to see it.
Known limits: mem0-api and mem0-ingest resolve roles from the environment only (they do not read the saved instance
values), so a model saved later in the Models panel reaches brain-assist first; thinking, timeout and the local flag exist
for the batch role only, the other roles have a name each.

### 826.2 The coding-session summary is on, and loud

`capture.summarise()` asks the privacy policy (826.7): the transcript may hold secrets, so by default only a local
model sees it. With `LLM_MODEL=eri-nothink` and a name-prefix rule the LLM branch could never run: a session that reached
`/v1/capture/end` got the deterministic summary only. With the alias fix it runs. Reality check (2026-12-02): `capture_events`
and `capture_sessions` both have 0 rows, i.e. nothing calls `/v1/capture/*` today (the `eri-capture` clients and the ERI Code CLI
capture are not enabled). The Claude Code SessionEnd hook posts straight to `/v1/sessions/` and never touches this code, so
this change does nothing for hook-logged sessions until a capture client is switched on. Every way out of it is now logged
(`LLM summary OFF`, `no usable JSON summary`, `the LLM call failed`) instead of silently returning the
deterministic text. Verified on a synthetic session with a prompt injection inside: summary, decision, next step
and a lesson came back; the injected «lesson» was ignored.

### 826.3 Prompt language policy (confirmed)

Prompts are English. What a prompt makes the model WRITE follows one of two rules, never a fixed language:
(a) text stored from a third party's source (facts, summaries, entities, graph labels) is written **in the language
of the source text** (dominant language if mixed; «do not translate»); (b) text for the owner follows the person's
language (`lang.person_language`, §823). JSON keys and enum values are English.
**Measured** (60 synthetic documents, triage held at the ground truth, local base model, T=0): the first wording
(«concise, in the language of the document: do not translate») REGRESSED the extraction against the Italian-forced text it
replaced (precision 0.97 -> 0.82, wrong facts on leaked negatives 1 -> 7, must-facts 18 -> 14 of 30). The wording shipped
here («one self-contained sentence in the language of the document, never translated; names, numbers and dates as
written») matches the old text on precision (0.97), wrong facts (1) and must-facts (19 vs 18), puts 98.8% of the facts in the
document's language (61.9% before) and sends fewer proposals from leaked negatives (32 vs 43). One check is a little worse:
the raw answer is a strict JSON array 91.7% of the time against 96.7% (the tolerant parser reads the rest). Raw answers and
harness: old PR 1014 (`mem0-ingest/eval`).
Fixed here: distill `fact` («Italian, concise» -> language of the document), the empty-known-keys placeholder
(«nessuna ancora» -> «none yet»), health insights («Write in Italian» -> `HEALTH_INSIGHTS_LANGUAGE` or the language
of the notes), the hierarchy persona example, the research-brief vision prompt. `DISTILL_VERSION` is `v6.1-doc-gate`
(a stamp: no re-run).

### 826.4 `prompt-language-check` covers the service code

`.github/scripts/prompt-language-check.py` now also scans mem0-api, mem0-ingest, eri-rag-api, `packages/brain_core`
and `scripts/` (every non-test file that contains an LLM call: a string that looks Italian/French, or that names
Italian/French as the output language, fails) and brain-assist (Italian instruction openings and fixed output
languages only: it holds many Italian user texts). Exceptions: `prompt-lang:allow` on the line (data values, golden
fixtures, Studio `it` templates), or `.github/scripts/prompt-language-baseline.txt`, a ratchet that may only shrink
(a stale line fails). Baseline today: 6 entries, all in files owned by open work.

### 826.5 Not covered here (follow-ups)

The hook `/root/.claude/hooks/log-coding-session.py` and the cron copies under `/mnt/user/appdata/second-brain/scripts`
live outside the repo (defaults to the legacy alias). `wa-analisi` is private. Prompts of calls.py, monica_sync.py, jobs.py,
messaging_digest.py and the news prompts wait for `b47f09d22`/#1005/#1007/#1008/#1009 to merge.
