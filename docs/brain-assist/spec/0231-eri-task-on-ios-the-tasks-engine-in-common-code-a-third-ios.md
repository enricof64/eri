## 231. ERI Task on iOS: the tasks engine in common code, a third iOS app (2026-11-16, branch `feat/ios-task`)

Same shape as ERI Note on iOS (§236, old PR 322): the engine is shared and the iOS app is a thin wrapper. It builds on §229 (`:core:sync` as Kotlin Multiplatform, old PR 331).

### 231.1 `:core:tasks` (new, KMP + Compose Multiplatform)

Moved from `:app-tasks` with `git mv`, **same packages**, so the Android code did not change imports: `data/Models.kt`, `TaskStore` + `InMemoryTaskStore`, `SqliteTaskStore`, `TasksApi` (+ `Shopping.kt`, `WorkTasks.kt` it depends on), `sync/TaskMerge`, `SyncEngine`, `SyncCoordinator`. Changes needed to make them common: `SqliteTaskStore` takes a `SqlDb` (§210) instead of `Context` + `File` and a dispatcher (`Default` in common, `Dispatchers.IO` passed by Android in `TasksApplication`); `putIfAbsent` (JVM-only, found by the metadata compile) replaced in `TaskMerge`.

New in common code (`io.github.enricof64.eri.tasks.domain`, on `kotlinx-datetime` 0.7.1 (Apache-2.0; only its metadata and iOS variants were in the Gradle cache, the JVM artifact is **new** and becomes a runtime dependency of the ERI Task APK through `api`; the Android app otherwise keeps `java.time`):
- `Dues`/`DueValue`: parse and write the due string (`YYYY-MM-DD` or ISO with offset) in the phone's zone.
- `RecurrenceRules`: the pure date part of the Android `Recurrence` (twin of the server's `recur.py`). The Android `Recurrence` now **delegates** to it (one implementation), with the same cases in `RecurrenceRulesTest` and `RecurrenceTest`.
- `TaskOps`: the store-level writes (add, edit, done with recurrence, due day, snooze, delete with subtasks, restore, reorder, move). The Android `TaskActions` delegates its add/edit/delete/restore/reorder/move to it; its `setDone`/`snooze`/`reschedule` and the quick-add parser stay Android (java.time, `Normalizer`).
- `TaskBoard`: the views of the iOS app (Today with overdue, Upcoming by day, Inbox, one per list, Done), subtask tree, counts. Rules of the Android `TaskViews`; a deliberate difference: Upcoming lists only the days that have tasks.

UI (`ui/TasksApp.kt`, `ui/TasksModel.kt`, Compose resources `en`/`it`): chips for the views and lists, rows with check circle, due text (Today/Tomorrow/«Tue 13 Oct», time, late days), priority ring, subtask counter, repeat icon, a quick-add bar (a new task on Today is due today), and the editor (title, notes, due day with Today/Tomorrow/Next week/±1 day chips, priority, list, subtasks, done/reopen, delete with confirmation) which autosaves 500 ms after a change and on close. Offline-first: everything goes through the store, sync follows (`TaskOps.onLocalChange` → `SyncCoordinator.requestSoon`). Not in the iOS app yet: quick-add natural language («domani alle 9 #casa !»), reminders/notifications, the widget, shared-list members and assignment screens, shopping lists, «Lavoro», ERI help on a task (the engine already syncs the shared-list fields, there is no screen for them), manual reordering, editing the time of day. The Android app is unchanged apart from the imports above.

### 231.2 `:app-ios-task` and the Xcode project

`app-ios-task` (framework `ERITaskShared`, static, `-lsqlite3`): `TaskApp` (profile → `TasksSession`), `MainViewController` (Keychain + UserDefaults profile store, one SQLite file per profile in `Application Support/ERITask`, excluded from iCloud backup, `SyncEngine` + `SyncCoordinator` + `TaskOps`) and `DevLaunchConfig` (debug only: `-eriDevServer`, `-eriDevToken`, as ERI Chat; the real onboarding screen is not wired in any iOS app yet). `apps/brain-ios/ERITask/` (SwiftUI shell, Info.plist) and `generate-xcodeproj.rb` generalised to a list of apps (ERIChat, ERITask) with `build-kotlin.sh :<module>`: the same hunks as old PR 322, which will conflict on the list only. Bundle id `io.github.enricof64.eri.tasks.ios`. `ERITask.xcodeproj` is **not** committed: there is no Ruby on the server, generate it on the Mac.

### 231.3 Tests and what is verified

Verified on Linux (JVM): `:core:tasks:testDebugUnitTest` 50 tests (`TaskMergeTest` moved, `CommonSyncEngineTest` = the Android `SyncEngineTest` cases on the common engine and `TaskOps`, `TaskOpsTest`, `TaskBoardTest`, `RecurrenceRulesTest`, `DuesTest`, `PureCommonMainTest`), `:app-tasks:testDebugUnitTest` 71 tests (the remaining ones, unchanged and green), `:app-tasks:lintDebug`, `:app-tasks:assembleRelease` (R8), `:core:tasks:lintDebug`, `:core:tasks:compileCommonMainKotlinMetadata` (this one compiles `commonMain` without the JDK: it found a `putIfAbsent`). The Compose screens compile against Android in `:core:tasks:compileDebugKotlinAndroid`, but **no screen has been run**.

**Not verified — needs the Mac:** everything iOS: the `iosArm64`/`iosSimulatorArm64` compilation of `:core:sync`, `:core:tasks` and `:app-ios-task` (the `iosMain` of the app was never compiled: Foundation calls such as `NSURL.setResourceValue`, `NSNumber(bool =)`), linking with `-lsqlite3`, the Compose resources on iOS, `kotlinx-datetime` on Kotlin/Native (`Instant.parse` with an offset, `TimeZone.currentSystemDefault()`), the generated Xcode project, and every screen. The Mac checklist is §231.4.

### 231.4 Checklist for the first Mac session (nothing below has been run)

From `apps/brain-android`, with old PR 331 merged and this branch up to date with `main`:

1. `./gradlew :core:sync:compileKotlinIosSimulatorArm64 :core:tasks:compileKotlinIosSimulatorArm64`: `commonMain` on Kotlin/Native. The Linux metadata compile already passed, so surprises should be in `kotlinx-datetime`/Compose resources, not in the Kotlin.
2. `./gradlew :core:tasks:iosSimulatorArm64Test`: the 50 common tests on Kotlin/Native. Look at `DuesTest` (offset parsing, `Europe/Rome` rules on native) and `CommonSyncEngineTest`.
3. `./gradlew :app-ios-task:linkDebugFrameworkIosSimulatorArm64`: the first compilation of `app-ios-task/src/iosMain`. Suspects: `NSURL.setResourceValue(NSNumber(bool = true), NSURLIsExcludedFromBackupKey, null)`, `NSUUID().UUIDString`, `KeychainSecretStorage`/`UserDefaultsKeyValueStorage` signatures, the `kotlin.time.Clock` import.
4. `ruby apps/brain-ios/generate-xcodeproj.rb`. The generator does not fix object ids, so `ERIChat.xcodeproj/project.pbxproj` will be rewritten wholesale (the content should be the same except the «Compile Kotlin» script, now `build-kotlin.sh :app-ios-chat`): check that ERI Chat still builds, or discard the change (the committed project keeps working, `build-kotlin.sh` defaults to `:app-ios-chat`). `ERITask.xcodeproj` is new: commit it.
5. Open `ERITask.xcodeproj`, run on the simulator; start with the launch arguments `-eriDevServer <url> -eriDevToken <token>` (scheme → Arguments, or `xcrun simctl launch <udid> io.github.enricof64.eri.tasks.ios -eriDevServer … -eriDevToken …`).
6. Look at: strings follow the device language (en/it, weekday and month chips); Geist font; the quick-add bar rides above the keyboard and respects the home indicator; the check circle ticks/unticks and strikes the title; a recurring task moves to its next date instead of closing; the editor autosaves (type a title, kill the app after a second, relaunch); airplane mode → add a task → «offline» line → back online → «synced» and the task is on the server (and on the Android app); edit the title on one device and the due date on the other → both survive; two profiles → two files in `Application Support/ERITask`, each with the backup-exclusion attribute (`xattr -l`, `com.apple.MobileBackup`).
7. Run the same against `ERI Note` once old PR 322 is merged: the three apps share `:core:sync` and `generate-xcodeproj.rb`.

Known gap, same as ERI Chat: there is no onboarding screen on iOS yet, so a build without the debug launch arguments shows the «no server» screen.

Reusable for ERI Brain iOS (SPEC §230, old PR 332): `:core:sync` is common; the `SqlDb` + `Sqlite*Store` pattern and the per-profile file in `Application Support` (excluded from backup); `kotlinx-datetime` and `kotlin.time.Clock` instead of `NSDate`; `compileCommonMainKotlinMetadata` is the one `commonMain` check that runs on Linux (it finds JVM-only calls the unit tests do not); the list-based generator and `build-kotlin.sh :<module>`; `DevLaunchConfig`; and `TaskOps`/`TaskBoard` if Brain shows tasks.

