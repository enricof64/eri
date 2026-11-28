## 718. Image mode in the web chat composer (and the desktop apps) (2026-11-28, branch `feat/image-web`)

«Generate image» (§712) in the web chat composer. The web chat page (`mem0-dashboard/js/chat/page`, served at
`chat.html` and inside the dashboard's Chat tab) is also what **ERI Chat / ERI Brain desktop** load
(`apps/eri-desktop` is a Tauri shell around those pages, SPEC §289) and what the desktop quick chat bar reuses:
one implementation covers web and desktop; nothing to add in Rust. Server contract: §711, §712.1 and §717.

Not done, on purpose: editing, size or count pickers, a gallery, a per-model price.

### 718.1 Contract

- Capability: `GET /v1/app/image-models` (also allowed through the dashboard's nginx `/assist/` list). Asked with
  the other lists at start and on a refresh, and again after a space switch (a work space answers off). A 404,
  an error, `enabled:false` or no model = the entry is not drawn.
- Entry: an «image» button in the composer's tool row (after Deep Search). Disabled while a turn runs, with a file
  in the field, while editing or in a read-only chat. It turns the mode on for the NEXT message only (also off
  on opening another chat, on a new chat, on attaching a file, or when Deep Search is turned on; the two exclude
  each other).
- While on: the button becomes a filled removable chip «Image» (click = off), the placeholder reads «Describe the
  image to generate», the chat's own model/reasoning/second-opinion selectors are replaced by the image model
  selector: exactly the server's models, «paid» on the billed ones; a single model is a plain label.
- The turn: WebSocket `text` with `mode: "image"` and `image_model` (always named, the default included), no
  `model`/`thinking`/`reasoning_level`. Only a plain typed send: never an edit, a regenerate, a card answer or
  with files. A paid alias answers with the Yes/No card and the person's «yes» is a normal message (§712.1);
  the page sends the mode for one message only so the «yes» is not a new prompt.
- The user bubble shows «Image» (also from history: `mode: "image"`). The picture is the §711 HTML artifact the
  chat already renders.
- Pure logic: `js/chat/image-mode.js` (offer, chosen model, availability, turn fields).

### 718.2 Tests and what is verified

`mem0-dashboard/tests/image-mode.test.mjs` (offer, model validation, availability, turn fields, paid label),
the existing allow-list test (`assist-allowlist.test.mjs`) which caught the missing nginx route, i18n gates,
ui-lint. Not verified: any real browser or desktop window (no headless browser on the build host, so no
screenshot); the real backend. The Rust shell is untouched.
