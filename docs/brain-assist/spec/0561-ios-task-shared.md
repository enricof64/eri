## 561. ERI Task for iOS draws the shared home screen of Android (2026-11-26, branch `feat/ios-task-shared`)

Until now `:core:tasks` held two trees: the screens born on Android (`TasksHomeScreen`, `TasksViewModel`, `ShoppingScreen`, `TaskEditorContent`, `TaskSettingsContent`, about 2,000 lines used only by `:app-tasks`) and a lighter set born on iOS (`TasksModel`, `TaskList`, `TaskEditor`, `TaskSettings`, `PlanController`, about 1,340 lines used only by `:app-ios-task`). This step makes iOS use the first tree and deletes the second, the way ERI Note already shares `NotesList` / `NoteEditorContent`. Android is not changed: the 96 reference screenshots of `:app-tasks:recordParityShots` are byte-identical before and after.

### 561.1 What moved
- `TasksApp(env)` (in `ui/TasksApp.kt`) now builds `TasksViewModel` and `ShoppingViewModel` (held in its own `ViewModelStore`, cleared with the session) and draws `TasksHomeScreen`. The platform stays in `TasksEnv`; the Android slots are filled with iOS pieces: no back handler, no banner, `LocalUriHandler`, the orb's dictation (`TaskDictation`, errors in a snackbar), the editor and settings hosts.
- Deleted: `TasksModel`, `TaskList`, `TaskEditor`, `TaskSettings`, `PlanController`, `ShareDialog` (the share dialog lives in settings, as on Android), 41 strings (en + it). `Banner` and `EmptyState`, used by the shared screens, moved to `TaskKit.kt`.
- Kept on the iOS side, as `TasksEnv` fields: the dev seams (`TasksDev`, now handled by `TasksHomeScreen(dev = ...)`), the share extension drain, the widget links, the reminders controller (taps open a task, refresh on return).

### 561.2 Deliberate differences
- iOS gains what Android already had: Shopping (when the server has the Mealie connector), drag to reorder and reschedule, labels, the wide two-pane layout (iPad), the server parser fallback (`/v1/tasks/parse`), «Show done» in a list, sharing lists from settings.
- Android gains: a link or reminder that opens a task while Settings or Work is on screen now leaves them (the sheet used to open behind).
- iOS keeps «Task completed / Moved to tomorrow» with Undo after a tick or a swipe: `TasksViewModel(undoChanges = true)`. Android keeps its silent tick (flag false).
- iOS loses: the quick-add orb does nothing in the dev fixture (no dictation), the theme picker and notification-channel cards of Android settings are not offered (nothing in iOS to put there yet), voice errors are a snackbar of their own.

### 561.3 Found on the way
`IosReminders.install()` crashed ERI Task at launch on `main` too (`EXC_BAD_ACCESS` in `objc_retain` from `UNNotificationAction.actionWithIdentifier`, built on the global queue). It now runs on the main thread.
