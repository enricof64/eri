## 182. Settings are edited on the web first, the apps in parity: cross-cutting rules and `/v1/app/settings` (2026-11-08, branch `feat/app-settings-web`)

### 182.1 Cross-cutting rules (they hold for every section, earlier ones included)

- **Settings: web first, apps in parity (owner's rule of 2026-10-27).** Every setting that is the person's choice lives on the server and is edited on the web (mem0-dashboard, Impostazioni). The apps (ERI Brain, Chat, Note, Task) read the same server API and, when they offer the setting, write it there too: an edit in an app is never only local. The apps keep a local copy so they work offline (last known value) and push their changes when they can. §108's «apps show, the web edits» is superseded by this; §176.3 already follows it.
- **Device-bound settings stay on the device.** What depends on the phone — permissions, the calendars or folders chosen on it, switches that must differ between two phones (wake word listening on/off, caller card, recordings import, phone calendar upload, places check, push) — is set on the phone. The web may list it read-only, per device (§182.3).
- **Language.** Text the model reads (prompts, tool descriptions, agent instructions) is in English; replies and UI text are in Italian, with the en/it catalogues on the web.
- **Product name.** The product is **ERI** (never «Jarvis», except as one of the wake phrases); the apps are ERI Brain, ERI Chat, ERI Note, ERI Task.

### 182.2 API (`assist/app_settings.py`)

- `GET /v1/app/settings` → `{settings, stored, defaults, choices {wake_phrase}, limits {screen_excluded_apps}, devices}`. `settings` = defaults + the person's choices; `stored` = the fields the person has actually set (an empty list is a choice too).
- `PUT /v1/app/settings` — any subset, omitted/null = unchanged, unknown field or wrong type (strict: `"yes"` is not a boolean) → 422.

| Field | Type, default | Was (only on the phone) |
|---|---|---|
| `wake_phrase` | `jarvis` \| `ehi-eri`, `jarvis` (§178) | `voce_offline.wake_phrase` |
| `earcon_volume` | 0..1, 0.35 (§41) | `brain_earcons.volume` |
| `earcon_mute_in_dnd` | bool, true (§41.6) | `brain_earcons.mute_in_dnd` |
| `calls_wifi_only` | bool, true (P7) | `brain_calls.wifi_only` |
| `screen_excluded_apps` | package patterns, ≤ 100, `[]` (P3 «Occhi») | `brain_profiles.assist.excluded_apps` |

  Patterns are normalised as on the phone (`ExcludedApps.normalizePattern`: lowercase, no spaces, `[a-z0-9._*]`, ≤ 120 chars, `*` alone refused, duplicates dropped). The earcon pack's on/off stays where it was (`PUT /v1/app/earcons/prefs`, already on the server).
- `PUT /v1/app/settings/devices/{device_id}` (`[A-Za-z0-9_-]{8,64}`, the push device id) — `{label ≤ 60, app, local: {key: scalar}}`, ≤ 30 keys `[a-z0-9_]{1,40}`, strings ≤ 80; never a path or URI. At most 10 devices per person (24 since §188.4: four apps per phone), the oldest report dropped. `DELETE` forgets one (404 `app_settings.no_device`).
- Storage: one JSON file, `APP_SETTINGS_STORE` (default `/data/app_settings.json`), like the chat preferences.

### 182.3 Web and apps

- **Web:** Impostazioni → **Telefono e app** (`js/tabs/app-settings.js`, model `app-settings-model.js`, personal section `telefono`): wake phrase; earcons (pack on/off when one is available, volume, mute in DND); calls «solo Wi-Fi»; screen privacy (one pattern per line, checked before saving); «Sui tuoi telefoni», the device-bound settings each phone last reported, read-only, with «Dimentica». nginx allowlist: `app/settings`, `app/settings/devices/<id>`, `app/earcons`, `app/earcons/prefs`.
- **ERI Brain** (`appsettings/AppSettingsSync.kt`, plan in `core/model` `AppSettingsPlan`): a sync runs when the app comes to the foreground (at most every 10 min) and after each change. It GETs; pushes the fields changed on the phone and not yet accepted («dirty», kept across restarts, so an offline edit goes later) and — the **migration** — once, every field the phone has a value of its own for that the server has never stored; then writes the server's stored values into the phone's stores without pushing them back (a field changed during the sync keeps the phone's value), and reports the device-bound settings (`wake_word_on`, `calls_card`, `calls_import`, `calls_folder_set`, `agenda_phone_upload`, `places_enabled`, `push_enabled`). A 4xx on the push drops the dirty mark (the server's value wins). Only the active profile is synced: those stores are per phone. The existing cards (Voce offline, Suoni, Chiamate, Privacy dello schermo) keep editing in the app, now through the server.
- **Not moved yet** (user preferences still only on the phone; next steps): ERI Chat focus mode per orientation (`chat-focus`), the agent gallery's «riprendi l'ultima chat» (`chat_agent_gallery`), ERI Note text size / «ERI legge le note» / list hidden (`NotesPrefs`), the apps' theme (`ThemeSettings`; the web's theme is per browser), the offline voice mode / language / downloads on Wi-Fi only (`voce_offline`) — **moved by §182.4**. Caches and per-device state (widget data, outboxes, seen markers, push endpoints, places' fence state, offline queue) are not settings and stay local.

**Tests.** brain-assist `test_app_settings.py` (defaults, per person, subset PUT, strict validation, pattern normalisation and limit, device reports, limit and forget, corrupt store); dashboard `app-settings.test.mjs` (normalisation, pattern parsing as on the phone, patches, device rows, every label in both catalogues) and the nginx allowlist test; Android `AppSettingsPlanTest` (migration pushes only what the server lacks, dirty wins, patch JSON leaves nulls out, apply takes only stored fields), `VisionTest` (user edits notify, server values do not).


### 182.4 The other apps' preferences (2026-11-08, branch `feat/app-web-parity`)

The «not moved yet» list of §182.3, now on the server with the same rules (strict validation, `stored`, one-time migration, offline copy):

| Field | Type, default | Was (only on the phone) | Apps |
|---|---|---|---|
| `theme` | `system` \| `light` \| `dark`, `system` | `brain_ui.theme_mode` (`ThemeSettings`) | all four |
| `voice_offline_mode` | `auto` \| `private`, `auto` | `voce_offline.preference` | ERI Brain |
| `voice_offline_lang` | `auto` \| `it` \| `fr` \| `en`, `auto` (= the phone's language) | `voce_offline.lang` | ERI Brain |
| `voice_offline_wifi_only` | bool, true | `voce_offline.wifi_only` | ERI Brain |
| `chat_focus_portrait` / `chat_focus_landscape` | bool, false (§78.5) | `chat-focus.focus_*` | ERI Chat |
| `chat_gallery_resume_last` | bool, false (§17.6) | `chat_agent_gallery.resume_last_chat` | ERI Chat |
| `notes_text_size` | `normal` \| `small` \| `large`, `normal` | `notes_ui.text_size` | ERI Note |
| `notes_eri_reads` | bool, true | `notes_ui.eri_reads_notes` | ERI Note |
| `notes_list_hidden` | bool, false | `notes_ui.list_hidden` | ERI Note |

`choices` now lists every fixed-value field. The voice models (download, delete, the wake word on/off) stay on the phone. **Web:** Telefono e app gains «Tema delle app», «Voce offline (ERI Brain)», «ERI Chat», «ERI Note». **Apps:** ERI Brain's `AppSettingsSync` also mirrors the theme and the three voice preferences; ERI Chat, Note and Task use `AppSettingsMirror` (`core/onboarding`, `appsettings/`), the same sync rules as ERI Brain over a list of `AppSettingsBinding` (one per store: `ThemeBinding`, `ChatUiPrefs.Binding`, `NotesPrefs.Binding`), run on resume (at most every 10 min) and after each change. A store's user edit calls its `onUserChange` hook; the server's values come in through the binding without it. The theme is one value for the person: the first app to sync pushes its local theme, the others adopt it.

