## 402. ERI Note on iOS: the parity gap table re-derived, sync on return, conflict notice (2026-11-18, branch `feat/ios-note-parity`)

The gap table of 2026-11-16 (`docs/design/2026-11-16-ios-parity-note.md`) was stale. The section «Update 2026-11-18» of that document
is the new table, derived from the code of both apps: every Android Note feature, its iOS state (has / partial / missing / impossible
on the free Apple account), effort, common or Swift, and priority for a daily non-technical user. It orders the work of SPEC 402, 409
and 410. Nothing here changes the server contract; the Android app is unchanged.

### 402.1 Contract

- **Sync on return.** The iOS notes synced once at launch and after the person's own edits, so a note changed on another device stayed
  invisible until the app was killed, and a note written offline stayed unsent until the next edit. Now `NotesSyncEffects` (in
  `:core:notes`, shared) syncs at launch **and every time the app comes back to the foreground** (`LifecycleResumeEffect`), and
  `watchServer` re-evaluates the shared `ServerReachability` rule every 15 s while the server is unreachable and syncs once when it is
  back (the same two rules as `NotesHome` on Android). A running sync is never cancelled; the engine's own lock queues the next one.
  `NotesEnv.reachability` is new and optional (null = the old behaviour); iOS passes the rule its coordinator already uses.
- **Conflict notice.** When a sync makes conflict copies (`SyncCoordinator.conflictsMade`, collected on iOS for the first time) a notice
  at the bottom says «N notes changed in two places: your versions were saved as separate notes» (en and it plural resources); a tap or
  6 s dismisses it.
- **Gear.** The list header has the Settings gear next to the unsynced cloud, as Android (the drawer entry stays).
- Not done on purpose (see the table): push, widget, share extension (paid account), wide layout, web-synced settings.

### 402.2 Tests and what is verified

- `WatchServerTest` (commonTest, 2 tests, virtual time): no extra sync while the server was never down; after `markServerFailure` it
  polls, stays down inside the back-off, and runs exactly one sync when the back-off ends.
- JVM: `:core:notes:testDebugUnitTest`; `compileKotlinIosSimulatorArm64` of `:core:notes` and `:app-ios-note`; `:app-notes:compileDebugKotlin`.

### 402.3 Mac checklist (ERI Note, simulator or phone)

1. Open the app with a note list, background it, change a note on another device (or the web), bring the app back: the change appears
   within a few seconds without restarting.
2. Airplane mode, write a note, leave the app; switch airplane mode off and return to the app: «synced» appears and the note is on the server.
3. With the server stopped for a minute and started again, leave the app open on the list: it syncs by itself within about a minute.
4. Edit the same note on two devices to make a conflict: after the next sync the notice «… saved as separate notes» shows once, then goes away.
5. The gear in the list header opens Settings (en and it, light and dark).
