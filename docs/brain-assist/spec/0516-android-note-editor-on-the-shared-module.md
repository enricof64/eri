## 516. ERI Note on Android: the editor screen moves to `:core:notes` (2026-11-25, branch `refactor/share-note-editor`)

Follow-up of 504 («Left in `:app-notes` on purpose: `NoteEditor.kt` and the shell»). The editor was the biggest copy left in `:app-notes`: `NoteEditorContent`, the format pill, the ERI popup, the meta row, the conflict banner and the preview existed twice, once in `:app-notes` and once (private, lighter) in `NotesApp.kt`. No visible change on Android: the reference shots (list, drawer, editor, preview, settings; en/it, light/dark; 20 files) are byte-identical before and after. iOS compiles the same screen; it could not be built from this server.

### 516.1 What moved
- `NoteEditorContent` (new file `NoteEditorUi.kt` in `:core:notes` `commonMain`): the stateless editor, back / star / share / more, folder chip + date + save state, title and body, preview, conflict banner, the format pill, the ERI popup, the dictation / upload / notice line, the delete confirmation. `:app-notes` passes state and callbacks; `NoteEditorScreen` of `NotesApp.kt` (iOS) passes the same.
- `FormatPill` gains `tools` (false = only the orb, as the Android editor shows it in preview and for a read-only note). `EditorChrome` and `ListToggle` are shared; `EriActions` was the twin of `NoteEriActions` and is gone; the Android `EriPopup` was the twin of `NoteEriPopup` and is gone.
- `NoteFolderDialog` and `cleanFolderPath` are public: Android's `FolderDialog` / `cleanFolder` were line-for-line copies.
- Strings: `list_show`, `list_hide`, `editor_hint_plain` are new; `editor_hint` now reads as on Android («Write here, or dictate with the mic»), `editor_hint_plain` is used when the platform has no microphone.

### 516.2 What the platform plugs in (null or empty hides the control)
`onShare`, `onAskEri` (menu item), `onAskChat` (the popup's chip), `onRemind`, `onImage`, `onDraw`, `onMic`, `onOrb`; `backHandler(enabled, onBack)` and `keepScreenOn(recording)` are composable hooks (empty by default); `dates`, `justNow`, `justNowSeconds` carry Android's «0 minutes ago» wording against iOS «now» (as in 504.2).

### 516.3 What stays in `:app-notes` on purpose
`NoteEditorPane` (the view model, dictation with live partials, the photo picker and the upload, the drawing files and drafts, «Ask in ERI Chat», share intent, the reminder dialog), `NoteReminders` (server push on Android, local notifications on iOS: not the same feature), `Dictation`, `NotesPrefs`, `InkRender`, `NoteImages.decode / forUpload`, widget, push, sync work, `MainActivity`, and the shell of `NotesHome` (two-pane layout, focus mode, new folder, widget and notification requests, share-in). The shell needs the Android back stack and `NotesPrefs`; a shared two-pane host is only worth it when iOS gets a tablet layout.

### 516.4 Visible changes on iOS (the same screen, so unavoidable; to check on a Mac)
- The format pill stays visible in preview, with the orb only (it was hidden); the popup too.
- The menu entry «Ask ERI» uses the sparkle icon and «Remind me» the alarm icon (Android's).
- Text column is at most 760 dp wide and centred; the pill sits 16 dp from the bottom (was 12) and the note has 120 dp of space under it (was 140); the folder chip no longer truncates at 160 dp.
- The placeholder under the title: unchanged when ERI Note has no microphone tool, Android's longer text otherwise.
