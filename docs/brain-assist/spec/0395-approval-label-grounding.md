## 395. The LLM approval label must be grounded in the request (2026-11-18, branch `fix/approval-summary-grounding`)

Follow-up of §394. For a tool-server write WITHOUT a stored preview, the approval label is a sentence written by a model
(`mcp_client/action_text.py summarize`, called from `registry._ask_approval`). With opaque arguments (`film_id: 5`) the model took
the names from the conversation and could name something other than what would run.

### 395.1 Grounding rule

- `summarize` extracts the *named things* of the model's sentence: quoted strings («…» "…" “…” '…'), multi-word Capitalized names
  (the first word of the sentence, a verb, is skipped), numbers of 3+ digits, e-mail addresses, URLs and file names.
- Each one must appear (case-insensitive, accents and whitespace normalized) in the redacted arguments (keys and values, nested) or in
  the tool title/description. If ANY is missing the sentence is discarded and the deterministic `fallback(title, args)` is used.
  No extra model call; secret values are still scrubbed.
- When the arguments exist but hold only opaque identifiers (numbers, uuid/hex, secret-keyed values; no readable string, nested
  included), the label is prefixed with the §394 marker `approval_unnamed` («target not named, check the parameters»), whatever
  produced the sentence.

### 395.2 Destructive tools

A tool whose risk is not `read` and whose name, title or description matches delete/remove/cancel/erase/drop/purge/wipe/destroy/send/pay
(en/it: cancella, elimina, rimuovi, invia, paga) NEVER has its label written by the model: the label is `fallback(title, args)` from the
title and the readable arguments only (plus the marker when opaque). Harmless writes keep the model sentence only if it is grounded.

### 395.3 Compatibility and tests

Additive: no wire change, `summarize` gets optional `name`/`risk`; the approval card still shows the frozen parameters verbatim.
Tests: `tests/test_approval_grounding.py` (incident, grounded kept, ungrounded discarded, destructive never calls the model, opaque
marker, secrets). Not verified: a live two-step flow on the server.
