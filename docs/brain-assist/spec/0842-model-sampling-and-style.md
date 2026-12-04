## 842. Per-model sampling and the chat «Style» slider (2026-12-04, branch `feat/sampling-style`)

The default temperature of a model is a SETTING OF THE MODEL, edited in Settings > Models > «Sampling», not a number in the
orchestrator. The chat gets a «Style» slider that moves the temperature a little around that default. Both follow the
server-driven pattern of the reasoning levels (§839): the server describes, the clients render and send back an id.

### 842.1 The sampling record

Every model has a record (`model_sampling.py`):

| field | meaning |
|---|---|
| `vendor_recommended` | `{thinking, nothink}` or null. Information only, shown next to ours. Qwen3.8 and Qwen4: 1.0 thinking / 0.7 not thinking |
| `default_thinking` | OUR temperature while the model reasons (local default 0.8) |
| `default_nothink` | OUR temperature while it does not (local default 0.6) |
| `min`, `max` | the slider never leaves this range (local models 0.2 to 1.2) |
| `adjustable` | the person may move the temperature with the Style slider |
| `adjustable_thinking` | the same while reasoning is on (an API model may fix it then) |
| `stored` | the owner edited the record |

- **Local models.** The record is our default (above) with the owner's edits from `local_models` (`sampling_model`) on top.
  A temperature saved on the model with the older per-model sampling is read as the default of that mode.
- **API models.** The registry derives the record from the provider; only `adjustable` can be true when the provider lets a
  request set the temperature: OpenAI 0-2 (a reasoning model, o-series or gpt-5, ignores it: not adjustable), Gemini 0-2,
  Mistral 0-1.5, Anthropic 0-1 and FIXED at 1.0 while extended thinking is on (`adjustable_thinking` false), DeepSeek and xAI 0-2
  but fixed while reasoning. A provider this table does not know (a registry-file model, OpenRouter) is not adjustable: the slider is hidden but the request keeps the temperature it always carried (no field is dropped unless the provider is known to ignore or fix it). Our default on an API model is 0.4, the value a chat request always carried. The
  owner may edit `default_thinking`, `default_nothink` and `adjustable` (clamped to the provider's range) in
  `paid_models.sampling` (JSON column).
- **Reset to vendor** writes the vendor's two figures as our defaults (`sampling_reset: "vendor"`); `"default"` drops the
  owner's edits. Both exist on `PATCH /v1/models/local/models/{id}` (`sampling_model`, `sampling_reset`) and
  `PATCH /v1/models/paid/models/{id}` (`sampling`, `sampling_reset`). `GET /v1/models/local` rows carry the record as
  `sampling` (the older per-surface values of a row are now `sampling_params`); the paid model rows carry it as `sampling`.

### 842.2 The server always sends the temperature

`llm._payload` on a CHAT request (`SURFACE == "chat"`, set around the chat loop) takes the temperature from
`model_sampling.temperature(model, thinking, style)`: the model's default for the mode, moved by the stop, clamped to
`min..max`. It is sent explicitly on every request; the backend's `--temp` (llama-swap) is only a fallback for callers that
go around brain-assist. The Chat row of Settings > Local models no longer has a temperature field (the model's Sampling replaces it). An API model that is not adjustable (in that mode) gets NO temperature field. Unchanged: structured
calls (extraction, condensation, pointing) keep their own fixed temperature; ERI Code and QuERI keep the per-surface values;
`top_p`, `top_k`, `min_p` and the penalties still come from the surface setting and the person's style profile (§199). If a
person chose a sampling profile (§199), the stop moves from the profile's temperature.
This replaces the owner decision of 2026-12-01 (chat thinking temperature 1.0): the Chat thinking temperature is the model's
`default_thinking`, 0.8 for the Qwen3.8 ThinkingCap driver.

### 842.3 The Style slider

- **Stops** (the server's, `model_sampling.STOPS`, step 0.2): `-2 Precise` (-0.4), `-1 Sober` (-0.2), `0 Neutral` (default),
  `+1 Creative` (+0.2), `+2 Very creative` (+0.4), clamped to the model's range.
- **Wire.** Every chat row of `GET /v1/models/registry` (and `auto`, `default_model`) carries `style_adjustable`,
  `style_adjustable_thinking` and `style_options` (`[{id, label: {lang: text}, default}]`, empty when the model is not
  adjustable). A client shows the slider when `style_adjustable` (reasoning off) or `style_adjustable_thinking` (reasoning on)
  is true; no temperature, step or label table is in any client.
- **Sending.** A turn (`WS text/audio_end`, `POST /v1/assist`) carries `style: <id>`. An id the server does not know is 0;
  absent = the chat's own stop, else the project's default, else 0. A model that is not adjustable ignores it.
- **Storage.** Per conversation: `conversation.style` (kept in the conversation `meta`; set by a turn that carries it and by
  `PATCH /v1/history/conversations/{id} {style}`, `null` = back to the project's). Per project: `project.default_style`
  (`PATCH /v1/history/projects/{id} {default_style}`, `null` clears; column added by history migration 18). A new chat in a
  project starts at the project's stop; the stop can change in the middle of a chat and applies from the next message, and a
  regeneration uses the chat's stored stop.
- **Clients.** Web: the picker's «Style» row next to «Effort» (`chat/style.js`), the project page chip «Default style».
  Android and iOS (shared KMP sheet, `ModelPickerSheet`): a «Style» group in the model sheet built from the server's options. They
  store a pick with `PATCH …/conversations/{id} {style}` (or `style` in the create body of a new chat) and do not send `style`
  on a turn: the server reads the chat's stored stop. The chat reports `style` (its own) and `style_effective` (its own, else the
  project's default), which the apps show. The project's default stop is edited on the web only (no Android/iOS project UI yet).
  The on-device models (offline) have no server and no slider.

### 842.4 Operator note

Edit a model's sampling in Settings > Models (local models: «Sampling» block under the table; API models: under the model).
Nothing needs a restart. To change the wording or the stops, edit `model_sampling.py`. Host actions (llama-swap `--temp`) are
in `docs/dev/OWNER-ACTIONS-sampling.md`.

### 842.5 Tests

`brain-assist/tests/test_model_sampling.py` (resolution, clamping, cloud rules, payload, turn resolution, routes),
`mem0-dashboard/tests/style.test.mjs`, `sampling-model.test.mjs`. Not verified here: the Android/iOS build and tests run only
in CI (no JDK on the authoring host); no GPU or model was used.
