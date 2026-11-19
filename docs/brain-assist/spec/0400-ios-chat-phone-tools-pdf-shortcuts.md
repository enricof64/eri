## 400. ERI Chat iOS: phone tools (timer, location), cited document with PDF page viewer, App Shortcuts (2026-11-19, branch `feat/ios-chat-native`)

Rows 22, 23 and 28 of the iOS parity gap table (`docs/design/2026-11-16-ios-parity-chat.md`): the three items that need an Apple API. **No server
change**: the device actions are §33 (`set_timer`) and §40 (`current_location`), the document calls are §37.1 / §153.3 / §156. Android (`app-chat`) and
ERI Brain's Chat tab behave as before; everything is behind default-off interfaces and `ChatBackend` flags that only `RepositoryChatBackend(filters = true)`
(ERI Chat on iOS) turns on. Nothing here needs the paid Apple account: **no App Group, no extension, no widget, no entitlement.**

### 400.1 Phone tools the agent can call (row 22)

- **Seam.** `:core:chatui` `phone/ChatDeviceTools` (`specs`, `run(name, args)`, `cancelTimer`) is a constructor parameter of `ChatController`
  (null by default). `ChatController.connected()` puts `specs` in `hello.device_tools` **of the chat's own connection only**: the voice transport and the
  offline queue's transport never answer a `device_action`, so they must not declare tools (the server would wait for them). `onServer` answers every
  `device_action` with exactly one `action_result`, off the socket reader (a location read can wait on a permission dialog): an unknown name, a host
  without tools or a tool that throws gets `ok:false` and an error, so a turn never hangs. `DeviceOutcome.notice` is a sentence for the person, in their
  language, shown on the line above the composer when only they can fix the problem (a denied permission); the model gets the precise `error`.
