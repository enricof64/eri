## 456. ERI Brain iOS: the chat tab is the whole ERI Chat screen (2026-11-24, branch `feat/ios-brain-chat-parity`)

Gap 2 of the iOS/Android parity audit (2026-11-24). Since §403 the tab «ERI» of ERI Brain on iOS was a light chat: no model / thinking /
Deep Search pickers, no attachments, no dictation, no agent picker, no artifacts, and no «second opinion» pill (the composer is only built when
the controller has `composerPrefs`; Brain passed none, so `secondOpinionModels()` was empty). The reason was the free account's three-apps-per-device
limit (leave ERI Chat off the phone). With the Apple Developer account that limit goes away, and the owner wants Android and iOS at the same pace.

### 456.1 Behaviour

The tab is ERI Chat's screen, not a copy of it: the list with the All / Chat / Voice / Code filter and the agent filter, the conversation
with the full composer (model picker with local/API tag and price, thinking level, Deep Search, context ring, attachments from photos / camera / files,
dictation with the server's STT, the second-opinion pill, linked folders), the side panel (projects, agents gallery, schedules, ERI Code), artifacts
(library, viewer, inline cards), source and PDF viewers, phone tools (timer, location), focus mode and the chat's Settings page.

Kept as before: the voice conversation on the orb of the bar (long press), Face ID / passcode before «Approve», the offline copy and queue, the «unread» dots. 
Left out on purpose: the «Needs you» card at the top of the chat list (Brain's Oggi already shows it: `RepositoryChatBackend(needsYouCard = false)`) and the account
card of the chat's Settings (the account is in Brain's own Settings, `ChatFullEnv.account = null`). Work spaces (§404) are not on in Brain: its repository has no space store.

### 456.2 Code (no duplication)

- `:core:chatui` commonMain `ChatFull.kt`: `ChatFull(controller, backend, repository, hello, env)` and `ChatFullEnv`, the body that was inside ERI Chat's `ChatApp`
  (artifact host, source viewer, side panel, ERI Code area, `ChatRoot`, overlays, debug seams). `ChatApp` of `:app-ios-chat` now calls it; it keeps the pairing, the
  voice overlay and the launch seams.
- The iOS platform pieces moved from `:app-ios-chat` to `:core:chatui` iosMain, package `io.github.enricof64.eri.chatui.ios`: `IosComposerTools` (+ `IosPickers`, `IosPlatformUi`,
  `CannedAttachments`), `artifacts/` (`IosArtifactPlatform`, WKWebView), `phone/` (`IosPhoneTools`, `IosLocationSource`, `IosPdfPlatform`). Same code, new package, `IosComposerTools` and
  `IosArtifactPlatform` made public.
- `BrainShellEnv` gets `chatFull`, `chatTools`, `chatComposerPrefs`, `chatDeviceTools`, `chatFocusStore`, `chatAgentFilterStore` (all null = the light tab of §403). `BrainShell`
  passes them to `rememberChatController` and draws `ChatFull` instead of `ChatRoot`.
- `:app-ios-brain` MainViewController wires them (backend with `filters = true`); `generate-xcodeproj.rb` gives ERIBrain `NSLocationWhenInUseUsageDescription` (the location tool).
  Mic, camera and Face ID texts were already there. Still copies in `:app-ios-brain`: `IosApprovalGate` and `IosOfflineStorage` (§403), left as they were.

### 456.3 Tests and what is verified

`compileKotlinIosSimulatorArm64` of `:core:chatui`, `:core:brainshell`, `:app-ios-brain`, `:app-ios-chat` (Linux), JVM tests of `:core:chatui` and `:core:brainshell` (including `BrainTabFlagsTest`,
`needsYouCard`). The `ios-build` workflow compiles and links the four apps with Xcode 26. Not verified without a phone: layout of the full chat under Brain's bottom bar and keyboard (the shell still
consumes the bottom inset while the bar shows), the pickers and the microphone on a device, the side panel gesture next to the tab bar.
