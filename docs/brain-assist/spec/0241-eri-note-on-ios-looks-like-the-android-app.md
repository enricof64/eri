## 241. ERI Note on iOS looks like the Android app (2026-11-16, branch `feat/ios-parity-note-1`)

Audit and gap table: `docs/design/2026-11-16-ios-parity-note.md`.

1. **The `##` question.** The grey `##` before a heading in the iOS editor is also what Android shows: both use the shared `MarkdownLite` (identity-offset `VisualTransformation`, marks dimmed, line larger and semibold). The rendered heading is the Preview mode (⋮ menu), now on iOS too. No change to `MarkdownLite`.
2. **List** (`NotesList.kt` in `:core:notes`): menu button, folder title with «N notes · synced» line, search with clear button, notes grouped by period (THIS WEEK, month, month + year), card v2 (radius 20, amber star, folder and checklist-progress chips, rose conflict chip, not-synced cloud), «New note» pill, drawer (all, favourites, nested folders, trash, new folder, settings with the sync dot) in place of the old chips. Android keeps its own copy of these screens in `:app-notes`; converging them is a follow-up.
3. **Dates from the platform** (`NoteDates`): week start, month names, «6 Oct» and «2 hours ago» come from `NSCalendar`/`NSDateFormatter`/`NSRelativeDateTimeFormatter` (`IosNoteDates`), so en/it follow the phone; `UtcNoteDates` is the English fallback used by the `commonTest`s (`NotePeriodsTest`).
4. **Editor**: back, amber star, share (system share sheet, `ShareSheet.kt`), ⋮ menu (Preview/Edit, Move to folder, Delete), meta row (folder chip, date, save state), rose conflict banner, Preview with tappable checkboxes, folder dialog, delete dialog.
5. **Trash and settings**: `NotesTrashViewModel` moved from `:app-notes` into `:core:notes` unchanged (Android's screen and test still use it); common `TrashScreen`; settings with Sync (status, «Sync now»), Theme and Text size kept in `UserDefaults` (`NoteSettings`).
6. **Dev launch arguments** (debug builds): `-eriDevDrawer YES`, `-eriDevPreview YES`, `-eriDevScreen trash|settings`; the fixture has 6 server notes plus a local conflict copy and a fake trash.
7. **Not on iOS yet**: images, drawings, dictation, «Ask ERI» popup, reminders, push, widget, share-in. Image and mic need Swift (PHPicker, AVAudioRecorder).
