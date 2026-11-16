## 115. Model picker: one compact line, a location tag instead of prose (2026-10-29, branch `feat/model-picker-compact`)

The picker (ERI Chat, ERI Code, both on Android and web) listed every model with a full descriptive subtitle
(«sul server (predefinito) · vede le immagini», «Gira su questo telefono, anche offline, con la cache del
brain. Niente strumenti del server; …») plus a footer paragraph about BYOK cloud models. Replaced everywhere
with **one line: the model's name, and a small location tag** — the radio/selected state already shows the
current pick, so no separate "default" marker is needed.

### 115.1 `ModelLocation`: one rule, three values

`SERVER` (runs on the owner's own server — a registry row that is neither `cloud` nor `paid`), `LOCAL` (runs on
this device — a generic word, not "phone": a future desktop app has its own on-device models), `API` (a paid,
bring-your-own-key cloud provider — any registry row with `cloud` or `paid` true). No server change: the
registry already returns `cloud`/`paid` per model (§73), so every client derives the tag itself instead of the
server sending prose; `location` is **not** added to `GET /v1/models/registry`.

- Android (`core/model`, KMP `commonMain`): `CodeModelInfo.location(): ModelLocation`
  (`shared/history/ModelLocation.kt`), wrapped by `ChatModels.location(m)` in the chat module so both ERI Chat
  and ERI Code (same `app-chat` module, different Gradle targets) use the one rule. The on-device entry is not
  a registry row: callers pass `ModelLocation.LOCAL` for it directly.
- Web (`mem0-dashboard/js/chat/models.js`): `modelLocation(cloud, paid)` and the `LOCATION` enum
  (`server`/`local`/`api`); `chatModelOptions()` attaches `location` to every row. Same rule, independent
  implementation (no shared JS/Kotlin runtime), tested on both sides.

### 115.2 What the row keeps and what it drops

Kept: the model's name (registry `label`, falling back to `id`), the radio/selection state, the existing
`PhoneAndroid` device icon on the on-device row, the paid badge (a compact chip, not prose). Dropped from the
row: the descriptive subtitle, the «(predefinito)» text (redundant with the radio), the vision indicator (no
existing compact icon pattern for it — dropped rather than inventing new UI for this pass), the price and the
"why unavailable" text (still shown at the point they matter: price and the privacy note in the paid-confirm
dialog, `available=false` still disables the row). `modelDetail()` (Android) and the executor/planner model
choice (`CodeScreens.kt`, `code-forges-model.js` — a *project settings* screen, not the picker) are unchanged:
this pass touches only the chat composer's model picker.

### 115.3 Strings

New: `model_tag_server`/`model_tag_local`/`model_tag_api` (Android, en + it) and
`tab.chat.models.location.{server,local,api}` (web, en + it) — it «Server»/«Locale»/«API», en
«Server»/«Local»/«API». Removed (now unused after the picker row simplified): Android
`model_auto_help`/`model_phone_help`/`model_default_detail`/`model_server`/`model_vision`/`model_byok_hint`;
web `tab.chat.models.paid`/`cost_short`/`unavailable_why`. `model_cloud_privacy` (Android, paid-confirm dialog)
and `tab.chat.models.privacy_note`/`confirm_note`/`cost_mtok` (web, same dialog) are untouched.

### 115.4 Tests

Android: `ModelLocationTest` (`core/model`, both branches of the rule) and `ChatModelsRulesTest.locationTagsServerAndApiModels`
(the chat module's wrapper). Web: `models.test.mjs` (`modelLocation`, and `chatModelOptions` carrying
`location` per row).

