## 212. iOS: the chat screen (2026-11-15, branch `feat/ios-chat-ui`)

No server change. This section is the contract of the shared chat UI.

- **`:core:chatui`** (`apps/brain-android/core/chatui`, Kotlin Multiplatform + Compose Multiplatform, `brain.kmp.library`): the ERI Chat conversation experience for
  Android and iOS. Depends on `:core:network` and `:core:designsystem` only.
  - **Logic moved out of `:app-chat`** (same package names, so no import in `:app-chat` changed): `ConversationReducer`, `UiMessage`, `ConversationState`,
    `ConversationArtifacts`, `StepTimeline`, `UniqueKeys` (its log line is `expect/actual`: `Log.w` on Android, `NSLog` on iOS) and the `ChatRoute` enum.
    `System.currentTimeMillis()` became `kotlin.time.Clock`. `StepTimelineTest` moved to `commonTest` and runs on the JVM and on the iOS simulator;
    `ConversationReducerTest` stays in `:app-chat` (it also covers voice and attachment rules there).
  - **New and shared**: `ChatController` (a plain class with its own scope and `StateFlow`; no view-model library) drives the reducer from the Assist WebSocket
    (`client = "chat"` on every connection; a turn is attached again after the socket closed mid-answer, SPEC §16.8; a message the server refused goes back to the
    composer) through a `ChatBackend` interface (`RepositoryChatBackend` for the active profile, `FixtureChatBackend` for tests and screenshots). Screens: chat list,
    conversation (streamed Markdown with `ChatMarkdown`, the orb in the header and as the avatar, status and «still answering» lines, error and offline states with «Retry»),
    composer (text, send, stop; a microphone button only when a `ChatVoiceHook` is given, which the voice agent implements).
  - **Strings** are Compose resources (`composeResources/values`, `values-it`; `Res.string.chat_*`), English and Italian.
  - **Not ported**: the step timeline view, edit/regenerate/branches, attachments, the model selector and reasoning toggle, artifacts, approvals, search and projects, ERI Code,
    Maps, settings, Android Auto, the assist overlay, voice (a hook only), offline mode of the phone's model.
- **`:app-chat` keeps its own UI** (`ConversationPane`, `MessageItem`, `Composer`, `ConversationViewModel`): they are bound to Android and far richer than the shared screens;
  it only consumes the moved logic. Adopting the shared composables is a later, per-screen step.
- **`:app-ios-chat`** shows `ChatRoot` on the active profile (`ProfileStore` on `UserDefaults` + Keychain). Without a profile it shows a placeholder until the onboarding screen exists.
- **Debug seam** (`DevLaunchConfig`, iOS debug binaries only): launch arguments are read through `NSUserDefaults`:
  `-eriDevServer <url> -eriDevToken <token>` saves and activates a profile; `-eriDevFixture YES` replaces the server by the scripted `FixtureChatBackend`;
  `-eriDevOpenChat <id>`, `-eriDevNewChat YES` and `-eriDevAutoSend "<text>"` drive the screen without taps (for screenshots). Example:
  `xcrun simctl launch <udid> io.github.enricof64.eri.chat.ios -eriDevFixture YES -eriDevOpenChat fx-long`.
- **Found while testing**: on the simulator, `KeychainSecretStorage` did not give the token back to an unsigned build, nor to an ad-hoc signed one (`CODE_SIGN_IDENTITY=-`): `put`/`get` ignore the
  `OSStatus`, so the chat saw «no token» (HTTP 401) instead of a network error. The debug seam therefore keeps the dev token in memory as well (`DevLaunchConfig.MemoryFallback`, debug builds only).
  The real fix (check the status, find the missing entitlement or access group) belongs to the shared storage work; until then a signed build is untested on the Keychain path.
- Tests: `ChatControllerTest` (list, offline list, open, streaming new chat, refused send, back) on `FixtureChatBackend`, in `commonTest`.



