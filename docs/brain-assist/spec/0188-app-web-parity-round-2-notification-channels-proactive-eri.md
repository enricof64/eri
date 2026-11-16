## 188. App ↔ web parity, round 2: notification channels, proactive ERI, account pages, ERI Note's pushes, device reports, Mappe in ERI Brain (2026-11-09, branch `feat/parity-2`)

The rest of the gaps §182 and §185 left (rule §182.1: the web edits first, the apps in parity over the same API). Entry points and pref keys of the apps are unchanged.

### 188.1 Notification channels and proactive ERI in the apps

- Shared cards in `:core:onboarding` (`ui/prefs/PersonPrefsCards.kt`): **«Canali delle notifiche»** (`GET/PUT /v1/app/notify/prefs`: per category push / WhatsApp / both, the morning brief on/off and time, which apps of which phones receive pushes) and **«ERI proattivo»** (`GET/PUT /v1/proactive/prefs`: on/off, the sources — server alerts for the install owner only —, the evening summary and its time, quiet hours; budgets and the VIP / blocked / keyword lists are shown by size and edited on the web) with **«Cosa ha fatto ERI oggi»** (`GET /v1/proactive/events`): a pending reminder proposal is accepted or dismissed here, a reply draft is reviewed on the web.
- Where: ERI Brain (profile sheet, after «Notifiche»), ERI Chat (Impostazioni → Notifiche, and a new «ERI proattivo» page), ERI Note and ERI Task (channels only, under their «Notifiche»).
- **Offline copy** (`ServerPrefsDoc`, SharedPreferences `server_prefs`, per profile and document): the last answer is shown at once and when offline; an edit is applied locally, kept as one merged pending patch (nested `categories` / `sources` merged one level, as the server does) and pushed when possible; a 4xx drops it and reloads (the server wins). Pure helpers in `core/model` `shared/prefs/PersonPrefs.kt`, client `core/network` `PersonPrefsApi`.

### 188.2 ERI Note's pushes from the server (`assist/notes_push.py`)

- **«Changed on another phone»**: a create, change or delete through `/v1/notes` sends ONE data-only `{"type":"refresh"}` (§177) to the person's other ERI Note devices (`app=notes`, no ERI Brain fallback). ERI Note sends its push device id as `X-Push-Device` and is left out. Changes within `NOTES_REFRESH_MIN_S` (15 s) are coalesced into one delayed push (the origin is left out only when every coalesced change came from it). Never shown, so notification preferences do not apply.
- **Note reminders («Ricordamelo»)**: `GET /v1/note-reminders[?note_id=]`, `POST {note_id, title, at}` (≥ 30 s ahead, ≤ 1 year, ≤ 100 per person), `DELETE /v1/note-reminders/{id}`; person tokens only. A 30 s loop (`NOTE_REMINDERS_WORKER`, store `NOTE_REMINDERS_STORE` = `/data/note_reminders.json`) claims due reminders and sends each once through `notify()` — category `reminder`, so the person's channel choice applies; `app=notes`, link `brain://notes/note/<id>` (ERI Brain when ERI Note's push is off). Only the note id and the title the phone sent are stored. In ERI Note: the editor's ⋮ → «Ricordamelo» (in an hour, this evening at 18:00 while there is time, tomorrow at 9:00, a date and time), the reminders already set with «Annulla»; online only.
- Not done: «a shared note changed by someone else» (Nextcloud shares are not seen by the server; the refresh covers edits through ERI) and «ERI finished something about a note» (the note's ERI actions are synchronous; ERI Chat's own push covers a chat started from a note).

### 188.3 «I miei modelli», memory access, spaces, «Collega l'app» in the apps

- One card «Modelli, accessi e app collegate» (ERI Brain's profile sheet; ERI Chat → Impostazioni, new page). **I miei modelli**: the person's API models with an on/off switch — `PATCH /v1/models/paid/models/{id}` now accepts `{enabled}` alone from an app token (personal scope, or an owner/admin in a work space); label, price, keys and new models stay web-only (`models.web_only`). **Accessi alle memorie**: who else reads my scopes and what I can read, read-only, through the new gateway `GET /v1/app/memory-access` (mem0-api as the person). **Spazi** (ERI Chat; ERI Brain has its own page): the work spaces and my role. **Collega l'app**: the person's phone tokens (`GET /v1/app/linked-apps` = mem0-api's `/v1/mcp-tokens/owned/<person>` filtered to `app-<person>-…`, names and expiry only). Each section ends with «Modifica sul web» (`?settings=<section>` of `web_base`). ERI Note and ERI Task do not show it.

### 188.4 Device-bound settings of ERI Chat, Note and Task

`AppSettingsMirror` takes an optional `report`; after each sync the app sends `PUT /v1/app/settings/devices/{its push device id}` with `app` = `chat` | `notes` | `tasks`: `push_enabled`, `notifications_allowed`, plus `location_share` and `car_ready` (ERI Chat) and `exact_alarms` (ERI Task). The web's «Sui tuoi telefoni» labels them; the limit is now 24 reports per person.

### 188.5 Mappe in ERI Brain and «solo locale» in the apps

The Mappe pane moved to `:core:onboarding` (`ui/maps/CodeMapsPane`, parsing and client in `core/network` androidMain `shared/work/CodeMaps.kt`); ERI Chat keeps its wrapper (artifacts' WebView), ERI Brain's work project page gains **Mappe** after Architettura (its locked architecture WebView). An owner or admin of the space sees the project's **«Solo locale»** switch (`PUT …/maps/settings`, `initial_model: local | auto`); others see a note when it is on.

**Tests.** brain-assist `test_notes_push.py` (refresh targets and exclusion, coalescing, the note routes calling it, reminders CRUD per person, validation, limit, the sweep through `notify()` once), `test_spaces_gateway.py` (memory access as the person, linked apps filtered), `test_code_p3.py` (an app enables a model, label/delete stay web-only), `test_app_settings.py` (24 reports); dashboard `app-settings.test.mjs` (new device keys in both catalogues); Android `PersonPrefsTest` (patch merge, the views, events), `CodeMapsTest` (moved to `:core:network`, «solo locale»), `NoteReminderPlanTest` (presets, parsing), `WorkShellTest` (tabs).