- **`set_timer`** (`PhoneTimerTool`, same JSON schema as Android's `PhoneTimer`, checked by `PhoneTimerContractTest`). On iOS the «alarm» is a **local
  notification** (`UNUserNotificationCenter`, `UNTimeIntervalNotificationTrigger`, default sound), which works with the app in the background or closed and
  needs no entitlement. Rules that keep §33's *one alarm only*:
  - the answer is `ok` **only after the system accepted the request**; before that, notifications are asked once (alert + sound). Denied (now or
    earlier) = `ok:false`, error `permission_required[notifications]: …` and the notice «turn them on in Settings › Notifications › ERI Chat»: the server
    then sends its own end push (§33.1);
  - the request identifier is `eri.timer.<timer_id>` (the server's id, §33.4): a re-sent action replaces the pending request instead of doubling it,
    and **«Cancel» on the card removes the pending notification as well** (`ChatController.cancelTimer` → `POST /v1/timers/{id}/cancel`, then
    `ChatDeviceTools.cancelTimer`): unlike Android's Clock app, iOS owns the notification, so it can stop it;
  - a notification that arrives while the app is open is shown (`IosNotificationPresenter`, the center's delegate, kept alive by an object: the center holds
    it weakly). Not done on purpose: time-sensitive or critical alerts (entitlements), a looping ringtone, an «alarm» at a clock time (Android has only
    `set_timer`).
- **Timer card** (`phone/TimerCard.kt`, port of Android's `ui/TimerCard.kt`): label, big countdown (1 s tick only while running), progress, state, note, hint
  and «Cancel». Drawn under an answer when `ChatBackend.supportsTimers`; read-only chats and the offline copy have no «Cancel». Hints are iOS-specific
  («ERI Chat will notify you when it ends» when `phone = true`; «this iPhone did not set the timer…» when `phone = false`; «the server will notify you» when
  unknown). Strings `phone_*` (en, it).
- **`current_location`**: the shared `CurrentLocationTool` / `PhoneLocationReader` of `:core:assist` (same JSON as §40.1) over an iOS `LocationSource`
  (`IosLocationSource`, CoreLocation, «while using the app», never background). The one provider is reported as `fused`; reduced accuracy (iOS 14+)
  = «not precise» (`coarse`); the fix uses `requestLocation()` with the reader's 5 s budget, a last-known fix younger than 15 s answers at once. The
  permission is asked on first use. **iOS never asks twice**: when it was refused (or Location Services are off), the answer is `ok:false`,
  `permission_required[location]: …` with the place to change it (not Android's «Consenti» chip, which does not exist here), and the person gets the
  same in a notice. There is no in-app «share my location» switch (Android has one in Account): the system permission is the switch. Needs
  `NSLocationWhenInUseUsageDescription` (Info.plist, `generate-xcodeproj.rb`).
- **Not done / needs the paid account:** delivery while the app is suspended. The device action travels on the chat socket, which iOS closes shortly after
  the app leaves the foreground, so a timer is only set while the chat is open (as in the first minutes on Android); background delivery needs push
  with a service extension (`docs/design/2026-11-15-ios-push-and-background-sync.md`).

### 400.2 Cited document and PDF page viewer (row 23)

- **Before this, iOS had no source preview**: a Brain-document chip was only a label (`SourcesRow`). Now a tap opens a full-screen sheet over the chat
  (`sources/SourceViewerOverlay`, shown by the host like the artifacts' viewer): title, connector, «At the quoted passage · Page 2», the document's text
  with the passage the answer used **highlighted and scrolled to** (§153.3), «Open» when the document has its own app link, and **«Open the PDF at page N»**
  when the server can serve the original file (§156). Web sources keep opening in the browser. The chip shows «p. N» (§156).
- **Code.** The pure rules moved with `git mv`-style split from `:app-chat` to `:core:chatui` **in the same package**
  (`io.github.enricof64.eri.chat.conversation.ChatSources`, `SourceAction`, `SourcePreview`, `PdfView`, `LocatedText`; Android's imports are unchanged and its
  tests ran). `ChatPrefsStore` stayed in `:app-chat` (`ChatPrefsStore.kt`). `SourceViewerModel` (port of `openSource`/`openPdf`) drives `ChatBackend.document` and
  `documentFile` (new, default-throw, `supportsSources`); a file above 50 MiB (Android's cap) is refused with a notice and the text stays open; a failed fetch
  keeps the sheet with the reason instead of closing it. `LocalSourceOpener` is the one line `SourcesRow` reads: null (ERI Brain's Chat tab) = unchanged.
- **PDFKit, injected.** `PdfPlatform` (`pageCount(bytes)`, `@Composable Page(bytes, index)`) is implemented in `:app-ios-chat` (`IosPdfPlatform`) with a `PDFView`
  in a `UIKitView` (single page, scaled to the width, nothing written to disk). The common screen draws the bar, «Page 2 of 7» and previous / next, so the logic
  is tested on the JVM; an unreadable file says so and leaves the text. Not done: «Open with…» to another app (Android has it; iOS would use the share sheet
  from `ArtifactPlatform.shareFile`), inline `[n]` markers opening the sheet (only the chips do), highlight on the page image (Android has none either).

### 400.3 App Shortcuts: «Ask ERI …» (row 28)

- **What.** Two App Intents in the app target (`apps/brain-ios/ERIChat/ChatShortcuts.swift`, the only Swift of this section, ~50 lines, same pattern as
  ERI Brain's `AppShortcuts.swift`): **Ask ERI** (parameter `prompt`; Siri asks «What do you want to ask ERI?» because a phrase cannot hold a free-text
  parameter) and **New ERI chat**. Both `openAppWhenRun`; they work from Siri, Spotlight, the Shortcuts app and, once chosen there, the Action button.
- **Hand-over.** `perform()` calls `ChatShortcutsKt.askEri(prompt:)` / `startNewEriChat()` (not `newEriChat`: Kotlin/Native renames Objective-C methods that start with `new`) (`:app-ios-chat`), which post into `ChatLaunchInbox`
  (`:core:chatui` `shortcuts/`, in memory, take-once, dropped after 2 minutes). **No App Group is needed**: the intent runs in the app's own process, so the
  object lives as long as the app and survives a cold start. `ChatApp` takes the request once a chat screen exists (after pairing if needed), starts a new
  chat and sends the question. Android's twin is `ChatRequestInbox` (share sheet).
- **Localisation.** Titles in `en.lproj` / `it.lproj` `Localizable.strings`, Siri phrases in `AppShortcuts.strings` (`${applicationName}`); `it` added to
  `knownRegions`. The files and `ERIChat.xcodeproj` were edited by hand (four entries per Swift file, a variant group per `.strings`); `generate-xcodeproj.rb` has the same
  additions for the next regeneration (**not run**: no Ruby here).
- **Not done (needs an extension, an App Group or the paid account):** a share-sheet target «Share to ERI» (a Share Extension needs an App Group to hand the
  content to the app), per-agent shortcuts as `AppEntity` suggestions (possible without an extension, left out: they need the agent list in a store the
  Intent can read before the app runs), Siri suggestions donated by use, the Lock Screen / Control Center control, a widget.

### 400.4 Tests and what is verified

- JVM (`:core:chatui:testDebugUnitTest`): `PhoneToolsTest` (hello declares the tools only where they are answered; one `action_result` per action, also for
  an unknown name, no tools, a tool that throws; the notice reaches the composer line; «Cancel» on the card stops the server timer and the notification;
  timer argument limits; the fixture PDF is well formed), `SourceViewerModelTest`, `LaunchInboxTest`; `:app-chat` `PhoneTimerContractTest`; `:app-chat:testDebugUnitTest`.
- Compiled on Linux: `:core:chatui` and `:app-ios-chat` for `iosSimulatorArm64`.
- Swift and the Kotlin/Native Apple code are **compiled and run on the shared Mac only** (see the checklist); the real Siri phrases, a real lock-screen
  notification sound, a physical GPS fix and notifications with the app closed were **not** tried.

### 400.5 Mac checklist (`docs/dev/ios-mac-verification.md`, Chat)

Launch arguments (debug build, `-eriDevFixture YES`): `-eriDevOpenChat fx-phone` (timer card + cited document), `-eriDevPhone timer|location` (runs the tool, prints
its answer on screen), `-eriDevSource doc|pdf` (opens the sheet, then the PDF), `-eriDevIntent "text"` (posts what Siri would). Simulator:
`xcrun simctl privacy <udid> grant location io.github.enricof64.eri.chat.ios`, `xcrun simctl location <udid> set <lat>,<lon>`.

1. Timer: `-eriDevPhone timer`; allow notifications; after 5 s a banner «Tea · Time is up.» shows **with the app open** (and with it in the background, and
   on the lock screen on a device). Deny notifications first: the answer prints `ok=false permission_required[notifications]` and the notice is on screen.
2. Timer card: `-eriDevOpenChat fx-phone` shows the card (countdown, «ERI Chat will notify you…», Cancel); Cancel turns it to «Cancelled».
3. Location: `-eriDevPhone location` with the permission granted and a simulated location prints lat/lon; without it, the system dialog appears once, and after
   «Don't allow» the second run prints `permission_required[location]` and the Settings notice; with Location Services off the notice says so.
4. Sources: `-eriDevOpenChat fx-phone`, tap the «Lease agreement» chip (or `-eriDevSource doc`): the sheet, the highlighted passage, «Open the PDF at page 2»; the
   PDF opens at page 2 («Page 2 of 3»), previous / next, close; a very large file shows the notice.
5. Shortcuts: `-eriDevIntent "What is on my calendar today?"` opens a new chat and sends it; in the Shortcuts app the two actions exist, in English and Italian;
   on a device, «Ask ERI Chat» in Siri asks for the question.
6. Regression: the chat list, a streamed answer, a Brain tab chat (no timer or source sheet there), Android unchanged.
