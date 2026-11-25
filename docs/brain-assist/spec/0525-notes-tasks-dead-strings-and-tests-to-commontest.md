## 525. ERI Note and ERI Task on Android: dead strings out, shared-code tests into `commonTest` (2026-11-25, branch `refactor/notes-tasks-clean-1`)

First block of the final audit of Chat / Note / Task (`_plans/audit-finale-chat-note-task-20261125.md`). No visible change on Android, no function removed, no production code touched.

### 525.1 Dead strings
Strings left in `res/values` and `res/values-it` by the moves of 504-517 that nothing reads any more: the shared screens read `composeResources`, which already holds every one of them (same name).
- `:app-notes`: 27 keys in each language (`all_notes`, `favorites`, `folders`, `search_hint`, the `count_*` and `sync_dot_*` families, `badge_*`, `trash_title` and the rest), 61 lines.
- `:app-tasks`: 16 keys in each language (`sync_*`, `view_overdue`, `view_assigned`, `shared_by`, `shared_with_names`, `search`, `list`, the two banners), 32 lines.
- The audit counted 22 for tasks. The other six (`view_inbox`, `view_today`, `view_upcoming`, `view_completed`, `today_subtitle`, plural `task_count`) are read by the reference-shot tests in `src/testDebug/.../parity`, so they stay: that is a test reading a string, not a dead one.
- A key counts as used when `R.string.x` / `R.plurals.x` / `R.array.x` or `@string/x` (manifest, `res/xml`) names it anywhere under `src/`; nobody calls `getIdentifier`.

### 525.2 Tests that follow the code they test
Their subject has lived in `commonMain` of `:core:notes` / `:core:tasks` for a while; they now sit in `commonTest` of the same module, same package, unchanged.
- Notes: `NotesRemoteProfileTest`, `NotesTrashViewModelTest`. The app's `FakeNotesServer` was a byte-identical twin of the one already in `core/notes` `commonTest` and is gone.
- Tasks: `SharedListsTest`, `SyncEngineTest`, `TasksRemoteProfileTest`, `WorkListTest`. The app's `FakeTasksServer` was likewise identical to the core copy and is gone.
- Left in the app on purpose (they test Android code): `AndroidNoteDatesTest`, `EditorChromeDictationTest`, `KeptNotesTest`, `NoteReminderPlanTest`, `NotesPushLogicTest`, `AskEriDraftTest`, `RemindersAndViewsTest`, `TaskVoiceRouteTest`, `TasksPushTest`.
- These six tests will also run in the optional iOS simulator step of `ios-build.yml` (`tests: true`: `:core:notes:iosSimulatorArm64Test`, `:core:tasks:iosSimulatorArm64Test`); that step is not part of the PR checks.

### 525.3 Checked
- `:core:notes:testDebugUnitTest`, `:core:tasks:testDebugUnitTest` (with the six moved tests), `:app-notes:testDebugUnitTest`, `:app-tasks:testDebugUnitTest`, `:app-notes:lintDebug`, `:app-tasks:lintDebug`: green.
- Reference shots (`:app-notes:recordParityShots`, `:app-tasks:recordParityShots`, 116 PNG, en/it, light/dark) on `origin/main` and on this branch: `diff -r` finds no difference.
- `scripts/spec-sections.py` ok; `scripts/i18n-check.mjs` hard 0.

### 525.4 Not checked
The six moved tests were not run on iOS (no Mac): `runTest` and `UnconfinedTestDispatcher` are multiplatform, but a first iOS run is the proof.
