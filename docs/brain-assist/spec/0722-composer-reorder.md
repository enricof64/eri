## 722. The composer, reordered: the «+» menu, a model picker with «Effort» (2026-11-28, branch `feat/composer-web`)

Web chat page (and so the desktop apps, which load it). The app (KMP) follows in its own PR with the same rules.

### 722.1 Rules

- **Under the field**: `+`, dictation, the model pill, the active pills, the context ring, send. Deep Search, Second opinion and
  the reasoning level are no longer permanent pills.
- **«+» menu**: Attach file, Link folder, then Generate image (§712/§718), Deep Search, Second opinion. The active one carries a
  check. Not offered: files and folder in image mode; Second opinion without an open conversation, without messages or without
  an available API model; Generate image when the server does not offer it.
- **Deep Search** on = a filled pill with ✕ (no options: it has none). It turns itself off after the message, as before.
- **Second opinion** is armed from «+» → «Second opinion» → pick an API model: a filled pill «Second opinion: <model>» with ✕
  (click the name to change the model). Send runs it (`POST …/second-opinion`, the same paid confirmation as before); the
  field's text is not used. Image mode, Deep Search and an armed second opinion exclude one another.
- **Reasoning**: no pill. The level is the «Effort» row at the top of the model picker (value + «Recommended» when it is the
  model's default level), opening the levels screen. The model pill shows a small amber dot and the level's word only when the
  level in force is NOT the recommended one. A model without reasoning has no Effort row.
- **Model picker**: title «Select model» with ✕; groups «Local» (the owner's server) and «Cloud API» (the first three API models
  and the selected one), «More models» closed by default; each row = name, tag (local/API), one-line description, price
  (the registry's, never invented) and a check. A popover above the pill on desktop and wide web; a full-width bottom sheet up
  to 640 px. «Second opinion from» lists the available API models and is no longer a section of the model list.
- **Descriptions**: `description` of a registry row (§722.2) in the page's language; empty = the row shows tag and price only.
- Nothing about costs, caps, access or the models offered changes.

### 722.2 Server

`GET /v1/models/registry` rows may carry `description: {it, en}` (blocco S). Absent = no line.

### 722.3 Code

`mem0-dashboard/js/chat/composer-menus.js` (pure builders, tests/composer-menus.test.mjs), `page/main.js` (pill row), `page/events.js`
(`data-act` handlers), `page/messages.js` (`secondModels`, `askSecondOpinion`), `css/chat.css`, strings `tab.chat.plus.*`,
`tab.chat.pick.*`, `tab.chat.second.{placeholder,pill,change,remove,pick_title}`, `tab.chat.deep_research.remove`.
