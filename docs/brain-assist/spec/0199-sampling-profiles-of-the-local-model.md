## 199. Sampling profiles of the local model (2026-11-15, branch `feat/everyday-driver`)

Before: llama-swap starts `qwen38-27b` with the vendor's thinking values (`--temp 1.0 --top-k 20 --top-p 0.95 --min-p 0`),
but brain-assist sent `temperature 0.4` on every request (a request parameter beats the server flag), and ERI Code sent
none. LiteLLM passes `temperature`, `top_p`, `top_k` and `presence_penalty` through (measured: `top_k=1` at temperature 2 is
deterministic). No setting was editable by the person.

- **Profiles** (`assist/sampling.py`): `preciso`, `bilanciato`, `creativo`, each with a `think` and a `plain` set (Qwen asks for
  different values with and without thinking). `bilanciato` = the vendor values, except the plain `presence_penalty` 0.5
  (vendor 1.5 distorts numbers, names and code). `preciso` = temperature 0.6 thinking / 0.3 plain. Defaults: chat
  `bilanciato`, ERI Code `preciso`. Local models only: an API model keeps the provider's defaults.
- **Preferences** `sampling_chat` / `sampling_code` in `/v1/app/chat/prefs` (`""` clears); `GET /v1/app/chat/sampling` lists
  the profiles with their values. Web: Impostazioni → Preferenze chat → «Stile del modello locale» (two menus + a note).
- **Chat**: the orchestrator sets `llm.SAMPLING` around its own LLM steps; `_payload` applies it to local models, picking
  `think`/`plain` from the model actually used. Structured calls (extraction, condensation, routing) never see it and keep
  their fixed 0.4. **Every chat turn has a profile** (the default `bilanciato` when the person chose none), so deploying this
  changes the chat from 0.4 / 0.6 to the profile's values. A step that offers tools gets `presence_penalty 0` (its JSON repeats
  quotes, keys and ids on purpose) but keeps the profile's temperature. Only code paths outside the chat turn keep the legacy values.
- **ERI Code**: `model_choice.with_sampling` puts the profile in the session's model entry; code-runner's `model_routes`
  carries it (also for models without an `upstream`) and the egress proxy sets it on every request, over whatever the
  sandbox's agent sent. Chosen at session creation and at each model change (an open session keeps its values until then).
- Also: `tests/test_mail.py` launches its fake himalaya through a `/bin/sh` launcher that restores the loader path of a
  shared-libpython runtime (21+2 failures on the Unraid host), and `test_web_approvals.py` waits on the approval status
  instead of draining tasks across event loops.
- Tests: `test_sampling.py`, `test_chat_prefs.py`, code-runner `test_model_switch.py`, dashboard `chat-prefs-model.test.mjs`
  and `assist-allowlist.test.mjs` (nginx allowlist: `app/chat/sampling`).

