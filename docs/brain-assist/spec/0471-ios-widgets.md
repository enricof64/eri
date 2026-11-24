## 471. iOS: widgets for ERI Task (today), ERI Note (latest notes) and ERI Chat (new chat, talk) (2026-11-24, branch `feat/ios-widgets`)

Android has Glance widgets in ERI Task, Note and Chat. iOS had none. Gap 4 of the parity audit (`_plans/ios-android-parity-20261124.md`).
Depends on SPEC 470 (the App Group and `AppGroup.containerPath()`); the branch is cut from it.

### 471.1 Design: the app writes, the widget only reads

A WidgetKit extension is another process: it must not open the app's SQLite, must not hold the token and must not call the network when
the system wakes it. So the app writes a small JSON snapshot into the App Group (`<group>/Widgets/task.json`, `note.json`) every time its
local store changes (700 ms after the last change), and the widget only decodes it. Nothing is read from the server by a widget; what
the phone already has is what the widget shows. Chat has no snapshot: its buttons are static.

WidgetKit's `WidgetCenter` is Swift-only, so Kotlin cannot ask for a reload: it posts the notification
`io.github.enricof64.eri.widgets.changed` and `Shared/WidgetBridge.swift` (compiled into the three apps, started in each app's `init`)
calls `WidgetCenter.shared.reloadAllTimelines()`.

### 471.2 The three widgets

- **ERI Task «Today»**: overdue first, then today's tasks, exactly the app's Today list (somebody else's jobs and hidden lists left out,
  ticked-off and subtasks left out), cut to 6 rows in the snapshot, 3 / 4 / 9 shown in small / medium / large, a count in the header, a
  «+» (medium and large) that opens the app on the quick-add line. A row opens its task. Lock-screen: rectangular, inline, circular.
  A snapshot of another day shows «Open the app to refresh» instead of yesterday's list. Timeline: 30 minutes, never past 00:01.
- **ERI Note «Notes»**: the latest notes' titles (never the body), a «+» for a new note, a row opens the note. Timeline: hourly.
- **ERI Chat «ERI»**: «New chat» and «Talk» (a new chat that goes straight into the voice conversation, `LaunchRequest.voice`). Small,
  medium and the lock screen families. Static (`.never`). WidgetKit ignores `Link` in the small and the accessory families (one tap
  target, `widgetURL`): the small widget starts a new chat as a whole, «Talk» is on the medium one and on the circular lock-screen one;
  the small Note and Task widgets only open the app (`eri-note://open`, `eri-task://today`: not commands, so the Kotlin handlers ignore them).

### 471.3 Privacy

Titles are the only personal text in a snapshot (clipped to one line of 80 characters) and every title in a widget is `privacySensitive`:
the system hides it on a locked screen / StandBy-locked. Signing out (no profile) deletes the snapshot file (`onUnpaired`), so a widget
never keeps the last person's titles. Without an App Group (a build with no `ERI_APPLE_TEAM`) the widgets show «Open the app to sign in».

### 471.4 Links

URL schemes registered in each app's `Info.plist`: `eri-task://new`, `eri-task://task/<local id>`, `eri-note://new`,
`eri-note://note/<local id>`, `eri-chat://new`, `eri-chat://voice`. Swift `onOpenURL` hands the URL to Kotlin (`handleTaskLink`,
`handleNoteLink`, `handleChatLink`); the first two wait in a buffered channel so a cold start from the widget is not lost. Note reuses
`NotesEnv.openRequests` (`new` = a blank note), Task a new `TasksEnv.linkRequests` (`new` focuses the quick-add line), Chat
`ChatLaunchInbox`.

### 471.5 Code

- `core/model` `shared/widgets/WidgetSnapshots.kt` (shapes, `linkTarget`; `WidgetSnapshotsTest`).
- `core/tasks` `domain/TaskWidget.kt` (`snapshot` pure, `feed`; `TaskWidgetTest`), `core/notes` `data/NoteWidget.kt` (`NoteWidgetTest`).
- `core/network` iosMain `AppGroupWidgets.kt` (atomic write + the change notification).
- `apps/brain-ios/Widgets/` (`WidgetCommon.swift`, `TaskWidget.swift`, `NoteWidget.swift`, `ChatWidget.swift`, `Info-<kind>.plist`,
  en/it strings), `Shared/WidgetBridge.swift`; targets `ERIChatWidgets`, `ERINoteWidgets`, `ERITaskWidgets` (`<app>.widgets`) in
  `generate-xcodeproj.rb`, same signing rule as SPEC 470 (`ERI_APPLE_TEAM`, nothing real in the repo).

### 471.6 Not verified

No Mac: Swift and `iosMain` are compiled only by CI (`ios-build`). Never run: the widgets in the gallery or on a device, the timeline
refresh and the budget WidgetKit gives a reload, `privacySensitive` on a locked phone, cold start from a widget tap, the
`eri-*` schemes (another app could claim the same scheme: custom schemes are not exclusive; universal links would be, and need the
paid Associated Domains).

### 471.7 Free Apple account

The widget extensions are App Group targets like the share ones: `ERI_APP_GROUP=0` (SPEC 470.4) leaves them out. `WidgetBridge.swift` and the
`eri-*` URL schemes stay (they need no capability), so the apps build the same.
