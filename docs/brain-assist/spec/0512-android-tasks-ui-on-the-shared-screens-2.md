## 512. ERI Task for Android draws screens of `:core:tasks`, part 2 (2026-11-25, branch `refactor/share-task-ui-2`)

Audit step 3, second slice (after 509): the rest of the task screens. The shared twins were made the superset of Android's, then `:app-tasks` stopped keeping its own copy. No visible change on Android: the Android reference screenshots (`recordParityShots`, light/dark, en/it) are byte-identical before and after every move (72 existing states, then 88 with the four added here: editor plain / shared list / read-only, and settings).

### 512.1 What Android now draws from `:core:tasks`
- **Rows** (`TaskRowItem`, `HeaderRow`, `DragState`, `rowKey`): the shared row gained Android's long-press drag to reorder (`onDragStart`, null = off, so the iOS list is unchanged), the «new» marker, the assignee of a shared list, the line «added by / completed by» and the repeat icon description. The swipe background padding is Android's (`Space.xl`).
- **Day wording**: `dueText` / `dayChip` / `dayLabel(d, today)` read like Android: «Fri 16 Oct 18:00» (no «at»), and the year when it is not this one («16 Oct 2027»).
- **Task sheet** (`TaskSheet`, `TaskSheetContent`): public, with `me` (assignee chip, attribution), and the navigation-bar inset.
- **Quick-add bar** (`QuickAddBar`, `QuickTarget`): Android's, with `onDictateLong` (long press on the orb), `focus`, `orbVisible` and `today`. The iOS list calls it through `ListQuickAddBar`.
- **List screen and drawer**: `TaskListScreen`, `TaskListActions`, `ShowDoneButton`, `TasksDrawer(ui, …)` for the phone's view model, and `TasksDrawerBody(…)` for any state (iOS `TasksApp` calls this one). The drawer gained Shopping, the members of a shared list, hidden lists and labels with the Android icons; «share» in the long-press menu only when `onShare` is given.
- **Editor** (`TaskEditorContent`) and **settings** (`TaskSettingsContent`): Android's Material screens on kotlinx-datetime, stateless, with slots for what is the phone's: `reminderHints`, `onReminderAdded` (notification / exact-alarm permission), `askEri` (draft in ERI Chat), `themePicker`, `notifications`, `notifyChannels`, `reminders`, `account`, `relativeAgo`, `pushEnabled`, and the server as `api: suspend () -> TasksApi?`. The date picker keeps its UTC midnight milliseconds; a due with seconds keeps them.
- **Words of the phone's screen** (`homeTitle`, `homeSubtitle`, `homeQuickTarget`, `homeBanner`, `homeSyncLine`). A parity test checks that the Today subtitle equals Android's old `EEEE d MMMM` text in both languages.
- Strings: the keys these screens read are in `composeResources` (en, it) with Android's wording and gone from `res/` when nothing else uses them. `due_at` and `work_list_drawer` of the shared module are unused now and removed.

### 512.2 Visible changes on iOS (the same code; to be compiled and looked at on the Mac)
- Due text «Fri 16 Oct 18:00» instead of «Fri 16 Oct at 18:00»; the year is shown for dates in another year.
- The row shows the assignee as «→ name» (t2) instead of initials in lilac, plus the attribution line; the sheet gets the assignee chip and attribution. iOS now passes `me` so «→ you» and «completed by you» work.
- Priority chips of the quick add and the sheet read `priority_*` (Android) and the send button label is `quick_add`.
- Italian `search_hint`, `view_inbox`, `view_upcoming`, `task_count`, `work_list_setting_hint`; `offline_hint`, `share_unsupported`, `shared_by` (en, it) now have Android's wording.
- Drawer: the Work entry sits above the lists with a lilac dot and the `work_list_title` text; the Assigned and label icons are Android's; the label highlight compares exactly (case-sensitive), as on Android; the sheet respects the navigation bar.

### 512.3 Left in `:app-tasks` on purpose
- `TasksHome` is the Android host: `BackHandler`, the voice pill intent, Toasts, `DateUtils`, `BuildConfig`, the activity-result launchers, the deep-link / notification routing. It calls the shared screens and the shared text helpers above; only the phone's glue remains (452 lines).
- `TaskEditor` and `SettingsScreen` are now thin hosts (permissions, Ask ERI, notification sections, account); `DueLabel.kt` formats a `java.time` due for Ask ERI.
- Reminders, alarms, push, widget, `MainActivity`, `TasksApplication` (platform).
- The shared iOS screens (`TasksListScreen`, `TaskEditor`, `TaskSettings`) are NOT replaced by Android's `TaskListScreen`, `TaskEditorContent`, `TaskSettingsContent`: the iOS editor and settings keep their own design until someone can run them on a Mac. Both live in `commonMain` now, ready for that step.

### 512.4 Checked
- `:app-tasks:recordParityShots` before and after (88 states, 4 languages/themes): byte-identical.
- `:core:tasks:compileCommonMainKotlinMetadata`, `:app-tasks:compileDebugUnitTestKotlin`, `:core:tasks:testDebugUnitTest`, `:app-tasks:testDebugUnitTest`, `:app-tasks:lintDebug`.

### 512.5 Not checked: to compile and run on the Mac
- Nothing in `iosMain` was touched, but the shared screens above changed what iOS draws (512.2): compile `:core:tasks` for iOS and look at the list, the sheet, the quick add and the drawer on the simulator.
- No emulator run of the Android app itself (permissions flow, drag on a real list, Ask ERI): only the JVM screenshots.
