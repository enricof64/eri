## 527. ERI Note: the editor sequences and folder dialogs that Android and `NotesApp` wrote twice become one (2026-11-25, branch `refactor/notes-tasks-clean-3`)

Third block of the final audit of Chat / Note / Task (`_plans/audit-finale-chat-note-task-20261125.md`, point 4). The audit proposed to move `NotesHome` and `NoteEditorPane` (705 lines) onto `NotesApp`. This block takes the part of that duplication that is the same code on both sides and changes nothing for the person; the rest is explained in 527.3. No visible change on Android, no function removed.

### 527.1 What is shared now (`:core:notes` `commonMain`)
- `ensureRemoteId(store, sync, localId, flush)` (`NoteEditorSupport.kt`): «the server id of a note, sending it first when it is new»: write what is on screen, forced sync, read the store again. It was written four times, for the image and for the drawing, in `NoteEditorPane` and in `NotesApp`. Each caller still says its own «needs a sync» in its own way (Toast / notice line).
- `noteEriActions(eri, state, text, summaryHeading)`: the buttons of the ERI popup over a `NoteEri` (summarize, tasks, remember, toggle, create, add the summary at the cursor, retry, close). Android and `NotesApp` mapped them by hand, line for line.
- `NewFolderDialog` and `MoveFolderDialog` (`NotesDialogs.kt`): the two dialogs over `NoteFolderDialog` with their title, button and `cleanFolderPath`. The four strings (`new_folder`, `new_folder_create`, `move_folder`, `save`) were identical in `res/` and in `composeResources` (en, it); the app's copies are gone.

### 527.2 Numbers
`NotesHome`, `NoteEditorPane` and `NotesApp` lose 96 lines and gain 13; `:core:notes` gains 67 (the helpers, with their docs); 8 lines of `res/` strings go. Net: about 24 lines fewer, and one copy of each sequence instead of two or four. It is a small step, on purpose: see 527.3 for the big one.

### 527.3 Not done, and why
- `NotesHome` and `NoteEditorPane` on `NotesApp`. Each of these differs from the iOS orchestration in what the person sees or feels, so each would need a new seam in `NotesEnv` or a change of iOS behaviour that cannot be checked without a Mac: conflict snackbar vs `ConflictNoticeBar`; Toasts vs the notice line; live dictation partials, `keepScreenOn` and the mic permission vs record-stop-transcribe; ink drafts, the saved strokes and the stylus preference vs none; two panes, focus mode and their back handlers vs one screen; «Ask ERI» opening ERI Chat (with the «Chat missing» dialog) vs the popup only; the Android reminder dialog; the profile-keyed view models and `NotesPrefs` (list hidden, server settings sync).
- `NotesPrefs` and `NoteSettings`: not twins. `NotesPrefs` adds flows, the server settings binding, `listHidden` and `stylusSeen`, and writes other keys (`text_size` against `notes_text_size`): a fusion needs a one-time migration of the person's stored settings.
- `InkRender` on `InkPainter` + `encodePng`: the pictures would not be identical. `InkRender` makes the highlighter alpha `(255 * 0.38f).toInt()` = 96 and forces the pen to 255; `InkPainter` goes through `Color.copy(alpha = 0.38f)`, which rounds to 97. The saved PNG, which every other Notes client shows, would change by one level in the highlighter. It stays.

### 527.4 Checked
- `:core:notes:compileCommonMainKotlinMetadata`, `:core:notes:testDebugUnitTest`, `:app-notes:testDebugUnitTest`, `:app-notes:compileDebugKotlin`, `:app-notes:lintDebug`: green.
- `:app-notes:recordParityShots` (20 PNG, en/it, light/dark) on `origin/main` and on this branch: `diff -r` finds no difference.
- `scripts/spec-sections.py` ok.

### 527.5 Not checked: to compile and run on the Mac
- `:core:notes` for iOS: `NotesApp` now calls `ensureRemoteId`, `noteEriActions`, `NewFolderDialog`, `MoveFolderDialog` (plain common Kotlin, no new platform API).
- Nothing was run on an emulator: the two dialogs (open, type, save), the image and drawing upload of a new note, the popup buttons.
