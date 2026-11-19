## 401. ERI Task on iOS: parity audit and the first chunk, reminders that ring and sync on return (2026-11-18, branch `feat/ios-task-parity`)

The 16/11 gap table was stale. `docs/design/2026-11-16-ios-parity-task.md` now ends with «Update 2026-11-18», re-derived from the
code: 35 Android features with their iOS state, effort, common-Compose vs Swift and priority. Wave 2 closed most of the screens;
what was left that a person notices every day was not a screen: the reminders never rang, the app did not look at the server again
when it came back to the front, and there was no way to sign out. This section is the first of three PRs (§405, §406 follow).

### 401.1 Contract

- **Local reminders, no entitlement.** `:core:tasks` `reminders/ReminderSchedule` (common, kotlinx-datetime) turns the open tasks into
  the notifications to schedule, with the rules of Android's `ReminderSchedule`: `at` as given, `before_min` from the due time, a
  due day without a time counts from 09:00, only the future, within 60 days, the earliest 60 (iOS keeps 64 pending per app).
  `ReminderController` keeps the phone's notifications equal to that plan: on every store change (debounced 1 s), after a
  sync, and when the app returns to the front. `ReminderPlatform` is the notification centre; the iOS one is
  `iosMain/reminders/IosReminders.kt` over `UNUserNotificationCenter` (calendar triggers, request ids `rem:<task>:<n>`; the plan
  replaces only `rem:` requests, so a snooze `snz:<task>` survives the next sync).
- **Permission.** The first time there is a reminder to ring and the system was never asked, the controller asks (once per
  run). Denied: nothing is scheduled and Settings says so, with one action, «Open Settings». The card is in Task Settings
  (`screens/RemindersCard.kt`): state, «N reminders scheduled», the note that a change made on another device arrives when the
  app is opened.
- **Buttons and taps.** The notification has «Done» and «In 1 hour» (both `Foreground`, so the app is running when they are
  handled: no database is opened from a dead process) and a tap opens the task's sheet. `IosReminders.install()` sets the
  delegate (it is weak: the object keeps it alive); it runs from `ERITaskApp.init()` through the exported `installReminders()`,
  because a tap that launches the app is delivered right after launch. The app shows the banner even when it is open
  (`willPresent`).
- **Sync on return.** `TasksApp` runs `LifecycleEventEffect(ON_RESUME)`: `syncNow()` then the reminders refresh. iOS cannot sync
  in the background without push (free account), so this is how a change made on Android reaches the iPhone.
- Strings en + it in `:core:tasks` resources; no hardcoded text. Android is untouched (its own `Reminders.kt` stays).

### 401.2 Tests and what is verified

JVM: `RemindersTest` (alarm times equal Android's `RemindersAndViewsTest` cases, body text, limit and horizon, asks once, denied
schedules nothing, Done / Snooze / Open) with `:core:tasks:testDebugUnitTest`; `:app-tasks:testDebugUnitTest` (Android
unchanged); `:core:tasks:compileKotlinIosSimulatorArm64`, `:app-ios-task:compileKotlinIosSimulatorArm64`.

### 401.3 Mac checklist (simulator, then the phone)

Simulator: `-eriDevFixture YES -eriDevSettings YES`: Settings shows the Reminders card (the fixture's «Call the dentist» has a
reminder 30 min before 15:00 tomorrow). The system permission prompt appears on the first launch; ssh cannot tap it.
On the phone (iPhone, ERI Task): (1) edit a task, due today in 2 minutes, reminder «At the due time»; allow notifications; lock
the phone: the banner rings with «Done» and «In 1 hour»; (2) tap «In 1 hour» then check it rings again, and that a sync in between
does not remove it; (3) tap the banner with the app killed: the task's sheet opens; (4) Settings, turn notifications off in iOS
Settings, come back: the card says it and «Open Settings» opens the right page; (5) mark a task done on Android, bring ERI Task to
the front: it appears done without relaunching; (6) a task with a reminder done on Android: its notification disappears on the
next return to the front (not before: no push). Not verifiable on the simulator: that the banner actually rings (needs the tap on
the permission prompt), the lock-screen buttons.
