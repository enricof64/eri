## 504. ERI Note on Android draws the shared screens of `:core:notes` (2026-11-25, branch `refactor/share-note-ui`)

The audit of 25/11 (`_plans/audit-condivisione-codice-20261125.md`) found that `:app-notes` kept its own copy of screens that `:core:notes` already had (the ViewModels and the sync were shared, the UI was not). Every fix then had to be made twice and iOS drifted. This step moves Android onto the shared screens for the parts that are the same on both platforms, with no change to what the Android user sees.

### 504.1 What Android now uses from `:core:notes`
- **Trash**: `TrashScreen` (it was a line-for-line copy; same `NotesTrashViewModel`). Android only adds the back gesture.
- **Drawing**: the Android editor (pen with pressure, highlighter, eraser, stylus side button, palm rejection, «more room», a draft after every stroke) moved to `commonMain` as `DrawingScreen`. Platform things are parameters: `stylusKnown` / `onStylusSeen` (Android keeps them in `NotesPrefs`), `onChange` (the draft), `backHandler`. The strokes are painted by the common `drawInkStroke` / `renderInkSheet` (the twin of `InkRender`); `InkRender` stays in `:app-notes` only to write the PNG next to the note. **iOS gets the same editor** (finger/Apple Pencil rules, «more room», undo/redo) with the defaults: no draft, no remembered stylus.
- **Settings**: `NoteSettingsContent` (state-free; `NoteSettingsScreen` on iOS is a thin wrapper over it). Android keeps its own state (SharedPreferences, the server's settings, notification channels, the account card) and passes it in; the notification section is a slot.
- **List and drawer**: `NotesListContent` and `NotesDrawerContent` are public and take what Android needed: the reachability rule (`online`), the selected note of the two-pane layout (`selected`), edge-to-edge scrolling (`scrollUnderBars`), the orb and the app name in the drawer. `NoteListScreen` / `NotesDrawer` in `:app-notes` are adapters. The grouping is `NotePeriods`; Android's calendar comes from `AndroidNoteDates` (`java.time`, `DateUtils`).
- **Images**: `NoteImageView` has a `decode` parameter (Android decodes down-sampled, so a 48 MP photo is never held whole) and the same «Edit» chip with the pen icon; the cache is `NoteImagesCache`. `NoteImageBlock` in `:app-notes` is an adapter.
- `TextSize` (Android) and `NoteTextSize` (shared) were the same enum: one left.

### 504.2 Parameters that keep Android exactly as it was
`justNowSeconds` (Android says «0 minutes ago» where iOS says «now»), `NoteDates.upper` (Turkish capitals), `AndroidNoteDates.relativeByCalendarDay` (cards say «yesterday», the settings line counts minutes at any age). iOS keeps the defaults.

### 504.3 Visible changes on iOS (the same screens, so unavoidable)
- The drawing editor above (richer).
- The sync line of Settings shows «Syncing…» before a sync problem when both are true (Android's order).
- Italian wording: «Nextcloud Notes», «Non ancora sincronizzata», «In attesa di sync», and the sync explanation now read as on Android.

### 504.4 Left in `:app-notes` on purpose
`NoteEditor.kt` and the shell of `NotesHome.kt` (two-pane layout, focus mode, new folder, widget and notification requests, share-in), `NoteReminders.kt` (Android delivers by server push, iOS schedules local notifications: not the same feature), `NoteImages.decode/forUpload`, `InkRender` (PNG), `Dictation`, `NotesPrefs`, the widget, push, sync work, `MainActivity`, `NotificationsSection`. The editor and the shell need a shared two-pane host and the editor's picker/share hooks first; they are the next steps.
