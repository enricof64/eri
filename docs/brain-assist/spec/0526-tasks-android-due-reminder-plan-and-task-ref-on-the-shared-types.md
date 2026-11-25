## 526. ERI Task on Android: `Due`, `ReminderPlan` and `taskRef` go to the shared types (2026-11-25, branch `refactor/notes-tasks-clean-2`)

Second block of the final audit of Chat / Note / Task (`_plans/audit-finale-chat-note-task-20261125.md`, point 3): what was left of `:app-tasks` that is not Android. After it the app holds only Android code (Application, activity, receivers, notifications, widget, push, hosts of permission slots). No visible change; no function removed.

### 526.1 `Due` and `DueLabel` are gone
- `Due` (`java.time` view of a due value) was a thin skin over the shared `DueValue` / `Dues`, which already did the parsing and the wire form. Its callers now use `DueValue` directly (`Dues.parse(due, TimeZone.currentSystemDefault())`): the Ask ERI section of `TaskEditor`, the reminder notification (`ReminderReceiver`), the widget, and the reference-shot / gallery fixtures (`Dues.atWire`, byte-for-byte the string `Due.At.wire()` gave).
- `dueLabel(Due)` rebuilt a `DueValue` only to call `dueText`; the Ask ERI section now calls `dueText(value, systemToday())` itself (seconds were already ignored by the wording).
- The widget keeps its behaviour: a due that is today or overdue, overdue first then by deadline (`DueValue.deadline().epochSeconds` = the old `deadline(zone).toEpochSecond()`), the time as `HH:mm` through the shared `hhmm`.

### 526.2 `ReminderPlan` is gone
- It was `ReminderSchedule.alarms` in `java.time` (SPEC 505 left it on purpose; both had the same tests with the same cases). `TasksApplication` now asks the shared plan, `ReminderSchedule.alarms(tasks, now, zone, limit = Int.MAX_VALUE)`: iOS caps the plan at 60 notifications, Android never did, so the cap is lifted here and the Android plan is identical to before. `ReminderAlarm.toAlarm()` gives the `Alarm` of the `PendingIntent`s.
- `RemindersAndViewsTest.alarmTimes` (the copy of `RemindersTest.alarmTimes`) became a test of the Android seam: the same five cases through `toAlarm()`, one request code per alarm.

### 526.3 `taskRef` to `:core:tasks`
`taskRef` (the 6-hex handle of a task, sha1 of `list_id/id`) used `java.security.MessageDigest`. It is in `commonMain` now, over `io.ktor.util.sha1` (ktor-utils, already a dependency through `:core:network`; a common implementation on every target). `TaskRefTest` (`commonTest`) checks four handles (ASCII and UTF-8 input) against Python's `hashlib`; `L/a.ics` is the value the Android test asserted against `MessageDigest`. Note: `taskRef` has no caller in `src/main`; only the tests use it. It is kept (no function removed).

### 526.4 Checked
- `:core:tasks:testDebugUnitTest` (with `TaskRefTest`), `:app-tasks:testDebugUnitTest` (with the new `RemindersAndViewsTest`), `:app-tasks:compileDebugKotlin` (debug gallery included), `:app-tasks:lintDebug`: green.
- `:app-tasks:recordParityShots` (96 PNG, en/it, light/dark; the fixtures use `Dues.atWire`) on `origin/main` and on this branch: `diff -r` finds no difference.
- `scripts/spec-sections.py` ok.

### 526.5 Not checked
- `TaskRefTest` and the shared plan on iOS (no Mac; `ktor` `sha1` is multiplatform).
- Nothing was run on an emulator: the reminder notification text (`DateFormat.getTimeFormat` of the shared instant) and the widget rows are read from code; the unit tests cover the plan, not the notification or the widget.
