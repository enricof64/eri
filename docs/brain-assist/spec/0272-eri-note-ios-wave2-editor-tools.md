## 272. ERI Note iOS wave 2: the editor tools (ERI, images, dictation, drawing, reminders) (2026-11-16, branch `feat/ios-wave2-note-1`)

ERI Note on iOS gets the editor tools of the Android app, in common Compose (`:core:notes`) with the platform pieces behind seams
on `NotesEnv` / `NotesRemote`; the Android app is unchanged (`NoteEri` and `EriBackend` moved to `:core:notes`, same package).
Not done on purpose: the web-synced ERI setting (Android binds `notes_eri_reads` to the person's app settings; iOS keeps it on
the phone), push notifications, widget and share extension (see the parity doc).

### 272.1 Contract

- **ERI («Ask ERI»).** The orb at the end of the format pill (`EriOrb`, 44 dp, same style as Android) and the overflow menu item open
  the popup: `POST /v1/notes/eri` (`brief` / `summary` / `tasks`), then «Create task» (`POST /v1/app/tasks`), «Save to memory»
  (`POST /v1/app/memories`, tag `eri-note`). Every request is the person's tap. Settings has the ERI switch (`notes_eri_reads`
  on the phone, default on); off = the popup only says so.
- Debug launch arguments (debug builds only): `-eriDevEri YES` opens the popup with the fixture backend.

### 272.2 Tests and what is verified

- `NoteEriTest` moved to `:core:notes` commonTest. Simulator screenshots of the popup and the Settings row: see
  `docs/dev/ios-mac-verification.md`.
