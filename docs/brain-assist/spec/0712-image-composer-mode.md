## 712. Image mode in the composer (2026-11-28, branch `feat/image-ui`)

The «+» menu of the chat composer gets «Generate image»: the message then IS the prompt of a picture
and the server draws it, instead of the model deciding whether to call `generate_image` (§711). The
client part (entry, chip, model picker) is in the shared Kotlin module `core/chatui` (Android and
iOS); this section is the server contract it relies on.

Not done, on purpose: image editing, size/count pickers in the composer (the default 1024x1024, n=1),
a per-model price, a gallery.

### 712.1 Contract

- **No hourly cap by default.** `IMAGE_GEN_MAX_PER_HOUR` is 0 = unlimited (it was 10). The value is an
  installation setting like the others of System → Instance (`brain_core.instance`, field
  `image_gen_max_per_hour`, int 0-10000): environment > value saved in the dashboard > 0. brain-assist
  reads it through `instance.resolved()` (refreshed from mem0-api every 2 minutes). Byte and timeout
  caps stay environment-only.
- **Which models.** `IMAGE_MODEL` is the default; `IMAGE_MODELS` (CSV) adds aliases;
  `IMAGE_MODELS_PAID` (CSV) flags the aliases that are billed (also paid whenever `paid_models`
  knows them; `IMAGE_GEN_PAID=1` still flags `IMAGE_MODEL`). `image_gen.allowed_models()` is the only
  list: rows `{id, label, paid, default}`, no key, URL or price.
- **`GET /v1/app/image-models`** (any signed-in person) → `{enabled, default, models[]}`. `enabled` is
  true only when `IMAGE_GEN` is on with a model, the person is in `IMAGE_GEN_USERS` (default: the
  owner) and the space allows the tool (a work space does not); otherwise `{enabled:false, default:"",
  models:[]}`. This is the client's capability: the entry is not shown when it is false.
- **Request.** `mode: "image"` plus an optional `image_model` (alias) on a WebSocket `text` and on
  `POST /v1/assist`. Any other `mode` value is ignored. With a non-empty text the turn sets
  `ToolContext.image_mode/image_model` (never writable by the language model) and, like Deep Search,
  the server runs `generate_image` itself with `{prompt: text}`; the model only acknowledges in one
  sentence. The result is the same one as §711: one HTML artifact per image in the conversation.
  `timings.mode = "image"` and the user message keeps `mode: "image"` in the history.
- **One picture per turn.** The tool stays offered (with tool packs on, taking it out would keep the
  `images` pack away from the person's «sì» turn); a second call by the model in an image-mode turn is
  refused in the handler (`ctx.image_called`).
- **Same guards.** `IMAGE_GEN`, `IMAGE_GEN_USERS`, space, agent permission, hourly limit, one at a
  time, audit. Off / not enabled → nothing is drawn and the model says so.
- **Model check.** `image_model` is validated against `allowed_models()` inside `generate_image`: an
  alias outside the list draws nothing («not available»). The `model` the language model might write
  in its own arguments is ignored.
- **Paid alias.** The picture is not drawn on the first message: the server prepares the usual
  draft (Yes/No card, `confirm`) naming the alias; the person's yes (a normal message, no image
  mode) draws it with the alias stored in the draft. No hidden cost. The client therefore sends the
  image mode for ONE message only (like Deep Search): if it stayed on, the «sì» would be a new prompt.

### 712.2 The client (shared Kotlin, `core/chatui`)

Android and iOS draw the same `Composer`; no platform branch.

- The «+» menu gets «Genera immagine» / «Generate image» only when `GET /v1/app/image-models` says
  `enabled` with at least one model (a 404, an error or an offline app = not offered). It is asked at start,
  on coming back to the app and on a new chat (a space switch starts one: a work space answers off). It is
  not offered offline, with the phone's own model picked, with a file in the field, while editing, in ERI Code
  or in iOS focus mode (no chips there).
- Picking it turns on the mode for the NEXT message only (like Deep Search; also off on opening another
  chat): a filled chip «Immagine» with an X in the selectors row, the placeholder «Descrivi l'immagine da
  generare», the attach entries hidden, and a small model selector listing exactly the server's models, with
  «a pagamento» on the paid ones (a single model is a label, not a menu). The chat's own selectors (Deep Search,
  reasoning, model, second opinion) are hidden meanwhile. Deep Search and image mode exclude each other.
- The message goes out with `mode: "image"` and `image_model` (always named, the default included). The user's
  bubble carries the badge «Immagine» (also from the archive: `mode: "image"`). A picture request is never put in
  the offline queue; the outbox keeps `image_model` for a re-send.
- Differences from before: Android and iOS get the new «+» entry (only when offered), the chip, the selector and the
  bubble badge; nothing else moves (the existing parity screenshots are byte-identical, `image-mode` is a new one).

### 712.3 Tests and what is verified

`brain-assist/tests/test_image_gen.py`: no limit by default, the dashboard value and the environment
over it, the allowed list, refusal of an arbitrary alias, the model reaching the backend, paid draft
keeping its alias (also through two real `/v1/assist` turns), the capability route (flag, person), image mode end to end over `/v1/assist`
(drawn without the model deciding, off, not enabled, bad alias), the WebSocket whitelist.
`packages/brain_core/test_instance.py`: the int field. Dashboard: `tests/istanza.test.mjs`. Client: `ImageModeTest` (`core/chatui`).
Not verified: a real image backend (`local-image` does not exist yet), the WebSocket path against a
real client (the whitelist helpers are tested, the turn path is the one REST uses).
