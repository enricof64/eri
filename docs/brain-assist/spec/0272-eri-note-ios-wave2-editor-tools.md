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
- Debug launch arguments (debug builds only): `-eriDevEri YES` opens the popup with the fixture backend; `-eriDevCanned YES` makes the photo and
  mic buttons use canned data (fixture only).

- **Images.** The pill's image button opens PHPicker (out of process, no photo permission); the photo is re-encoded as JPEG (<= 2048 px) and
  sent as Android does: flush, `syncNow(force)` if the note has no `remoteId`, then `POST /v1/notes/{id}/attachments` (internal notes store
  and Nextcloud both serve it), the returned Markdown line goes in the note; lines are drawn from `GET /v1/notes/{id}/attachment` (LRU of 24).
- **Dictation.** `AVAudioRecorder` 16 kHz mono 16-bit WAV, `POST /v1/notes/transcribe` (`audio/wav`), the text is inserted as a line. Needs
  `NSMicrophoneUsageDescription` (generator row of ERINote). Offline: a notice, no recording.
- **Drawing.** A Compose sketch sheet (pen, highlighter, eraser, 6 colours, 3 sizes, undo/redo; touch or Pencil; fixed 1000x700 sheet). `InkDoc`
  (`eri-ink` JSON) and `InkEditor` moved to `:core:notes` unchanged, so Android reopens an iOS drawing. The PNG is drawn with the common
  `renderInkSheet` and encoded with Skia in iosMain; `POST /v1/notes/{id}/drawings`; tap «Edit» on a drawing loads `GET .../drawing`.
  Not done: «more room below», local drafts (Android keeps `ink/` drafts), finger/pen palm policy.
- **Seams.** `NotesRemote` got default-throwing `addImage/image/saveDrawing/drawing/transcribe` (`ApiNotesRemote` implements them);
  `NoteTools` (platform: picker, microphone, PNG) is `NotesEnv.tools`. A tool the platform lacks is not in the pill.
- **Share and photo picker** presented from the foreground scene's window: `keyWindow` is nil in a scene app, which made the share sheet do nothing.
- **Reminders** (Android `NoteReminders`, server-side `POST /v1/note-reminders`, delivered by push) are NOT done: no APNs. Design: same
  server call plus a local `UNUserNotificationCenter` notification, rescheduled from `GET /v1/note-reminders` on open.
- **Share extension / iPad wide layout**: not done (see the parity doc).

### 272.2 Tests and what is verified

- `NoteEriTest` moved to `:core:notes` commonTest. Simulator screenshots of the popup and the Settings row: see
  `docs/dev/ios-mac-verification.md`.
