## 198. Everyday driver: busy offer, cloud lane, crash detector (2026-11-15, branch `feat/everyday-driver`)

Goal: ERI as the daily driver of two people on two GPUs, with the API as a *chosen* escape, never a silent one.

- **Cloud calls skip the GPU semaphore.** `llm.chat` / `chat_stream` take a slot of `LLM_MAX_CONCURRENT` only for a local model;
  an API (paid) model (`model_registry.is_paid`) runs at once, so a full local lane never queues a Sonnet/DeepSeek call.
- **Busy offer (`busy_offer.py`).** When a person's FIRST model step of a chat turn waits `LLM_BUSY_OFFER_S` (default 30) in the
  local queue, `llm._admit` raises `llm.busy_offer` and the turn ends with a two-option card (`ask_user` machinery, id `ask_busy_…`):
  «Usa il modello API» / «Aspetto il modello locale». The answer re-asks the ORIGINAL question (the last user message of the
  history): on `BUSY_FALLBACK_MODEL` (provider budget checked: `ensure_budget`), or on the local model with no second offer.
  Offered only when: `BUSY_FALLBACK_MODEL` is set, the client renders cards, the turn is on a local model, the person may use it
  (`chat_model_ok`, or listed in `BUSY_FALLBACK_USERS` — the click is the consent, the registry's paid-user gate is bypassed for
  this one model only). Never on later steps (tool work would be lost), background lanes, auto-resume, consult sub-turns.
  Timing: it counts the queue wait only (nothing to do with a cold prefill).
  The answer is trusted on nothing from the client: the card id must be one this process issued to this person (spent by the
  first answer, lost on restart = plain text on the local model) and `permitted()` is re-checked.
- **Loop wrap-up hint.** When the loop guard stops a tool and the person has an API model, the wrap-up step note adds: if you
  could not work out how to do it, say so and suggest «Secondo parere» from an API model (per-step note, prefix cache untouched).
- **Temperature.** A LOCAL model in thinking mode (template kwargs, or one of the default model's thinking ALIASES `eri-high`…) gets `temperature 0.6, top_p 0.95` (low temperature loops inside `<think>`);
  everything else stays at 0.4. API models never get the change (Anthropic wants 1 with extended thinking).
- **pi-advisor Crash Detector** (`code-sandbox/pi-advisor`). Advisor OFF + the executor fails 3 edits/test runs in a row (or 4 of
  the last 6 with no passing run; plain `grep`/`test -f` exits do not count): the person is asked (`ctx.ui.confirm`, 60 s,
  cancel = no) to enable the advisor for THIS session (RAM only, `advisor.json` untouched) and the model is steered to call
  `advisor({stage:'recovery', question})`. On «no» (or no UI) the model is steered, at prompt level, to stop retrying, say what
  blocks it and suggest the API advisor. Once per run. Also: failed bash keeps its last error lines (secrets masked) for the
  advisor, `./gradlew` counts as verification, the tool takes an optional `question`.
  Wired for ERI Code in §203.
- **agentmemory-gateway** caches `session_id → agentId` (positive hits only, `GATEWAY_POLICY_TTL`).
- Tests: `test_busy_offer.py`, `test_llm_admission.py` (offer, cloud lane, temperature), `test_ask_user.py` (the whole card
  flow), `advisor-signals.test.mjs` (`node --test code-sandbox/pi-advisor/tests/advisor-signals.test.mjs`), gateway test.

