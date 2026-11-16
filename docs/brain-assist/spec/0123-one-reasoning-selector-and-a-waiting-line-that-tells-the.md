## 123. One reasoning selector, and a waiting line that tells the truth (2026-10-29, branch `feat/reasoning-selector`)

**Report.** A plain message sent with the «Ragiona» chip off showed «Sta ragionando…» for the whole turn
(~100 s, 92 s of LLM), so it looked as if the server reasoned anyway.

**Diagnosis (measured on the stored turn).** With the chip off the Android app sends `thinking:false`; with
`ASSIST_REASONING_PARAMS` (params form, §37.3.2) the server maps it to the configured `model` plus `off`
kwargs (`enable_thinking:false`), and `_max_tokens` keeps the plain budget (`_thinks` = false). The stored
steps of that turn were four tool calls and **no reasoning step**: the model did not reason. «Sta
ragionando…» was the app's generic line shown before the first word (`Typing`, default text
`steps_thinking`), while the four LLM steps chose tools (two of them timed out). A turn without `thinking`
does not reason either: it runs on `ASSIST_MODEL`. There is no «Auto» reasoning level: «Automatico» is the
model picker's «no model chosen».

**Model metadata.** `caps()` (every chat row of `GET /v1/models/registry?use=chat`, `default_model` and
`auto`) adds two fields; the old ones are unchanged:

| Field | Value |
|---|---|
| `reasoning_options` | the selector's options in order: `off` when reasoning can be switched off (`thinking_toggle`), then the levels in configuration order, or `on` for a model with a toggle and no levels; `[]` = no reasoning |
| `default_reasoning` | the option a chat starts from with no choice and no preference: `off` (a turn without `thinking` does not reason), or the default level for a model that always thinks; `null` = no reasoning |

Older clients ignore them; newer clients derive the same list from `supports_thinking` /
`reasoning_levels` / `thinking_toggle` when talking to an older server. The person's defaults stay where
they were: `reasoning_default` / `reasoning_level` of `/v1/app/chat/prefs` (§37.3).

**One chip (web chat and Android ERI Chat).** The «Ragiona» toggle and the level chip become one selector
whose label is the mode of the next message: «No ragionamento», «Ragiona · Basso / Medio / Alto / Molto
alto» (`xhigh`; other level names as sent), or «Ragiona» for a level-less model. The menu lists
`reasoning_options` of whoever answers (the picked model, else «Automatico»). Picking `off` sends
`thinking:false`; a level sends `thinking:true` + `reasoning_level`; `on` sends `thinking:true`. A model
without reasoning hides the chip. The choice is still remembered per conversation (Android: the device
store of toggle and level; web: `sb-chat-reason-convs`, which now also holds a level name). An older server
without caps keeps the legacy toggle as a two-option selector (`off` / `on` → `REASONING_MODEL`), disabled
while a model is picked. The web chat moves from the legacy model switch to the turn fields when the server
sends caps (the same mapping as the app). ERI Code has no reasoning chip and is unchanged.

**Waiting line (Android).** Before the first word the line says «Sta ragionando…» only while a reasoning
step streams, or before any step of a turn sent with reasoning on; after a tool step «Sto lavorando…»;
otherwise «Sta scrivendo…». A server status line still wins. The web chat shows dots and the server status
only, and is unchanged.

Code: `brain-assist/assist/model_registry.py` (`caps`), `mem0-dashboard/js/chat/reasoning.js`,
`mem0-dashboard/js/chat/models.js`, `mem0-dashboard/js/tabs/chat.js`, Android `ChatModels.kt`,
`Composer.kt`, `StepTimeline.kt`, `MessageItem.kt`, `core/model/.../Code.kt`. Tests:
`brain-assist/tests/test_reasoning_selector.py`, `mem0-dashboard/tests/reasoning.test.mjs`, Android
`ChatModelsTest`, `StepTimelineTest`.

