## 990. One model catalog and one picker for ERI Chat and ERI Code (2026-12-20, branch `feat/unified-model-picker`)

Chat and Code listed different models, with different sliders and a different Cloud group, because each surface read its own
shape of the registry and the web's Code had a menu of its own. There is now ONE catalog and ONE picker per platform; what
differs between the surfaces is data the catalog declares.

### 990.1 The catalog

`GET /v1/models/registry?use=chat|code` (and `GET /v1/code/models`, the same call) answer with the SAME row schema (name,
location data, price, description, reasoning options, Style stops, `code_roles`, availability) and the SAME top-level keys
(`results`, `defaults`, `default_model`, `auto`, `attachments`, `space_scoped`, `surface`). Code rows add `start_reasoning`,
`variant_of` and the key marks (`available`, `reason`, `reasoning_denied`, §19/12 `key_access`). Built in `assist/model_catalog.py`.

### 990.2 What a surface declares: `surface`

`{name, sliders: {reasoning, style}, default_row, pins, on_device, roles}`. Chat: both sliders, a default row (no `model` sent),
pins, the phone's own model. Code: no Style slider (a session's sampling is the owner's «ERI Code» profile), no default row (a
session always names its executor), pins (the SAME list as Chat's), no on-device model (it runs without the server's tools, so
it is never an executor), roles `executor` and `planner`. A model is on a surface when it declares the capability (`uses`,
`code_roles`); the owner's per-surface switches are the one explicit way to hide a capable model. The block is additive: an
older client ignores it and an older server (no block) gets each client's own defaults.

### 990.3 Clients

Android and iOS share `core:chatui`: one `ModelPickerSheet`; `surface` gates its parts, ERI Code feeds it the person's pins
(`pinned_models` of the chat preferences). The web's chat and Code share `composer-menus.js` `modelPickerHtml` and
`models.js` `rowOption`; Code's `data-act`s carry the prefix `cmp-` so the chat page that hosts it never answers them.

### 990.4 One key

ERI Code's runner and brain-assist call LiteLLM with the same key (alias `brain-assist`); `key_access` still checks the models
a Code row would call against what the key allows, so a model the key lacks is marked, not offered.
