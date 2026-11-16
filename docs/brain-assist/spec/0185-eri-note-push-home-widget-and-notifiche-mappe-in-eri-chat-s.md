## 185. ERI Note push, home widget and «Notifiche»; «Mappe» in ERI Chat's Work section (2026-11-08, branch `feat/note-push-chat-maps`)

Parity of the apps with what ERI Chat, ERI Task and the web already have (§182.1). Built on the current structure, with no refactor of the shared push code.

### 185.1 ERI Note: own push and «Notifiche»

- `push/NotesPushManager` registers one UnifiedPush instance per profile with `app = "notes"` (§26.1). It is the same code and the same re-registration rules (`PushSyncPolicy`) as ERI Task's `TasksPushManager`, with its own device id (`notes.device_id`). Logging out forgets the registration on the server and with the distributor.
- Settings → **Notifiche** (`ui/NotificationsSection`, the same section as ERI Task's): on/off (asks `POST_NOTIFICATIONS` on Android 13+ and picks the distributor), status, and Android's notification settings. While it is off, the server falls back to ERI Brain (§26.1).
- Messages: `refresh` (§177) is data-only: a sync and a widget redraw. Any other type is shown on channel `notes_v1`, followed by a sync. The tap opens `brain://notes/note/<nextcloud id>` (`NoteLink`, the note's Nextcloud id, the same on every phone) when that note is on the phone, otherwise the app. A notification of another profile switches to it first. Today no server producer targets ERI Note (§26.1 «no server notification uses it yet»), so the channel is ready for one. Producers since §188.2: «refresh» after an edit on another phone, note reminders.

### 185.2 ERI Note: home widget

`widget/NotesWidget` (Jetpack Glance, as ERI Task's «Oggi») shows the active profile's notes from the phone's database, so it works offline. Favourites come first, then the latest changed, at most 12 (`NotesWidgetRows`). A row opens the note, «+» opens a new note (`MainActivity.ACTION_NEW_NOTE`) and the title opens the app. It redraws 1.5 s after any change of the database (local edit or sync), after a push, and every 30 minutes from the system. Widget and notification requests reach the open screen through `NoteRequests`.

### 185.3 ERI Chat: «Mappe» of a work project

A work project's page (`WorkProjectPage`) gains a **Mappe** tab between Chat and Settings, only for projects of a work space (`WorkProjectModel.tabsFor`). It uses the same API as the web tab (§181), through `projects/CodeMapsApi` with the space header. Parsing is pure: `CodeMaps.parse`, `pick` and `generateBody` mirror the web's `mapsState`, `mapsChoice` and `mapsGenerateBody`.

- **State:** phase (none, active, ready, failed, unavailable, with the reason), the job's position or model calls while it runs (polled every 6 s), commit, date, commits behind, model and language of the map, and the earlier maps.
- **Apri la mappa:** `GET …/maps/floorplan/view` fetched with the token and shown full screen in the artifacts' locked WebView (`ArtifactWebView`, §18.3). JavaScript only, with no file or content access, no network and no navigation.
- **Genera / Aggiorna** (only when the server says `can_generate`): «Tutto in locale» or the space's cloud model, disabled with the policy reason when unavailable, and the map's language. The server's default and the project's last language are used, as on the web.
- The project's «solo locale» override (`PUT …/maps/settings`, owner or admin) stays on the web — in the apps since §188.5; the automatic refresh and the month's spend since §181.16.

**Tests.** app-notes `NotesPushLogicTest` (links, push actions, widget rows); app-chat `CodeMapsTest` (state, choices, generate body, work spaces only) and `WorkProjectModelTest` (tabs).

