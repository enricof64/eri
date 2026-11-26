## 623. ERI Note for Android: `NotesHome` and `NoteEditorPane` become the shared `NotesApp` (2026-11-26, branch `refactor/notes-shared`)

SPEC 504.4 left two things in `:app-notes` «on purpose» because the shared app had no two-pane layout and the editor had no hooks for the picker, the share sheet and the rest: the shell (`NotesHome.kt`, 321 lines) and the editor screen (`NoteEditor.kt`, 337 lines). This step gives `NotesApp` those places, moves Android onto it and deletes both files. What Android adds is now one class, `AndroidNotesHost` (`:app-notes`), and iOS passes no host.

### 623.1 The slot: `NotesHost` and `NotesPanes`
- **`NotesEnv.host: NotesHost?`** (`:core:notes`, `NotesHost.kt`). Every member has iOS's answer (nothing, or the shared piece), so an app with no host gets exactly the single-pane notes it had. The members are the things the two Android files did that the shared one did not:
  - `panes: NotesPanes?`: the **two-pane layout**. `NotesPanes.Layout(openId, list, editor, empty, onClose)` receives the list, the editor and the empty editor as composables and lays them out. Android's `AndroidNotesPanes` keeps what `NotesHome` had: ≥ 600 dp is wide, the list is 40% of the width (320 to 440 dp) with a divider, the **focus mode** hides the list (the `listHidden` preference, with Back bringing the list back), a phone shows one pane at a time and Back from the editor shows the list. With a host that has panes the drawer is hoisted above the whole layout (`PanesHome` in `NotesApp.kt`), as it was in `NotesHome`; without one the single-pane code runs untouched.
  - `BackHandler`, `KeepScreenOn`, `Wrap` (the banner of a rejected token, inside the drawer), `ConflictNotice` (Android's snackbar, 88 dp from the bottom, instead of the pill), `settingsScreen` (Android's page with the notification channels and the account section), `eriReads()`.
  - Editor: `dictation()` (the server's live stream with partials: `NoteDictationUi`), `toast` (a toast where Android had one, the notice line under the note otherwise), `inkDrafts` (`NoteInkDrafts`: the draft of the sheet after every stroke and the strokes of saved drawings; `InkFiles` implements it), `stylusKnown` / `stylusSeen()`, `decodeImage` (down-sampled), `askChat()` («Ask ERI» opens the chat app, with the dialog when it is missing), `reminderDialog` (the server-push dialog, SPEC 504.4), `assistantName`, `androidLists` (the «0 minutes ago» wording and the list scrolling under the bars), `scopeKey` / `cacheScope` (per profile), `viewModelStoreOwner()`.
- **`NoteInk.png(doc, sheet)`**: the PNG that goes to the server. The default encodes the sheet the shared code painted; Android overrides it with `InkRender.png(doc)`, so what the web sees is still Android's own painter.
- **`NotesEnv.afterLocalChange`**: runs after every local edit instead of «sync soon»; Android also schedules the background sync with it.
- **`select_note`** («Pick a note…», the empty editor) moved to the shared Compose resources, English and Italian, with the empty editor (`EmptyEditor`).

### 623.2 Android's side
`AndroidNotes(...)` (`AndroidNotesHost.kt`, replaces `NotesHome`) builds the `NotesEnv` of the profile (store, sync, reachability, trash and image API, ERI backend, the photo picker and the PNG of a drawing as `NoteTools`) and calls `NotesApp`. The widget's «+», a widget row and a notification tap are the keys `new`, `l:<local id>`, `r:<remote id>` of `openRequests`; the text shared from another app is the `shareDrain` of the app. `NoteEditorPane`'s screen is `NoteEditorScreen` of `NotesApp.kt`, which takes the hooks above; `editorChromeForDictation` became `noteDictationUi` (its test follows).

### 623.3 What had to be kept explicitly (not visible in a screenshot)
- **Fold and unfold** recreate the activity. The open note, the settings and the trash are `rememberSaveable`, and with a host the view models (list, editor, trash) live in the activity's store (`viewModelStoreOwner()`), as `viewModel(key)` did, so unfolding keeps the open note, the folder and the search.
- **Text size**: `NotesApp` no longer overrides `LocalNoteScale` with 1 when it has no `NoteSettings`; Android keeps providing it in `MainActivity`.
- **Requests** from the widget and the notifications, and shared text, still leave the settings and the trash.

### 623.4 Differences, on purpose
Nothing a person sees changes at the screen, with these exceptions that are not visible or not avoidable:
1. **Sync triggers**: the shared `NotesSyncEffects` syncs when the app is resumed (Android's `NotesHome` synced when it was started and cancelled the sync when it stopped) and also refreshes the sync status; the 15 s re-evaluation while offline and the sync when the server is back are the same rule.
2. **A reminder or widget request for a note the sync has not brought yet** is now waited for up to 5 s (Android used to drop it); a note that is there opens at once as before.
3. **Text shared from another app** is picked up when the app resumes (and at start) instead of the moment the flow changes; the app is always resumed after a share, so the note opens at the same time.
4. **The image picker marks the note «uploading» after the file is read**, not while it is read; the spinner appears a moment later on a very large photo.
5. **Painting a saved drawing** for the cache uses the shared painter (the twin of `InkRender`, SPEC 504.1); the PNG that is uploaded is still `InkRender`'s.

### 623.5 iOS
No host, so one pane as before. Three small changes reach it because the code is shared: the open note and the screen are `rememberSaveable` (a no-op where nothing is restored), `LocalNoteScale` falls back to the value already provided instead of 1 when there are no `NoteSettings` (iOS has them, so nothing changes), and a text left by the share extension also leaves the settings screen (the note it opens wins anyway).

### 623.6 Verification
- Parity shots on Robolectric (`recordParityShots`, 402 dp: list, drawer, editor, preview, settings, EN/IT, light/dark): **byte-identical** before and after (20 of 20 files).
- New wide shots (840 x 600 dp: list + editor, focus mode, empty editor, drawer over everything; 16 files). Before: drawn from the old composables with `NotesHome`'s arithmetic, on `main` (a separate commit that is not part of this branch). After: the real `NotesApp` with `AndroidNotesPanes` over an in-memory store. **Pixel-identical, except the ERI orb of the format pill** (a 55 px square: its animation is at another phase because the editor opens a frame later); the empty editor, the list column and the drawer are identical.
- JVM tests of `:app-notes` and `:core:notes`, Android lint, and the Kotlin/Native compile to the klib of `:core:notes` and `:app-ios-note`.
- **Not verified**: a real device or emulator. `AndroidNotesHost` (the container, the photo picker, dictation, the drawing drafts, the chat hand-off, the reminders, the token banner, the settings page, requests from the widget and the notifications) is not exercised by any test: it compiles, and each piece is the code that `NoteEditorPane` and `NotesHome` ran, moved. The fold / unfold recreation (623.3) and the back gesture in each state need a tablet or foldable.
