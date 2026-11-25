## 505. ERI Task for Android runs on the shared task engine (2026-11-25, branch `refactor/share-task`)

Audit step 2 (`audit-condivisione-codice-20261125`): the Android app kept its own copy of the task logic, on `java.time`, next to the `:core:tasks` one that iOS uses. Two engines for due dates, recurrence, quick add and views drift apart. The Android copies are gone; no visible behaviour changes on Android.

### 505.1 What now lives only in `:core:tasks`
- Views and rows: Android's `TaskViews` / `TaskView` / `Row` are replaced by `TaskBoard` / `BoardView` / `BoardRow`. `TaskBoard.rows` takes the options the phone needs, all off by default so iOS is unchanged: `hiddenLists`, `emptyDays` (a header for each of the next 14 days, the drop targets of Upcoming), `nestDated` (false = flat Today/Overdue/Upcoming rows). New: `BoardView.Search`, `todayProgress`, `lateDays`, `counts(hiddenLists)`, `labels(includeDone)`.
- Store writes: Android's `TaskActions` is `TaskOps` (it already wrapped it). Recurrence is `RecurrenceRules`, quick add is `NaturalQuickAdd` / `ParsedQuickAdd`, list colours are `screens.ListAccents`.
- View models: `TasksViewModel` (list, quick add with server fallback, plan of the day, split into steps, drag) and `ShoppingViewModel` (Mealie list with offline queue) moved to `commonMain`, same package. iOS gets them for free; today only Android calls them.

### 505.2 What stays in `app-tasks`
`domain/Due.kt` (the `java.time` view the Compose screens format with; parse and wire form delegate to `Dues`), `domain/TaskRef.kt` (SHA-1 handle), the screens (they read `R.string`), reminders (AlarmManager), push, widget, MainActivity.

### 505.3 Known differences, judged harmless
- `NaturalQuickAdd.fold` strips Latin accents with a table; the old Android fold used `Normalizer`, which also strips marks of other scripts. Search and list-name matching differ only for non-Latin accented text.
- Counts now also carry `label:<name>` keys (the drawer does not read them).

### 505.4 Not done (left on purpose)
- iOS `TasksModel` / `TaskList.kt` still compute their own state and plan/split logic; moving them onto `TasksViewModel` changes iOS behaviour and needs a Mac to check.
- The Compose screens (`TasksHome`, `TaskEditor`, `TaskScreens`, `TaskRows`, `TaskSheet`, `ListDialogs`, `ShoppingScreen`, `SharedLists`) stay in `app-tasks`: they read `R.string` (236 strings against 205 in compose resources) and port in a later step.
- `reminders/Reminders.kt` keeps its own alarm planner next to `ReminderSchedule`.

### 505.5 Verified
`:core:tasks:testDebugUnitTest` and `:app-tasks:testDebugUnitTest` pass on the server (Gradle in Docker); the Android view model, shopping and views tests now run from `commonTest`. The iOS targets are not compiled here (no Mac).
