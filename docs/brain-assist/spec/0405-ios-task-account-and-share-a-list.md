## 405. ERI Task on iOS: the account card and sharing a list I own (2026-11-18, branch `feat/ios-task-parity-2`)

Second chunk of the iOS Task parity work (audit: `docs/design/2026-11-16-ios-parity-task.md`, «Update 2026-11-18», rows 17 and 20).
Before this, the only way to sign out of ERI Task on an iPhone was to delete the app, and a list could be shared only at creation.

### 405.1 Contract

- **Account card in Settings** (`:app-ios-task` `TaskAccount.kt`): the shared `AccountSection` of `:core:onboarding`, as ERI Chat on iOS
  already shows it (who is signed in, change token, sign out, switch or remove a profile). `MainViewController` builds the
  `SessionWatch` / `AccountManager` pair (so a 401 is recognised and the card says the token was rejected) and `TaskLogoutHooks`:
  `unsynced` counts the tasks not on the server yet, from the open session or, for a profile that is not open, from its file;
  `syncNow` sends them; `cleanup` deletes the profile's `tasks-<id>.db` (+ `-wal`, `-shm`, `-journal`). `canKeepLocal` is false, as
  on Android: unsynced tasks are never dropped without the explicit step of the shared logout dialog.
- **Share a list I own** (`:core:tasks` `screens/ShareDialog.kt`): long-press a list in the drawer, «Share». One switch per person
  of the server («Can edit» as a second one), the pending state for somebody who has no task store yet, and the reason when a
  person cannot be added; a store that cannot share (HTTP 501) says so with the one action (move the lists to CalDAV). Lists shared
  *with* me do not offer it. After closing, the app syncs. The server calls are those of Android (`shares`, `share`, `unshare`).
- Strings en + it in `:core:tasks` resources; the Settings hint now says «rename, share or delete».

### 405.2 Tests and what is verified

`:core:tasks:testDebugUnitTest`, `:app-tasks:testDebugUnitTest`, `compileKotlinIosSimulatorArm64` of `:core:tasks` and `:app-ios-task`.
Android is untouched. The dialog and the logout flow are UI over server calls and the shared `AccountController` (which has its own
tests); no new pure logic to test.

### 405.3 Mac checklist

Simulator (`-eriDevFixture YES -eriDevSettings YES`): the Account card at the bottom of Settings, in en and it. Phone: (1) open
Settings, the account name and the server show; «Sign out» with an offline edit pending warns before deleting; after sign-out the app
shows the pairing screen and `Application Support/ERITask` no longer holds that profile's `.db`; (2) change token with a wrong one:
the message says what failed; (3) long-press a list of mine: Edit, Share, Delete; switch a person on, then on the other device the list
appears after a sync; «Can edit» off makes it read-only there; (4) a list shared with me has no Share entry.
Not verifiable on the simulator: taps (ssh cannot tap), the real server calls.
