## 470. iOS: share text, links, photos and PDFs from any app into ERI Chat, Note and Task (2026-11-24, branch `feat/ios-ext-brain`)

Android has «Condividi con ERI» (`ACTION_SEND`) in ERI Chat, Note and Task; iOS had only App Intents. This adds the iOS Share
extension of the three apps. Gap 3 of the parity audit (`_plans/ios-android-parity-20261124.md`).

### 470.1 Decision: a mailbox in the App Group, not a call to the API

A share extension cannot open its host app and lives in a ~120 MB process. Two ways to hand the content over:

1. **Write to the server from the extension** with a token read from a shared Keychain access group. Needs a Keychain-group migration of the
   four apps, WebSocket/multipart upload code in a memory-capped process, and a network answer before the sheet may close. Rejected.
2. **A mailbox in the App Group** (chosen): the extension copies what was shared into
   `<group container>/Inbox/<app>/<uuid>/` (files first, `manifest.json` last, atomically) and closes; the app drains the folder when it
   comes to the front. No network, no token outside the app, nothing lost if the server is down. Same as Android in effect (the app
   opens on share); the difference is that the person opens it themselves.

App Group: `group.io.github.enricof64.eri` (the same one for the four apps and their extensions). Needs the paid Apple account.

### 470.2 Behaviour (the same semantics as Android)

- **ERI Chat**: text, link, up to 5 images / PDFs / files. The sheet's own field is the prompt. In the app a **new chat** opens and the
  message is **sent at once**, files attached (Android's sheet sends at once too). The text and the limits are the shared
  `ShareParser` + `ShareMessage` code (5 files, 50 MB, empty files refused). Images are re-encoded by the extension to JPEG at most 2048 px,
  like the in-app photo picker (HEIC is not accepted by the server). Not carried over: Android's destination sheet (agent suggestions,
  «save to Brain», «add as task»), the turn's `share` mark and «continue the last chat».
- **ERI Note**: text or link only (as Android's `SEND` filter). A **new note** is created and opened; the subject becomes a `# heading`
  unless the text already starts with it (`ShareInbox.noteText`, ported from `MainActivity.sharedText`).
- **ERI Task**: text or link only. The first line (at most 300 characters) lands in the **quick-add line** for the person to confirm, as
  on Android (`ShareInbox.taskTitle`). If something is typed in the share sheet, it leads (it becomes the title / the note's first line).
- If several shares are waiting: Chat opens one chat each; Note one note each (the last stays open); Task keeps the last in the line.
- Shares older than 3 days are deleted unread; a folder without a manifest older than that too.
- Strings en/it (`ShareExtension/{en,it}.lproj/Localizable.strings`).

### 470.3 Code

- `core/model` `shared/share/ShareInbox.kt` (commonMain, tested in `ShareInboxTest`): manifest format (`v:1`, `app`, `createdAt`, `text`,
  `subject`, `note`, `files[{file,name,mime,size}]`) and the three conversions above.
- `core/network` iosMain `shared/share/AppGroupInbox.kt`: `AppGroup.containerPath()` (null without the entitlement: everything then
  degrades to «nothing shared»; reused by the widgets of SPEC 471) and the inbox reader.
- `NotesEnv.shareDrain`, `TasksEnv.shareDrain` (called on opening and on `ON_RESUME`, only with a session open, so nothing is drained before
  pairing); `ChatAppEnv.shareDrain` + `app-ios-chat` `ChatShares.kt` (copies the files to the app's temp folder, where the composer
  releases them, and deletes the group folder).
- `apps/brain-ios/ShareExtension/ShareViewController.swift`: one source for three targets (`ERIChatShare`, `ERINoteShare`, `ERITaskShare`,
  bundle id `<app>.share`), `SLComposeServiceViewController`; `Info-<kind>.plist` holds the `NSExtension` dictionary and a dictionary
  `NSExtensionActivationRule` (Chat: text, 1 link, 5 images, 5 files; Note/Task: text, 1 link).
- `generate-xcodeproj.rb`: extension targets, embed phase, entitlements written from one Ruby hash (`entitlements_hash`).

### 470.4 Signing and the empty team

Nothing real is in the repo. `ERI_APPLE_TEAM=<team id>` in the environment on the Mac sets `DEVELOPMENT_TEAM` and writes
`*.entitlements` (git-ignored) with the App Group, for the apps and the extensions. Without it the project builds for the simulator with no
capability: the extension answers «not available in this build» and the apps see an empty inbox.

**Free Apple account.** App Groups need the paid program, so a free team id cannot sign these targets. `ERI_APP_GROUP=0` (the twin of
`ERI_PUSH=0`) leaves out the App Group entitlement and every extension target (share here, widgets in SPEC 471): the apps sign and run as
before this change. The apps' own code needs nothing (no group = nothing shared). The entitlements the push work writes are merged, not
replaced: with a team, a host app's file holds `aps-environment` and the group.

### 470.5 Not verified

Swift and `iosMain` were written without a Mac: compiled only by CI (`ios-build`). Never run: the extension on a device or simulator, the
App Group, large photos in the 120 MB limit, Safari/Photos/Files/WhatsApp payload shapes.
