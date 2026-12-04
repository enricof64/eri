## 828. Reasoning on by default, Qwen without xhigh (2026-12-02, branch `web-thinking`)

A new chat starts with reasoning ON at the model's recommended level (Qwen: `high`) instead of OFF, for the web chat
and the app; a person who SAVED a choice keeps it. Qwen exposes `low / medium / high` and not `xhigh`, and a level a
model lacks is mapped to the nearest one it has instead of failing. The reasoning row already lives inside the model
picker on both clients (§722); this section only aligns its wording and defaults. Not done, on purpose: ERI Code's
own selector and defaults, the voice pill, car mode and every request that sends no `thinking` field.

### 828.1 Contract

> Superseded in part by §839: the family rule («Qwen without xhigh») and the nearest-level mapping are gone; the
> server's per-model record decides the levels and any other id resolves to the model's default.

- **One default, on the server.** `chat_prefs.DEFAULTS["reasoning_default"]` is `true` (was `false`). The web
  (`normalizePrefs`, `S.chatPrefs`, `newChatReason`) and the app (`ChatPrefs.reasoningDefault == true` ->
  `ConversationVmLoad.applyDefaults`) both read it, so no Compose change. `reasoning_default: true` means «on, at
  `reasoning_level` if saved, else the model's recommended level» (`default_reasoning_level`: Qwen `high`). A stored
  `false` is kept (`chat_prefs.reasoning_explicit`). `reasoning_level` unchanged (null = the model's default).
- **The recommended level is the registry's.** `caps()` is unchanged: `default_reasoning_level` is what the picker
  marks «Consigliato / Recommended»; `default_reasoning` stays `off` (what a turn that sends nothing does, §123).
- **Per conversation, never per message.** The web pins «on, the model default» to the level it means at the first
  message (`saveReason`) and then sends the same `thinking` + `reasoning_level` on every turn; the app stores its
  toggle and level per conversation. A conversation with no stored choice stays off (no flip mid-chat: a changed
  `reasoning_effort` changes byte 0 of the prompt and drops the cached prefix, §745).
- **Fast paths do not change.** They send no `thinking` field (`ws._turn_thinking`, the voice pill, car mode, the
  batch roles, titles and summaries use their own aliases/levels): a turn without `thinking` is still non-thinking.
  Only clients that send the field explicitly (web chat, app chat) are affected.
- **ERI Code does not follow the new default.** `model_choice.default_option` honours `reasoning_default` only when the
  person saved it (`reasoning_explicit`); the Code selector and its code are untouched.
- **Qwen without xhigh.** `model_registry.limit_levels` drops `xhigh` / `max` from the levels of a Qwen model (id, label,
  preset or `max_level: high` says so); `high` keeps sending the template's top value (`reasoning_effort: xhigh` inside
  the preset), so the prompt is the one it always was. Other models keep what they declare.
- **Clamp, never an error.** `nearest_level` / `clamp_option` map a level the model lacks to the nearest one (a tie to the
  lower): `resolve_thinking(_kwargs)`, `/v1/chat/completions` (`reasoning_effort: xhigh` is now accepted, it was a
  422), ERI Code `entry()` / session create / `set_model`. An unknown level name still errors as before. The web maps a
  stored `xhigh` (per conversation, saved default) with `nearestLevel` on read.
- **Wording.** The picker row is «Ragionamento» / «Reasoning» (was «Impegno» / «Effort»), the same words as the app.
  The standalone `change` handler of a reasoning `<select>` in the chat is removed (dead since §722).

### 828.2 Latency and cost

`high` is slower to the first word than off (the model reasons before it answers; a measured `xhigh` Qwen turn adds
roughly 28-40 prompt tokens and a thinking phase of seconds). The person can switch it off in the picker or save «no»
in Settings -> chat («Thinking on in new chats»). API models are NOT hard-coded either way: see 828.4. Their thinking
tokens are billed as output, so the owner chooses per model (the default of an API model is `medium`).

### 828.4 The default is a setting per model

- **Field.** `default_reasoning_level` (`off` | a level; '' = the class default) is stored with the model config: API
  models (own, space or shared key) in `paid_models.default_reasoning` (additive column, no migration of data), local
  models in `local_models.json` (`default_reasoning`). Set where models are configured: Settings -> Models (API models:
  add / edit; local models: the table), `PATCH /v1/models/paid/models/{id}` and `PATCH /v1/models/local/models/{id}`
  (`default_reasoning_level`), and on `POST /v1/models/paid/models`. Only levels the model supports are offered; a level it
  lacks is mapped to the nearest (`model_registry.apply_default`), `off` is ignored for a model that cannot be disabled.
- **Class defaults when nothing is stored:** local = the model's declared recommended level (Qwen `high`), API = `medium`.
  No stored data changes.
- **Read back.** The registry rows (`/v1/models/registry`) carry `default_reasoning_option` (what a new chat starts at: the
  per-model value, else the class default) and `can_disable_thinking`; the picker's «Consigliato» mark, the web
  `newChatReason` (`default` resolved against the model that answers) and the app (`ModelThinking.defaultReasoningOption`:
  `recommended()` and `applyDefaults`, which does not switch reasoning on for an `off` model) use it. The person's own
  saved choice (`reasoning_default` / `reasoning_level`), a per-conversation pick and ERI Code are unchanged.
  A request with `thinking: true` and no level resolves to the model's default level.
- **Capability honesty: `can_disable_thinking`.** A model that cannot run without reasoning has no `off` option, never
  starts there, and the default select does not offer it. Source of the table, in the order it is read: (1) the owner's
  answer per model (`paid_models.can_disable`, a checkbox next to the default); (2) otherwise the name table
  `paid_models._ALWAYS` (SPEC §286: OpenAI o-series, gpt-oss, DeepSeek R1 / reasoner, any `-thinking` variant: they reason
  whatever the request says, so there is no `off` to offer); (3) otherwise **can disable** (unknown = true). Not guessed
  beyond that: Claude models take thinking disabled in the API (extended thinking is opt-in; the newest use adaptive
  thinking) so they stay can-disable; Gemini 2.5-class models may not be fully switchable on some tiers and DeepSeek
  V-series differ from R1: they are NOT in the name table, so they show `off` until the owner unticks the box. The table
  was not cross-checked against LiteLLM's model info in this change.

### 828.3 Tests and what is verified

`brain-assist/tests/test_reasoning_clamp.py`, `test_chat_prefs.py`, `test_reasoning_params.py` (xhigh no longer 422);
`mem0-dashboard/tests/reasoning.test.mjs`, `chat-prefs-model.test.mjs`, `local-models-model.test.mjs`; Kotlin `ModelPickerTest` (run in android-dev:local under the gradle lock). The app's own «Default reasoning» select per model is not built: the owner sets it on the web, the app reads it. Not verified without a browser / device: the
rendered picker and the first-token latency on a real new chat.
