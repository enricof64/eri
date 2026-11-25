## 517. ERI Task for Android: the home screen moves to `:core:tasks` (2026-11-25, branch `refactor/share-tasks-home`)

Audit step 3, third slice (after 509 and 512): what was left of `TasksHome` in `:app-tasks`. No visible change on Android; no function removed.

### 517.1 What moved
- `TasksHome` (452 lines) was one composable that held the whole state machine of the tasks screen: which of list / editor / shopping / Work / settings is open, the drawer, the wide (two panes) and narrow (one pane) layouts, the detail sheet, the list dialogs, the `brain://tasks/list/...` deep link, the widget's «new» request, the 30-second sync loop, the snackbars (added, deleted + Undo, steps added). It is now `TasksHomeScreen` in `:core:tasks` `commonMain` (`screens/TasksHomeScreen.kt`), verbatim except for what is the phone's.
- `TaskLink` (the parser of a shared-list notification link, with `resolve`) moved from `:app-tasks` to `:core:tasks` `commonMain` (same package). It used `java.net.URLDecoder`; it now decodes `%XX` by hand over UTF-8 (a `+` stays a plus, a broken escape gives `null`, as before). Its two tests moved to `commonTest` (`TaskLinkTest`) with two more for broken escapes and non-ASCII.
- Strings the home reads (`quick_hint`, `shopping_add_hint`) are now in `composeResources` (en, it) with Android's wording; the ones already there with identical text (`quick_added`, `quick_added_in`, `deleted`, `undo`, `no_list`, `split_*`, plural `split_added`) are gone from `res/`. Snackbar texts are read with `getString` / `getPluralString`.

### 517.2 Slots: what stays the phone's
`TasksHomeSlots` carries what a platform decides: `backHandler`, `withBanner` (the expired-token banner of `:core:onboarding`), `uriHandler` (a `brain://` link of the Work list opens in ERI Brain only), `voice` (ERI's own dictation with the microphone permission, Toasts and the offline pill of ERI Brain; returns the orb mode, a tap and a long press as `TasksHomeVoice`), `editor` and `settings` (the thin hosts `TaskEditor` and `SettingsScreen`, with notification / exact-alarm permissions, «Ask ERI», account). The screen takes the store, the sync status and `syncNow`, the reachability flow and the server API as parameters, never the container. `TasksHome` in `:app-tasks` is now the adapter (about 120 lines).

### 517.3 Left in `:app-tasks` on purpose
Reminders / alarms, push (`TasksNotifier`, `TasksPushManager`, `TasksPushService`), the widget, `MainActivity`, `TasksApplication`, `SyncWork`, `AskEri`, the dictation host, `TaskEditor` and `SettingsScreen` (hosts of the permission and Ask-ERI slots), `Due.kt` / `DueLabel.kt` (`java.time` for Ask ERI), the Android `domain/` wrappers.

### 517.4 iOS
Nothing in `iosMain` or in `TasksApp` changed. iOS `TasksApp` / `TasksModel` / `TasksListScreen` are NOT switched to `TasksViewModel` / `TasksHomeScreen`: the shared view model has the AI day plan and the undo event, and iOS has its own plan controller, share-extension drain, dev seams and widget links, so the swap changes what iOS does and cannot be checked without a Mac. `TasksHomeScreen` and `TaskLink` are in `commonMain`, ready for that step.

### 517.5 Checked
- New parity state `home-real` (the real `TasksHome` with the real container and store, 4 languages/themes) rendered on `origin/main` and on this branch: byte-identical. The other 88 states: byte-identical before and after (`:app-tasks:recordParityShots`).
- `:core:tasks:compileCommonMainKotlinMetadata`, `:core:tasks:testDebugUnitTest` (with `TaskLinkTest`), `:app-tasks:testDebugUnitTest`, `:app-tasks:lintDebug`; `scripts/spec-sections.py`, `scripts/i18n-lint.mjs` (0 errors).

### 517.6 Not checked: to compile and run on the Mac
- `:core:tasks` for iOS (`TasksHomeScreen` is only compiled for the JVM / Android target here; it uses `getString`, `LifecycleResumeEffect` and `rememberSaveable`, all multiplatform).
- Nothing was run on an emulator: permissions flow, voice, drag on a real list, deep links.
